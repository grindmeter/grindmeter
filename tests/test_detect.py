"""Détection v2 sans ligne de commande (detect/)."""
import datetime as dt
import json
import sys

import pytest

from mctracker import detect as probe
from mctracker.detect import facts as facts_mod
from mctracker.discovery import Instance, InstanceResolver, norm
from mctracker.logparser import LogParser
from mctracker.detect import LogHead, ProcFacts, Window


def ts(h, m, s=0, day=8):
    return dt.datetime(2026, 11, day, h, m, s).timestamp()


def inst(path, name="x", launcher="unknown"):
    return Instance(norm(path), path, name, launcher)


@pytest.fixture
def parser(cfg):
    return LogParser(cfg["logs"]["events"])


FABRIC_HEAD = [
    "[20:10:03] [main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4",
    "[20:10:04] [main/INFO]: Loading 72 mods:",
]
OPTIFINE_HEAD = [
    "[20:10:05] [main/INFO]: Loading tweak class name optifine.OptiFineTweaker",
]


def test_launcher_from_exe():
    assert probe.launcher_from_exe(
        r"C:\Users\joueur\AppData\Roaming\ModrinthApp\meta\java_versions\zulu21\bin\javaw.exe") == "modrinth"
    assert probe.launcher_from_exe(
        r"C:\Users\joueur\AppData\Roaming\.minecraft\runtime\java-runtime-delta\windows-x64"
        r"\java-runtime-delta\bin\javaw.exe") == "official"
    assert probe.launcher_from_exe(r"C:\Users\joueur\curseforge\minecraft\Install\runtime\x\bin\javaw.exe") \
        == "curseforge"
    assert probe.launcher_from_exe(r"C:\Program Files\Java\jdk-21\bin\java.exe") is None
    assert probe.launcher_from_exe(None) is None


def test_mc_from_title():
    assert probe.mc_from_title("Minecraft* 1.21.10") == "1.21.10"
    assert probe.mc_from_title("Minecraft 1.21.10 - Multiplayer (3rd-party Server)") == "1.21.10"
    assert probe.mc_from_title("Minecraft* 26.2 - Singleplayer") == "26.2"
    assert probe.mc_from_title("IntelliJ IDEA") is None
    assert probe.mc_from_title("") is None


def test_parse_head_fabric_and_optifine(parser):
    h = probe.parse_head(inst("C:/a"), "C:/a/logs/latest.log", 0, FABRIC_HEAD, parser)
    assert h.first_tod == 20 * 3600 + 10 * 60 + 3
    assert h.launch == {"mc": "1.21.10", "loader": "Fabric", "loader_version": "0.18.4"}
    h = probe.parse_head(inst("C:/a"), "p", 0, OPTIFINE_HEAD, parser)
    assert h.launch == {"loader": "optifine"}
    h = probe.parse_head(inst("C:/a"), "p", 0, ["garbage", ""], parser)
    assert h.first_tod is None and h.launch == {}


def head(path, first, mtime, launch=None):
    return LogHead(inst(path), path + "/logs/latest.log", mtime,
                   first[0] * 3600 + first[1] * 60 + first[2], launch or {})


def facts(pid, ctime, title=None, exe=None, parent=None):
    wins = (Window("GLFW30", title, True),) if title is not None else ()
    return ProcFacts(pid, ctime, "javaw.exe", exe, parent, wins)


def test_candidates_rejects_old_log_and_far_lines():
    p = facts(1, ts(20, 10, 0))
    fresh = head("C:/fresh", (20, 10, 3), ts(20, 15))
    previous = head("C:/old", (18, 0, 0), ts(19, 0))          # partie précédente : mtime ancien
    unrelated = head("C:/other", (19, 0, 0), ts(20, 14))      # 1re ligne 1 h 10 avant
    late = head("C:/late", (20, 40, 0), ts(20, 41))           # 30 min après : autre lancement
    cands = probe.candidates(p, [fresh, previous, unrelated, late])
    assert [c.head.path for c in cands] == ["C:/fresh/logs/latest.log"]
    assert cands[0].delta == pytest.approx(3)


def test_candidates_across_midnight():
    p = facts(1, ts(23, 59, 58))
    h = head("C:/a", (0, 0, 4), ts(0, 1, day=9))
    [c] = probe.candidates(p, [h])
    assert c.delta == pytest.approx(6)


def test_assign_two_games_launched_close_together():
    a = facts(1, ts(20, 10, 0))
    b = facts(2, ts(20, 10, 20))
    la = head("C:/a", (20, 10, 4), ts(20, 12))
    lb = head("C:/b", (20, 10, 26), ts(20, 12))
    m = probe.assign([a, b], [la, lb])
    assert m[1][0].head.path.startswith("C:/a")
    assert m[2][0].head.path.startswith("C:/b")


def test_assign_window_version_breaks_tie():
    # deux logs à la même seconde : la version du titre de la fenêtre départage
    a = facts(1, ts(20, 10, 0), title="Minecraft* 26.2")
    l1 = head("C:/v1", (20, 10, 4), ts(20, 12), {"mc": "1.21.10"})
    l2 = head("C:/v2", (20, 10, 4), ts(20, 12), {"mc": "26.2"})
    m = probe.assign([a], [l1, l2])
    assert [c.head.path for c in m[1]] == ["C:/v2/logs/latest.log"]


def test_identify_official_profile_from_log(tmp_path):
    mc = tmp_path / ".minecraft"
    mc.mkdir()
    (mc / "launcher_profiles.json").write_text(json.dumps({"profiles": {
        "a": {"name": "fabric-loader-1.21.10", "lastVersionId": "fabric-loader-0.18.4-1.21.10",
              "lastUsed": "2026-11-01T10:00:00Z"},
        "b": {"name": "OptiFine", "lastVersionId": "1.21.10-OptiFine_HD_U_J7",
              "lastUsed": "2026-11-02T10:00:00Z"},
    }}), encoding="utf-8")
    resolver = InstanceResolver({}, official_dir=str(mc))
    p = facts(1, ts(20, 10, 0), title="Minecraft* 1.21.10",
              exe=str(mc / "runtime" / "java-runtime-delta" / "bin" / "javaw.exe"))
    h = LogHead(inst(str(mc)), str(mc / "logs" / "latest.log"), ts(20, 12), 20 * 3600 + 10 * 60 + 3,
                {"mc": "1.21.10", "loader": "Fabric", "loader_version": "0.18.4"})
    ident = probe.identify(p, probe.candidates(p, [h]), resolver)
    assert ident.is_client and not ident.ambiguous
    assert (ident.instance, ident.launcher) == ("fabric-loader-1.21.10", "official")
    assert (ident.mc_version, ident.loader, ident.loader_version) == ("1.21.10", "fabric", "0.18.4")
    assert ident.evidence == ("fenêtre GLFW30", "runtime official", "log +3 s")

    h2 = LogHead(inst(str(mc)), "p", ts(20, 12), 20 * 3600 + 10 * 60 + 3, {"loader": "optifine"})
    ident = probe.identify(p, probe.candidates(p, [h2]), resolver)
    assert ident.instance == "OptiFine" and ident.loader == "optifine"
    assert ident.mc_version == "1.21.10"                       # repris du titre de la fenêtre


def test_identify_modrinth_and_unknown(tmp_path):
    resolver = InstanceResolver({}, official_dir=str(tmp_path / ".minecraft"))
    path = r"C:\Users\joueur\AppData\Roaming\ModrinthApp\profiles\Vanilla Plus"
    p = facts(1, ts(20, 10, 0), title="Minecraft* 26.2")
    h = LogHead(inst(path), "p", ts(20, 12), 20 * 3600 + 10 * 60 + 9,
                {"mc": "26.2", "loader": "Fabric", "loader_version": "0.20.1"})
    ident = probe.identify(p, probe.candidates(p, [h]), resolver)
    assert (ident.instance, ident.launcher, ident.mc_version) == ("Vanilla Plus", "modrinth", "26.2")

    # fenêtre GLFW mais aucun log trouvé (Lunar, dossier inconnu) : client, instance inconnue
    p = facts(2, ts(20, 10, 0), title="Lunar Client 1.21.10",
              exe=r"C:\Users\joueur\.lunarclient\jre\x\bin\javaw.exe")
    ident = probe.identify(p, [], resolver)
    assert ident.is_client and ident.instance == "Instance inconnue" and ident.launcher == "lunar"
    assert ident.mc_version == "1.21.10"

    # java sans fenêtre ni log (launcher, IDE…) : pas un client
    ident = probe.identify(facts(3, ts(20, 10, 0)), [], resolver)
    assert not ident.is_client and ident.instance is None


def test_identify_flags_ambiguous():
    resolver = InstanceResolver({}, official_dir="C:/nope")
    p = facts(1, ts(20, 10, 0))
    h1 = head("C:/a", (20, 10, 4), ts(20, 12))
    h2 = head("C:/b", (20, 10, 10), ts(20, 12))
    ident = probe.identify(p, probe.candidates(p, [h1, h2]), resolver)
    assert ident.ambiguous and ident.game_dir == "C:/a"


def test_scan_logs_reads_only_recent_latest_log(tmp_path, parser):
    import os
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        (d / "logs").mkdir(parents=True)
        (d / "logs" / "latest.log").write_text("\n".join(FABRIC_HEAD) + "\n", encoding="utf-8")
    os.utime(b / "logs" / "latest.log", (1000, 1000))
    heads = probe.scan_logs([inst(str(a)), inst(str(b)), inst(str(tmp_path / "none"))],
                            parser, not_before=2000)
    assert [h.instance.game_dir for h in heads] == [str(a)]
    assert heads[0].launch["mc"] == "1.21.10"


class _FakeProc:
    """Processus psutil factice : cmdline() / cwd() / environ() font échouer le test."""

    def __init__(self, pid, name, ctime, exe, parent=None):
        self.pid, self.info = pid, {"name": name, "create_time": ctime}
        self._exe, self._parent = exe, parent

    def exe(self):
        return self._exe

    def parent(self):
        return self._parent

    def name(self):
        return self.info["name"]

    def cmdline(self):
        raise AssertionError("cmdline() ne doit jamais être appelé")

    def cwd(self):
        raise AssertionError("cwd() ne doit jamais être appelé")

    def environ(self):
        raise AssertionError("environ() ne doit jamais être appelé")

    def memory_maps(self):
        raise AssertionError("memory_maps() ne doit jamais être appelé")

    def open_files(self):
        raise AssertionError("open_files() ne doit jamais être appelé")


def test_java_facts_never_reads_cmdline_or_cwd(monkeypatch):
    import psutil
    launcher = _FakeProc(5, "Modrinth App.exe", 1.0, "C:/m.exe")
    procs = [_FakeProc(10, "javaw.exe", 100.0, "C:/ModrinthApp/meta/java_versions/bin/javaw.exe", launcher),
             _FakeProc(11, "chrome.exe", 100.0, "C:/chrome.exe"),
             _FakeProc(12, "java.exe", 200.0, "C:/jdk/bin/java.exe")]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    seen_pids = []
    monkeypatch.setattr(facts_mod, "windows_by_pid", lambda pids: seen_pids.append(set(pids)) or {10: [Window("GLFW30", "Minecraft* 26.2", True)]})
    out = probe.java_facts(["java.exe", "javaw.exe"])
    assert [(f.pid, f.parent, f.game_window is not None) for f in out] == \
        [(10, "Modrinth App.exe", True), (12, None, False)]
    assert seen_pids == [{10, 12}]          # fenêtres demandées pour les java seulement (pas chrome)


class _FakeWindows:
    """Faux user32 : enregistre chaque lecture (classe, titre) par fenêtre."""

    def __init__(self, wins):
        self.wins = wins                # hwnd -> (pid, classe, titre, visible)
        self.read = []

    def enum(self, on_window):
        for hwnd in self.wins:
            on_window(hwnd)

    def pid(self, hwnd):
        return self.wins[hwnd][0]

    def cls(self, hwnd):
        self.read.append(("cls", hwnd))
        return self.wins[hwnd][1]

    def title(self, hwnd):
        self.read.append(("title", hwnd))
        return self.wins[hwnd][2]

    def visible(self, hwnd):
        return self.wins[hwnd][3]


def test_collect_windows_reads_titles_of_java_windows_only():
    api = _FakeWindows({
        1: (10, "GLFW30", "Minecraft* 26.2", True),
        2: (10, "SunAwtFrame", "caché", False),          # java, invisible, pas GLFW : titre non lu
        3: (99, "Chrome_WidgetWin_1", "Ma banque - Chrome", True),
        4: (98, "GLFW30", "autre jeu GLFW", True),       # GLFW mais pas un java détecté
        5: (12, "GLFW30", "", False),
    })
    got = facts_mod.collect_windows(api, {10, 12})
    assert got == {10: [Window("GLFW30", "Minecraft* 26.2", True)], 12: [Window("GLFW30", "", False)]}
    assert not [r for r in api.read if r[1] in (3, 4)]   # ni classe ni titre des autres programmes
    assert ("title", 2) not in api.read


def test_collect_windows_without_pids_enumerates_nothing():
    api = _FakeWindows({1: (10, "GLFW30", "Minecraft", True)})
    api.enum = lambda cb: (_ for _ in ()).throw(AssertionError("EnumWindows inutile"))
    assert facts_mod.collect_windows(api, set()) == {}
    assert facts_mod.windows_by_pid(set()) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="user32 réel")
def test_windows_by_pid_real_user32_filters_by_pid():
    import os
    assert set(facts_mod.windows_by_pid({os.getpid()})) <= {os.getpid()}
    assert facts_mod.windows_by_pid({0xFFFFFFF0}) == {}

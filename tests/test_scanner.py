"""ProcessScanner (detect/scanner.py) : décision différée, cache, aucun secret."""
import datetime as dt
import logging
import os

import pytest

from mctracker.detect import GRACE, RECHECK, ProcFacts, ProcessScanner, Window
from mctracker.discovery import InstanceResolver

CREATE = dt.datetime(2026, 11, 8, 20, 10, 0).timestamp()
GAME_WIN = (Window("GLFW30", "Minecraft* 1.21.10", True),)
LAUNCH_LINE = "[20:10:03] [main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4\n"


class Env:
    def __init__(self, cfg, tmp_path):
        self.facts: list[ProcFacts] = []
        self.now = CREATE + 5
        self.scan_skips: list[set] = []
        self.dir = tmp_path / "ModrinthApp" / "profiles" / "Vanilla Plus"
        (self.dir / "logs").mkdir(parents=True)
        cfg = dict(cfg, discovery={"auto": False}, instances=[{"path": str(self.dir)}])
        self.scanner = ProcessScanner(cfg, InstanceResolver(cfg, official_dir=str(tmp_path / "none")),
                                      scan=self._scan, now=lambda: self.now)

    def write_log(self, text=LAUNCH_LINE):
        p = self.dir / "logs" / "latest.log"
        p.write_text(text)
        os.utime(p, (CREATE + 4, CREATE + 4))

    def _scan(self, names, skip=()):
        skip = set(skip)
        self.scan_skips.append(skip)
        alive = {(f.pid, f.create_time) for f in self.facts}
        return [f for f in self.facts if (f.pid, f.create_time) not in skip], alive


@pytest.fixture
def env(cfg, tmp_path):
    return Env(cfg, tmp_path)


def proc(pid=10, wins=(), ctime=CREATE, name="javaw.exe"):
    return ProcFacts(pid, ctime, name, r"C:\x\javaw.exe", None, tuple(wins))


def test_waits_for_window_and_log_then_detects(env):
    env.facts = [proc(wins=GAME_WIN)]
    assert env.scanner.scan() == []              # fenêtre seule : on attend le log
    env.write_log()
    (gp,) = env.scanner.scan()
    assert (gp.instance_name, gp.launcher, gp.mc_version, gp.loader, gp.loader_version) == \
        ("Vanilla Plus", "manual", "1.21.10", "fabric", "0.18.4")
    assert gp.game_dir == str(env.dir)
    assert gp.create_time == CREATE


def test_decision_cached_and_skipped(env):
    env.write_log()
    env.facts = [proc(wins=GAME_WIN)]
    env.scanner.scan()
    env.scanner.scan()
    assert env.scan_skips[-1] == {(10, CREATE)}   # déjà décidé : plus réexaminé


def test_java_without_proof_is_rechecked_not_discarded(env):
    env.facts = [proc(pid=12)]
    assert env.scanner.scan() == []
    assert env.scan_skips == [set()]                  # avant GRACE : examiné à chaque cycle
    env.now = CREATE + GRACE + 1
    assert env.scanner.scan() == []
    env.now += 5
    env.scanner.scan()
    assert env.scan_skips[-1] == {(12, CREATE)}       # patiente : pas réexaminé tout de suite
    env.now += RECHECK
    env.scanner.scan()
    assert env.scan_skips[-1] == set()                # revérifié


def test_late_window_or_log_starts_session_at_process_creation(env):
    env.facts = [proc(pid=12)]
    env.now = CREATE + GRACE + 1
    assert env.scanner.scan() == []
    env.now = CREATE + 400                            # la fenêtre apparaît très tard
    env.facts = [proc(pid=12, wins=GAME_WIN)]
    env.now += RECHECK
    (gp,) = env.scanner.scan()
    assert gp.create_time == CREATE and gp.pid == 12
    env.now += 1
    env.scanner.scan()
    assert env.scan_skips[-1] == {(12, CREATE)}       # maintenant décidé


def test_dormant_java_forgotten_when_it_exits(env):
    env.facts = [proc(pid=12)]
    env.now = CREATE + GRACE + 1
    env.scanner.scan()
    env.facts = []
    env.scanner.scan()
    assert env.scanner._later == {}


def test_window_only_after_grace_is_unknown_instance(env):
    env.facts = [proc(wins=GAME_WIN)]
    env.now = CREATE + GRACE + 1
    (gp,) = env.scanner.scan()
    assert gp.instance_name == "Instance inconnue" and gp.game_dir is None
    assert gp.mc_version == "1.21.10"


def test_final_decides_immediately(env):
    env.facts = [proc(wins=GAME_WIN)]
    assert len(env.scanner.scan(final=True)) == 1


def test_process_exit_and_pid_reuse(env):
    env.write_log()
    env.facts = [proc(wins=GAME_WIN)]
    assert len(env.scanner.scan()) == 1
    env.facts = []
    assert env.scanner.scan() == []
    env.facts = [proc(pid=10, ctime=CREATE + 9999)]    # même PID, autre processus
    env.now = CREATE + 9999 + 1
    assert env.scanner.scan() == []


def test_two_games_each_get_their_own_log(env, tmp_path):
    other = tmp_path / "curseforge" / "minecraft" / "Instances" / "Survie"
    (other / "logs").mkdir(parents=True)
    (other / "logs" / "latest.log").write_text("[20:10:40] [main/INFO]: Loading Minecraft 1.21.8 with Fabric Loader 0.17.0\n")
    os.utime(other / "logs" / "latest.log", (CREATE + 41, CREATE + 41))
    env.scanner.cfg["instances"].append({"path": str(other)})
    env.write_log()
    env.facts = [proc(pid=10, wins=GAME_WIN),
                 proc(pid=11, ctime=CREATE + 36, wins=(Window("GLFW30", "Minecraft* 1.21.8", True),))]
    env.now = CREATE + 60
    found = {g.pid: g for g in env.scanner.scan()}
    assert found[10].game_dir == str(env.dir)
    assert found[11].game_dir == str(other)


def test_no_secret_in_logs(env, caplog):
    env.write_log()
    env.facts = [proc(wins=GAME_WIN)]
    with caplog.at_level(logging.DEBUG, logger="mctracker"):
        result = env.scanner.scan()
    dump = repr(result) + caplog.text
    for secret in ("accessToken", "--uuid", "Fake_Player"):
        assert secret not in dump

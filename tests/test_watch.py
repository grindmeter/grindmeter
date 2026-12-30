"""Bout en bout : Tracker + InstanceWatch, avec un vrai latest.log et des sondes réseau/AFK factices."""
import datetime as dt
import logging

import pytest

from mctracker.afk import AfkDetector
from mctracker.net import Conn, Resolver
from mctracker.detect import GameProcess
from mctracker.store import Store
from mctracker.tracker import Tracker
from mctracker.watch import Observer

from conftest import FAKE_USERNAME

T0 = dt.datetime(2026, 11, 1, 18, 0, 0).timestamp()
PID = 4242
SRV_IP = "2.2.2.2"
GAME = Conn("192.168.1.5", 50123, SRV_IP, 25565)
AUTH = Conn("192.168.1.5", 50124, "3.3.3.3", 443)


class Net:
    def __init__(self):
        self.conns: list[Conn] = []

    def connections(self, pid):
        return list(self.conns)


class Input:
    available = True

    def __init__(self):
        self.idle = 0.0
        self.fg = PID

    def idle_seconds(self):
        return self.idle

    def foreground_pid(self):
        return self.fg


class Env:
    def __init__(self, tmp_path, cfg):
        self.t = T0
        self.game_dir = tmp_path / "Vanilla Plus"
        (self.game_dir / "logs").mkdir(parents=True)
        self.log = self.game_dir / "logs" / "latest.log"
        self.procs: list[GameProcess] = []
        self.net = Net()
        self.input = Input()
        self.store = Store(tmp_path / "db.sqlite3")
        known = {"2b2t.org": {"1.1.1.1"}, "connect.2b2t.org": {SRV_IP},
                 "lunarjuly.purpleprison.org": {"64.40.8.17"}, "play.elarys.fr": {"51.77.165.86", "89.222.122.36"}}
        resolver = Resolver(ips=lambda h: frozenset(known.get(h, ())),
                            srv=lambda h: ("connect.2b2t.org", 25565) if h == "2b2t.org" else None)
        obs = Observer(cfg, net_probe=self.net, resolver=resolver,
                       afk=AfkDetector(self.input, idle_minutes=5, unfocused_minutes=5))
        self.tr = Tracker(self.store, lambda: list(self.procs), interval=5, gap_factor=3,
                          clock=lambda: self.t, observer=obs)

    def launch(self, ctime=None, launcher="modrinth", known=True):
        ctime = self.t if ctime is None else ctime
        self.procs = [GameProcess(pid=PID, create_time=ctime, exe="javaw.exe", instance_key="vp",
                                  game_dir=str(self.game_dir) if known else None, instance_name="Vanilla Plus",
                                  launcher=launcher, mc_version="1.21.10",
                                  loader="fabric", loader_version="0.18.4")]

    def write(self, msg, at=None):
        at = self.t if at is None else at
        hms = dt.datetime.fromtimestamp(at).strftime("%H:%M:%S")
        with self.log.open("a", encoding="utf-8") as fh:
            fh.write(f"[{hms}] {msg}\n")

    def run(self, seconds, step=5):
        for _ in range(int(seconds // step)):
            self.t += step
            self.tr.tick()

    def segs(self):
        (s,) = self.store.recent_sessions(1)
        return [(x.state, x.server or x.world, x.afk, x.start - T0, None if x.end is None else x.end - T0)
                for x in self.store.segments(s.id)]


@pytest.fixture
def env(tmp_path, cfg):
    e = Env(tmp_path, cfg)
    yield e
    e.store.close()


R = "[Render thread/INFO]: "
S = "[Server thread/INFO]: "


def test_full_evening(env):
    env.tr.start()
    env.launch()
    env.write("[main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4")
    env.run(20)                                                  # menu, t=20
    env.write(S + "Starting integrated minecraft server version 1.21.10")
    env.write(S + f"{FAKE_USERNAME} joined the game")
    env.run(5)
    env.write(S + "Saving chunks for level 'ServerLevel[Life Word]'/minecraft:overworld")
    env.run(95)                                                  # t=120
    env.write(S + "Stopping server")
    env.run(10)                                                  # t=130
    env.write(R + "Connecting to 2b2t.org, 25565")
    env.net.conns = [AUTH, GAME]
    env.run(5)
    env.write(R + "[System] [CHAT] Queued for server 2b2t.")
    env.run(60)                                                  # t=195
    env.write(R + "[System] [CHAT] Connected to the server.")
    env.run(105)                                                 # t=300
    env.net.conns = [AUTH]                                       # départ volontaire, rien de logué
    env.run(10)
    assert env.segs() == [
        ("MENU", None, 0, 0, 20),
        ("SOLO", "Life Word", 0, 20, 120),
        ("MENU", None, 0, 120, 130),
        ("MULTI", "2b2t.org", 0, 130, 135),
        ("QUEUE", "2b2t.org", 0, 135, 195),
        ("MULTI", "2b2t.org", 0, 195, 305),
        ("MENU", None, 0, 305, None),
    ]


def test_reconnect_burst_without_connection_is_not_multi(env):
    env.tr.start()
    env.launch()
    env.run(10)
    for _ in range(4):
        env.write(R + "Connecting to 2b2t.org, 25565")
        env.run(5)
    env.run(60)
    assert [s[0] for s in env.segs()] == ["MENU"]


def test_any_other_connection_does_not_count(env):
    env.tr.start()
    env.launch()
    env.write(R + "Connecting to 2b2t.org, 25565")
    env.net.conns = [AUTH, Conn("192.168.1.5", 50200, "8.8.8.8", 25565)]
    env.run(60)
    assert [s[0] for s in env.segs()] == ["MENU"]


def test_afk_flag_backdated_and_cleared(env):
    env.tr.start()
    env.launch()
    env.write(R + "Connecting to 2b2t.org, 25565")
    env.net.conns = [GAME]
    env.run(10)
    for _ in range(80):                                          # Baritone : aucune entrée
        env.input.idle += 5
        env.run(5)
    env.input.idle = 0                                           # retour du joueur, t=410
    env.run(10)
    assert env.segs() == [
        ("MULTI", "2b2t.org", 0, 0, 10),          # MENU de 0 s remplacé sur place
        ("MULTI", "2b2t.org", 1, 10, 415),
        ("MULTI", "2b2t.org", 0, 415, None),
    ]


def test_window_in_background_is_afk(env):
    env.tr.start()
    env.launch()
    env.run(10)
    env.input.fg = 999                                           # autre fenêtre au premier plan
    env.run(400)
    states = env.segs()
    assert states[-1][:3] == ("MENU", None, 1)
    assert states[-1][3] == 15.0                                 # daté de la perte du premier plan


def test_game_running_before_tracker_rebuilds_from_log(env):
    env.launch(ctime=T0)
    env.write("[main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4", T0 + 1)
    env.write(R + "Connecting to 2b2t.org, 25565", T0 + 60)
    env.write(R + "[System] [CHAT] Connected to the server.", T0 + 62)
    env.net.conns = [GAME]
    env.t = T0 + 600                                             # le tracker démarre 10 min après
    env.tr.start()
    env.run(30)
    env.net.conns = []
    env.run(5)
    assert env.segs() == [
        ("MENU", None, None, 0, 60),
        ("MULTI", "2b2t.org", None, 60, 600),                    # passé : AFK inconnu
        ("MULTI", "2b2t.org", 0, 600, 635),
        ("MENU", None, 0, 635, None),
    ]


def test_old_latest_log_from_previous_run_is_ignored(env):
    env.write(R + "Connecting to 2b2t.org, 25565", T0 - 3600)
    import os
    os.utime(env.log, (T0 - 3000, T0 - 3000))
    env.net.conns = [GAME]
    env.tr.start()
    env.launch()
    env.run(30)
    assert [s[0] for s in env.segs()] == ["MENU"]


def test_tracker_restart_does_not_duplicate_segments(env):
    env.tr.start()
    env.launch()
    env.write(S + "Starting integrated minecraft server version 1.21.10")
    env.run(30)
    env.write(S + "Saving chunks for level 'ServerLevel[Flat]'/minecraft:overworld")
    env.run(30)
    # crash du tracker puis relance immédiate (même base, nouveau Tracker)
    env2_tr = Tracker(env.store, lambda: list(env.procs), interval=5, gap_factor=3,
                      clock=lambda: env.t, observer=env.tr.observer)
    env.tr = env2_tr
    env.t += 5
    env.tr.start()
    env.run(20)
    env.write(S + "Stopping server")
    env.run(5)
    assert env.segs() == [("SOLO", "Flat", 0, 0, 85), ("MENU", None, 0, 85, None)]


def test_no_player_name_in_db_or_log(env, caplog):
    caplog.set_level(logging.DEBUG, logger="mctracker")
    env.tr.start()
    env.launch()
    env.write(S + "Starting integrated minecraft server version 1.21.10")
    env.write(S + f"{FAKE_USERNAME} joined the game")
    env.write(S + f"Player [{FAKE_USERNAME}] joined.")
    env.write(S + f"{FAKE_USERNAME} lost connection: Disconnected")
    env.write(S + "Stopping server")
    env.write(R + f"[System] [CHAT] <{FAKE_USERNAME}> Connected to the server.")
    env.run(20)
    dump = "\n".join(env.store.db.iterdump())
    assert FAKE_USERNAME not in dump
    assert FAKE_USERNAME not in caplog.text


# --- solo non logué (Lunar) : monde ouvert = session.lock verrouillé ----------------------

def lock_env(env, worlds=("Monde", "Autre")):
    for w in worlds:
        (env.game_dir / "saves" / w).mkdir(parents=True)
    env.locked = set()
    env.tr.observer.world_probe = lambda p: p.parent.name in env.locked
    return env


def test_lunar_solo_from_session_lock(env):
    lock_env(env)
    env.tr.start()
    env.launch(launcher="lunar")
    env.write("[Render thread/INFO]: [LC] Starting Lunar client...")
    env.run(20)
    env.locked = {"Monde"}                                       # le jeu ouvre un monde
    env.run(40)
    env.locked = set()                                           # retour au menu
    env.run(20)
    assert env.segs() == [
        ("MENU", None, 0, 0, 25),                                # détecté au cycle suivant l'ouverture
        ("SOLO", "Monde", 0, 25, 65),
        ("MENU", None, 0, 65, None),
    ]


def test_lock_ignored_when_log_reports_solo(env):
    """Instance dont le log dit le solo (vanilla) : session.lock n'est jamais consulté."""
    lock_env(env)
    calls = []
    env.tr.observer.world_probe = lambda p: calls.append(p) or False
    env.tr.start()
    env.launch(launcher="modrinth")
    env.write(S + "Starting integrated minecraft server version 1.21.10")
    env.write(S + "Saving chunks for level 'ServerLevel[Monde]'/minecraft:overworld")
    env.run(30)
    n = len(calls)
    env.run(30)
    assert len(calls) == n                                       # plus de sondage une fois le solo logué


def test_lock_ignores_world_claimed_by_another_game(env):
    lock_env(env)
    env.locked = {"Monde"}
    env.tr.observer.claimed[999] = "Monde"                       # autre jeu : son log dit « Monde »
    env.tr.start()
    env.launch(launcher="lunar")
    env.run(30)
    assert env.segs() == [("MENU", None, 0, 0, None)]


def test_lock_not_used_for_unknown_game_dir(env):
    lock_env(env)
    assert env.tr.observer.saves_dirs(None, "lunar") == []


# --- multi non logué (Lunar) : repli par la table TCP ---------------------------------------

def nbt_servers(*addresses):
    """servers.dat minimal (NBT) : liste `servers` de compounds {name, ip}."""
    def string(tag_name, value):
        n, v = tag_name.encode(), value.encode()
        return b"\x08" + len(n).to_bytes(2, "big") + n + len(v).to_bytes(2, "big") + v
    body = b"".join(string("name", "x") + b"\x01\x00\x04hidd\x00" + string("ip", a) + b"\x00" for a in addresses)
    lst = b"\x09\x00\x07servers\x0a" + len(addresses).to_bytes(4, "big") + body
    return b"\x0a\x00\x00" + lst + b"\x00"


PURPLE = Conn("192.168.1.5", 50559, "64.40.8.17", 25565)
LOOP = Conn("127.0.0.1", 53170, "127.0.0.1", 28190)
CF4 = Conn("192.168.1.5", 53178, "104.18.26.85", 443)
CF6 = Conn("2a01::1", 53179, "2606:4700::6810:1a55", 8443)


def test_net_fallback_names_server_from_pinned_list(env, tmp_path, monkeypatch):
    import json
    lunar = tmp_path / ".lunarclient"
    (lunar / "settings" / "game").mkdir(parents=True)
    (lunar / "settings" / "game" / "metadata_fallback.json").write_text(json.dumps(
        {"metaData": {"pinnedServers": [{"name": "Purple Prison", "ip": "lunarjuly.purpleprison.org"}]}}))
    from mctracker import discovery
    monkeypatch.setattr(discovery, "expand", lambda p: p.replace("%USERPROFILE%", str(tmp_path))
                        .replace("%APPDATA%", str(tmp_path / "AppData")))   # %VAR% n'existe pas sous Linux
    env.tr.start()
    env.launch(launcher="lunar")
    env.write("[Render thread/INFO]: [LC] Starting Lunar client...")
    env.run(20)
    env.net.conns = [CF4, LOOP, CF6]                             # services : ne comptent pas
    env.run(20)
    env.net.conns = [CF4, LOOP, PURPLE]
    env.run(40)
    env.net.conns = [CF4, LOOP]                                  # départ du serveur
    env.run(20)
    assert env.segs() == [
        ("MENU", None, 0, 0, 45),
        ("MULTI", "lunarjuly.purpleprison.org", 0, 45, 85),      # daté de la 1re observation (confirmée au cycle suivant)
        ("MENU", None, 0, 85, None),
    ]


def test_net_fallback_unlisted_server_shows_ip_and_port(env):
    env.tr.start()
    env.launch(launcher="lunar")
    env.run(10)
    env.net.conns = [Conn("192.168.1.5", 50000, "5.6.7.8", 26922)]
    env.run(20)
    assert env.segs()[-1][:2] == ("MULTI", "5.6.7.8:26922")


def test_net_fallback_needs_two_cycles_and_is_off_for_other_launchers(env):
    env.tr.start()
    env.launch(launcher="modrinth")
    env.net.conns = [PURPLE]
    env.run(30)
    assert env.segs() == [("MENU", None, 0, 0, None)]            # Modrinth : le log fait foi
    env.tr.shutdown()


def test_net_fallback_stops_once_log_reports_a_connection(env):
    env.tr.start()
    env.launch(launcher="lunar")
    env.write("[Render thread/INFO]: Connecting to play.elarys.fr, 25565")
    env.net.conns = [Conn("192.168.1.5", 50001, "51.77.165.86", 25565)]
    env.run(30)
    st = env.segs()[-1]
    assert st[:2] == ("MULTI", "play.elarys.fr")                 # nom du log, pas du repli


def test_servers_dat_and_pinned_parsing(tmp_path):
    from mctracker.netfallback import candidates, read_lunar_pinned, read_servers_dat, split_address
    f = tmp_path / "servers.dat"
    f.write_bytes(nbt_servers("play.elarys.fr", "202.36.95.102:26922"))
    assert read_servers_dat(f) == ["play.elarys.fr", "202.36.95.102:26922"]
    assert read_servers_dat(tmp_path / "absent") == []
    assert split_address("202.36.95.102:26922") == ("202.36.95.102", 26922)
    assert split_address("mc.hypixel.net") == ("mc.hypixel.net", 25565)
    assert read_lunar_pinned(tmp_path / "absent") == []
    assert candidates([CF4, LOOP, CF6, PURPLE]) == [PURPLE]


def test_net_fallback_for_unknown_instance_without_log(env):
    """Instance inconnue (pas de log du tout) : le réseau est la seule source de multi."""
    env.tr.start()
    env.launch(launcher="unknown", known=False)
    env.run(10)
    env.net.conns = [PURPLE]
    env.run(30)
    env.net.conns = []
    env.run(10)
    segs = env.segs()
    assert [s[:2] for s in segs] == [("MENU", None), ("MULTI", "64.40.8.17"), ("MENU", None)]


def test_reidentify_ends_net_derived_multi(env):
    env.tr.start()
    env.launch(ctime=T0, launcher="unknown", known=False)
    env.net.conns = [PURPLE]
    env.run(20)
    assert env.segs()[-1][0] == "MULTI"
    env.launch(ctime=T0, launcher="modrinth", known=True)        # dossier ajouté : même processus, identifié
    env.net.conns = []
    env.run(10)
    assert len(env.store.recent_sessions(5)) == 1                # même session, pas une nouvelle
    assert env.segs()[-1][0] == "MENU" and env.segs()[-1][4] is None


def test_net_fallback_resolves_server_list_only_after_a_game_connection_and_caches(tmp_path):
    """La liste de serveurs n'est lue/résolue qu'à la détection d'une connexion de jeu ; ensuite le
    résultat (trouvé ou non) est réutilisé sans DNS, même après le TTL du Resolver."""
    from mctracker.netfallback import NameCache, ServerBook
    calls = []
    now = [0.0]
    ips = {"play.elarys.fr": {"51.77.165.86"}, "lunarjuly.purpleprison.org": {"64.40.8.17"}}
    resolver = Resolver(ips=lambda h: calls.append(h) or frozenset(ips.get(h, ())), srv=lambda h: None,
                        ttl=300, clock=lambda: now[0])
    dat = tmp_path / "servers.dat"
    dat.write_bytes(nbt_servers("10.0.0.9:26922", "play.elarys.fr", "lunarjuly.purpleprison.org"))
    book = ServerBook(resolver, [dat], cache=NameCache(ttl=3600, clock=lambda: now[0]))
    assert calls == []                                           # rien tant qu'aucune connexion
    assert book.name_for(PURPLE)[0] == "lunarjuly.purpleprison.org"
    first = list(calls)
    assert "play.elarys.fr" in first and len(first) == len(set(first))
    now[0] += 1000                                               # TTL du Resolver dépassé
    assert book.name_for(PURPLE)[0] == "lunarjuly.purpleprison.org"
    assert calls == first                                        # cache : aucune nouvelle requête
    other = Conn("192.168.1.5", 50000, "5.6.7.8", 25565)
    assert book.name_for(other) is None
    n = len(calls)
    assert book.name_for(other) is None and len(calls) == n      # « pas trouvé » aussi en cache
    dat.write_bytes(nbt_servers("5.6.7.8"))                      # liste modifiée : on recalcule
    assert book.name_for(other)[0] == "5.6.7.8"
    now[0] += 4000                                               # cache expiré : on recalcule
    calls.clear()
    book.name_for(PURPLE)
    assert calls == []                                           # 5.6.7.8 est une IP : aucun DNS
    dat.write_bytes(nbt_servers("lunarjuly.purpleprison.org"))
    book.name_for(PURPLE)
    assert calls == ["lunarjuly.purpleprison.org"]


def test_net_fallback_no_dns_without_game_connection(env, monkeypatch):
    """Lunar au menu, seulement des connexions de services : la liste n'est jamais résolue."""
    from mctracker.netfallback import ServerBook
    monkeypatch.setattr(ServerBook, "name_for", lambda *a, **k: pytest.fail("résolution inutile"))
    env.tr.start()
    env.launch(launcher="lunar")
    env.net.conns = [CF4, LOOP, CF6]
    env.run(60)
    assert [s[0] for s in env.segs()] == ["MENU"]

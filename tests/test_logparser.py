import datetime as dt

import pytest

from mctracker.logparser import LogParser, Timeline

# Lignes copiées des vrais logs de l'utilisateur (pseudo remplacé)
REAL = {
    "[17:42:19] [main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4":
        ("launch", {"mc": "1.21.10", "loader": "Fabric", "loader_version": "0.18.4"}),
    "[10:00:00] [main/INFO]: Loading tweak class name optifine.OptiFineTweaker":
        ("launch", {"loader": "optifine"}),
    "[13:04:29] [Server thread/INFO]: Starting integrated minecraft server version 1.21.10":
        ("solo_start", {}),
    "[13:04:29] [Server thread/INFO]: Started DhClientServerLevel for [Wrapped{ServerLevel[Life Word]@minecraft:overworld}] at [[x]]":
        ("solo_world", {"world": "Life Word"}),
    "[19:25:29] [Server thread/INFO]: Saving chunks for level 'ServerLevel[Créa Build/test]'/minecraft:overworld":
        ("solo_world", {"world": "Créa Build/test"}),
    "[19:25:30] [Server thread/INFO]: Stopping server": ("solo_stop", {}),
    "[17:42:54] [Render thread/INFO]: Connecting to 2b2t.org, 25565":
        ("connect", {"host": "2b2t.org", "port": "25565"}),
    "[00:19:11] [Render thread/INFO]: Connecting to 185.107.194.52, 32314":
        ("connect", {"host": "185.107.194.52", "port": "32314"}),
    "[00:19:11] [Render thread/WARN]: Client disconnected with reason: Transferred to another server":
        ("transfer", {}),
    "[12:08:08] [Render thread/WARN]: Client disconnected with reason: Internal Exception: java.net.SocketException: Connection reset":
        ("disconnect", {"reason": "Internal Exception: java.net.SocketException: Connection reset"}),
    "[17:42:55] [Render thread/INFO]: [System] [CHAT] Queued for server 2b2t.":
        ("queue_start", {"target": "2b2t"}),
    "[08:24:11] [Render thread/INFO]: [System] [CHAT] You are already queued to server 2b2t.":
        ("queue_start", {"target": "2b2t"}),
    "[17:42:57] [Render thread/INFO]: [System] [CHAT] Connected to the server.": ("queue_end", {}),
    "[08:52:36] [Render thread/INFO]: Stopping!": ("game_stop", {}),
    "[00:19:39] [Render thread/INFO]: Loaded 628 advancements": ("join", {}),
    "[04:33:13] [Render thread/INFO]: [System] [CHAT] <SomeGuy> salut": ("join", {}),
}

# Chat : jamais une connexion / file, seulement une preuve de connexion (`join`, sans données)
CHAT_ONLY = [
    "[06:18:06] [Render thread/INFO]: [System] [CHAT] Connecting to 2b2t...",          # message du proxy
    "[06:18:17] [Render thread/INFO]: [System] [CHAT] <SomeGuy> Queued for server 2b2t.",  # chat joueur
    "[06:18:17] [Render thread/INFO]: [System] [CHAT] <SomeGuy> Connected to the server.",
]

IGNORED = [
    "[13:04:31] [Server thread/INFO]: Fake_Player joined the game",
    "[06:10:25] [Server thread/INFO]: Fake_Player lost connection: Disconnected",
    "[13:00:00] [Render thread/INFO]: Client on ClientOnly mode disconnecting.",
    "[13:00:00] [Render thread/INFO]: Saving and pausing game...",
    "[13:00:00] [Render thread/ERROR]: Can't ping 2b2t.org: Disconnected",
    "[13:00:00] [Render thread/INFO]: [LC Assets] Connecting to Authenticator to obtain JWT",
    "\tat net.minecraft.client.Main.main(Main.java:42)",
    "",
]


@pytest.fixture
def parser(cfg):
    return LogParser(cfg["logs"]["events"])


@pytest.mark.parametrize("line", list(REAL))
def test_real_lines(parser, line):
    ev = parser.parse_line(line)
    kind, data = REAL[line]
    assert ev is not None and ev.kind == kind
    assert ev.data == data
    h, m, s = map(int, line[1:9].split(":"))
    assert ev.tod == h * 3600 + m * 60 + s


@pytest.mark.parametrize("line", CHAT_ONLY)
def test_chat_is_only_a_join_hint(parser, line):
    ev = parser.parse_line(line)
    assert ev is not None and ev.kind == "join" and ev.data == {}


@pytest.mark.parametrize("line", IGNORED)
def test_ignored_lines(parser, line):
    assert parser.parse_line(line) is None


def test_never_captures_player_name(parser):
    lines = [f"[13:04:31] [Server thread/INFO]: Fake_Player joined the game",
             "[13:04:31] [Server thread/INFO]: Player [Fake_Player] joined.",
             "[13:04:31] [Server thread/INFO]: Fake_Player[local:E:dbc718aa] logged in with entity id 79"]
    for ev in parser.parse(lines):
        assert "Fake_Player" not in repr(ev.data)


def test_crlf_and_millis(parser):
    ev = parser.parse_line("[17:42:54.123] [Render thread/INFO]: Connecting to a.b, 25565\r\n")
    assert ev and ev.kind == "connect" and ev.tod == 17 * 3600 + 42 * 60 + 54


def _ts(y, mo, d, h, mi, s=0):
    return dt.datetime(y, mo, d, h, mi, s).timestamp()


def test_timeline_same_day_and_midnight():
    tl = Timeline(_ts(2026, 9, 15, 23, 50))
    assert tl.resolve(23 * 3600 + 51 * 60) == _ts(2026, 9, 15, 23, 51)
    assert tl.resolve(23 * 3600 + 59 * 60 + 59) == _ts(2026, 9, 15, 23, 59, 59)
    assert tl.resolve(5) == _ts(2026, 9, 16, 0, 0, 5)          # passage de minuit
    assert tl.resolve(3600) == _ts(2026, 9, 16, 1, 0)


def test_timeline_process_started_just_before_midnight():
    tl = Timeline(_ts(2026, 9, 15, 23, 59, 58))
    assert tl.resolve(3) == _ts(2026, 9, 16, 0, 0, 3)


def test_timeline_small_backwards_step_is_not_a_new_day():
    tl = Timeline(_ts(2026, 9, 15, 12, 0))
    tl.resolve(12 * 3600 + 10)
    assert tl.resolve(12 * 3600 + 5) == _ts(2026, 9, 15, 12, 0, 5)


# --- Lunar Client (profiles/1.20, Fabric « Ichor » 1.20.6), lignes copiées de vrais logs ---------
LUNAR_MENU_AND_SOLO = [
    "[01:53:10] [Ixeris Event Polling Thread/INFO]: Using GlfwEventHandler",
    "[01:53:18] [Render thread/INFO]: [LC] Setting up listeners...",
    "[01:53:19] [Thread-16/INFO]: [LC Assets] Connecting to Authenticator to obtain JWT, no previous connection.",
    "[01:53:41] [Render thread/INFO]: Started 10 worker threads",
    "[01:53:42] [Render thread/INFO]: Stopping worker threads",
    "[01:53:43] [Render thread/INFO]: [STDOUT]: Pause - Unknown - 3599ms",
    "[01:57:43] [Render thread/WARN]: [LC] Took longer than 100ms to shut down background scheduler!",
]


def test_lunar_1_20_log_has_no_solo_signal(parser):
    """Le log de Lunar 1.20 ne contient AUCUNE ligne « Server thread » (ni serveur intégré, ni
    monde) : une partie solo y est indiscernable du menu. Ce test fige ce constat (« Connecting to
    Authenticator » ne doit surtout pas passer pour une connexion à un serveur)."""
    assert list(parser.parse(LUNAR_MENU_AND_SOLO)) == []


def test_lunar_multi_still_detected(parser):
    kinds = [(e.kind, e.data) for e in parser.parse([
        "[21:35:54] [Render thread/INFO]: Connecting to play.elarys.fr, 25565",
        "[21:36:12] [Render thread/INFO]: Stopping!",
    ])]
    assert kinds == [("connect", {"host": "play.elarys.fr", "port": "25565"}), ("game_stop", {})]


@pytest.fixture
def paris_tz(monkeypatch):
    """Fuseau à heure d'été (Europe/Paris) : posé via TZ sous Linux ; sous Windows, celui de la machine."""
    import time
    if hasattr(time, "tzset"):
        monkeypatch.setenv("TZ", "Europe/Paris")
        time.tzset()
        yield
        monkeypatch.undo()
        time.tzset()
    else:
        yield


def _fall_back_day(year=2026):
    """Jour du passage à l'heure d'hiver dans le fuseau local (02:30 existe deux fois), ou None."""
    d = dt.date(year, 1, 1)
    while d.year == year:
        t = dt.datetime.combine(d, dt.time(2, 30))
        if t.replace(fold=1).timestamp() - t.timestamp() == 3600:
            return d
        d += dt.timedelta(days=1)
    return None


def test_timeline_repeated_hour_when_clocks_go_back(paris_tz):
    day = _fall_back_day()
    if day is None:
        pytest.skip("fuseau local sans heure d'hiver")
    at = lambda h, m, fold=0: dt.datetime.combine(day, dt.time(h, m)).replace(fold=fold).timestamp()  # noqa: E731
    tl = Timeline(at(1, 50))
    assert tl.resolve(2 * 3600 + 30 * 60) == at(2, 30)                 # 1re fois (heure d'été)
    assert tl.resolve(2 * 3600 + 59 * 60) == at(2, 59)
    assert tl.resolve(2 * 3600 + 5 * 60) == at(2, 5, fold=1)          # 2e fois : 6 min plus tard, pas 54 avant
    assert tl.resolve(2 * 3600 + 40 * 60) == at(2, 40, fold=1)
    assert tl.resolve(3 * 3600 + 1 * 60) == at(3, 1)
    tl = Timeline(at(2, 10))
    assert tl.resolve(2 * 3600 + 9 * 60) == at(2, 9)                  # petit recul : même passage


def _spring_forward_day(year=2026):
    """Jour du passage à l'heure d'été dans le fuseau local (02:30 n'existe pas), ou None."""
    d = dt.date(year, 1, 1)
    while d.year == year:
        t = dt.datetime.combine(d, dt.time(2, 30))
        if dt.datetime.fromtimestamp(t.timestamp()).replace(tzinfo=None) != t:
            return d
        d += dt.timedelta(days=1)
    return None


def test_timeline_spring_forward_keeps_order(paris_tz):
    day = _spring_forward_day()
    if day is None:
        pytest.skip("fuseau local sans heure d'été (CI en UTC)")
    tl = Timeline(dt.datetime.combine(day, dt.time(1, 50)).timestamp())
    a = tl.resolve(1 * 3600 + 59 * 60)
    b = tl.resolve(3 * 3600 + 1 * 60)                                 # 02:xx n'existe pas ce jour-là
    assert 0 < b - a <= 180

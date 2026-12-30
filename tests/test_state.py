from mctracker.state import MENU, MULTI, QUEUE, SOLO, Status, StateMachine


def states(changes):
    return [(c.at, c.status.state, c.status.server or c.status.world) for c in changes]


def connect(sm, at, host="2b2t.org", port="25565", **kw):
    return sm.feed("connect", {"host": host, "port": port}, at, **kw)


def test_solo_world_then_stop():
    sm = StateMachine()
    out = sm.feed("solo_start", {}, 10)
    out += sm.feed("solo_world", {"world": "Life Word"}, 12)
    out += sm.feed("solo_world", {"world": "Life Word"}, 300)   # sauvegarde auto : rien
    out += sm.feed("solo_stop", {}, 400)
    assert states(out) == [(10, SOLO, None), (12, SOLO, "Life Word"), (400, MENU, None)]


def test_connect_waits_for_network_confirmation():
    sm = StateMachine()
    assert connect(sm, 100) == []
    assert sm.status == Status()
    out = sm.confirm()
    assert states(out) == [(100, MULTI, "2b2t.org")]  # daté du "Connecting to"
    assert states(sm.lost(500)) == [(500, MENU, None)]


def test_failed_reconnect_burst_is_never_counted():
    sm = StateMachine()
    for t in (100, 105, 111, 116):
        assert connect(sm, t) == []
    assert sm.expire(140, 30) == []
    assert states(sm.expire(147, 30)) == []
    assert sm.pending is None and sm.status.state == MENU


def test_queue_confirms_and_splits_time():
    sm = StateMachine()
    connect(sm, 100)
    out = sm.feed("queue_start", {"target": "2b2t"}, 101)
    out += sm.feed("queue_end", {}, 160)
    assert states(out) == [(100, MULTI, "2b2t.org"), (101, QUEUE, "2b2t.org"), (160, MULTI, "2b2t.org")]


def test_connected_message_without_queue_confirms():
    sm = StateMachine()
    connect(sm, 100)
    assert states(sm.feed("queue_end", {}, 102)) == [(100, MULTI, "2b2t.org")]


def test_disconnect_and_game_stop():
    sm = StateMachine()
    connect(sm, 100)
    sm.confirm()
    assert states(sm.feed("disconnect", {"reason": "Timed out"}, 200)) == [(200, MENU, None)]
    connect(sm, 210)
    sm.confirm()
    assert states(sm.feed("game_stop", {}, 300)) == [(300, MENU, None)]


def test_transfer_keeps_original_server_name():
    sm = StateMachine()
    connect(sm, 100, "amis.aternos.me")
    sm.confirm()
    assert sm.feed("transfer", {}, 150) == []
    assert connect(sm, 150, "185.107.194.52", "32314") == []
    assert sm.status == Status(MULTI, "amis.aternos.me")
    assert sm.confirm() == []                          # même serveur : pas de nouveau segment
    assert sm.current.host == "185.107.194.52"
    assert states(sm.lost(900)) == [(900, MENU, None)]


def test_failed_transfer_ends_multi_at_transfer_time():
    sm = StateMachine()
    connect(sm, 100, "amis.aternos.me")
    sm.confirm()
    sm.feed("transfer", {}, 150)
    connect(sm, 150, "185.107.194.52", "32314")
    assert states(sm.expire(200, 30)) == [(150, MENU, None)]


def test_new_connection_while_online_closes_previous_server():
    sm = StateMachine()
    connect(sm, 100, "a.example")
    sm.confirm()
    out = connect(sm, 200, "b.example")
    out += sm.confirm()
    assert states(out) == [(200, MENU, None), (200, MULTI, "b.example")]


def test_log_only_mode_confirms_immediately():
    sm = StateMachine()
    assert states(connect(sm, 100, log_only=True)) == [(100, MULTI, "2b2t.org")]


def test_lost_ignored_while_a_new_attempt_is_pending():
    sm = StateMachine()
    connect(sm, 100, "a.example")
    sm.confirm()
    sm.feed("transfer", {}, 150)
    connect(sm, 150, "1.2.3.4", "25566")
    assert sm.lost(155) == []


def test_solo_while_online_switches():
    sm = StateMachine()
    connect(sm, 100)
    sm.confirm()
    assert states(sm.feed("solo_start", {}, 300)) == [(300, SOLO, None)]
    assert sm.current is None

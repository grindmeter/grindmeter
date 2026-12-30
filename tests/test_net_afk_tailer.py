import os
import time

from mctracker.afk import AfkDetector
from mctracker.net import Conn, Resolver, Target, match, norm_ip
from mctracker.tailer import LogTail

# --- net ---------------------------------------------------------------------------

def fake_resolver(ips=None, srv=None):
    ips = ips or {}
    srv = srv or {}
    return Resolver(ips=lambda h: frozenset(ips.get(h, ())), srv=lambda h: srv.get(h))


def test_resolve_with_srv():
    r = fake_resolver({"2b2t.org": ["1.1.1.1"], "connect.2b2t.org": ["2.2.2.2", "2.2.2.3"]},
                      {"2b2t.org": ("connect.2b2t.org", 25565)})
    t = r.resolve("2b2t.org", 25565)
    assert t.host_ips == {"1.1.1.1"} and t.srv == ("connect.2b2t.org", 25565)
    assert t.srv_ips == {"2.2.2.2", "2.2.2.3"}


def test_resolve_ip_literal_skips_dns():
    r = Resolver(ips=lambda h: 1 / 0, srv=lambda h: 1 / 0)
    assert r.resolve("185.107.194.52", 32314).host_ips == {"185.107.194.52"}


def test_resolve_cached():
    calls = []
    r = Resolver(ips=lambda h: calls.append(h) or frozenset({"9.9.9.9"}), srv=lambda h: None)
    r.resolve("a.example", 25565)
    r.resolve("A.example", 25565)
    assert calls == ["a.example"]


def test_match_variants_and_ignored_ports():
    t = Target("2b2t.org", 25565, frozenset({"1.1.1.1"}), ("connect.2b2t.org", 25570), frozenset({"2.2.2.2"}))
    auth = Conn("10.0.0.2", 50000, "1.1.1.1", 443)
    other = Conn("10.0.0.2", 50001, "8.8.8.8", 25565)
    assert match(t, [auth, other]) is None
    srv = Conn("10.0.0.2", 50002, "2.2.2.2", 25570)
    c, variant = match(t, [auth, other, srv])
    assert c == srv and "cible SRV" in variant and "port SRV" in variant
    direct = Conn("10.0.0.2", 50003, "::ffff:1.1.1.1", 25565)
    c, variant = match(t, [srv, direct])
    assert c == direct and variant == "IP de 2b2t.org, port logué"


def test_norm_ip():
    assert norm_ip("::ffff:1.2.3.4") == "1.2.3.4"
    assert norm_ip("2001:DB8::1") == "2001:db8::1"


# --- afk ---------------------------------------------------------------------------

class FakeInput:
    available = True

    def __init__(self):
        self.idle = 0.0
        self.fg = 10

    def idle_seconds(self):
        return self.idle

    def foreground_pid(self):
        return self.fg


def test_afk_idle_backdated_to_last_input():
    p = FakeInput()
    d = AfkDetector(p, idle_minutes=5, unfocused_minutes=5)
    p.idle = 299
    d.sample(1000)
    assert d.state(10, 1000) == (0, 1000)
    p.idle = 300
    d.sample(1001)
    assert d.state(10, 1001) == (1, 701)
    p.idle = 1
    d.sample(1010)
    assert d.state(10, 1010) == (0, 1010)


def test_afk_unfocused_window_per_instance():
    p = FakeInput()
    d = AfkDetector(p, idle_minutes=5, unfocused_minutes=5)
    p.fg = 10                                  # l'instance 10 est au premier plan
    for t in range(0, 400, 5):
        d.sample(t)
        a10, a11 = d.state(10, t), d.state(11, t)
    assert a10 == (0, 395)
    assert a11 == (1, 0)                       # l'autre instance : AFK depuis le début
    p.fg = 11
    d.sample(400)
    assert d.state(11, 400) == (0, 400)


def test_afk_unknown_without_probe():
    from mctracker.afk import NullInputProbe
    d = AfkDetector(NullInputProbe())
    d.sample(5)
    assert d.state(10, 5) == (None, 5)


# --- tailer ------------------------------------------------------------------------

def test_tail_incremental_and_partial_lines(tmp_path):
    f = tmp_path / "latest.log"
    f.write_bytes(b"[10:00:00] a\n[10:00:01] b")
    t = LogTail(f)
    assert t.read_new() == ["[10:00:00] a"]
    assert t.read_new() == []
    with f.open("ab") as fh:
        fh.write(" suite\n[10:00:02] Cr\xc3\xa9a\n".encode("latin-1"))
    assert t.read_new() == ["[10:00:01] b suite", "[10:00:02] Créa"]


def test_tail_waits_for_new_log_after_process_start(tmp_path):
    f = tmp_path / "latest.log"
    f.write_text("[09:00:00] ancienne partie\n")
    old = time.time() - 600
    os.utime(f, (old, old))
    t = LogTail(f, not_before=time.time())
    assert t.read_new() is None                # log de la partie précédente : ignoré
    f.write_text("[10:00:00] nouvelle\n")
    assert t.read_new() == ["[10:00:00] nouvelle"]


def test_tail_missing_file_and_recreation(tmp_path):
    f = tmp_path / "latest.log"
    t = LogTail(f)
    assert t.read_new() is None
    f.write_text("[10:00:00] un\n[10:00:01] deux\n")
    assert len(t.read_new()) == 2
    f.unlink()
    f.write_text("[11:00:00] neuf\n")          # recréé (autre inode ou plus petit)
    assert t.read_new() == ["[11:00:00] neuf"]


def test_tail_corrupted_bytes_and_nuls_do_not_break_reading(tmp_path):
    """Log abîmé (octets non UTF-8, zéros laissés par un arrêt brutal) : lu quand même, rien ne plante."""
    from mctracker.logparser import LogParser
    import tomllib
    from mctracker import config
    log = tmp_path / "latest.log"
    log.write_bytes(b"[10:00:00] [Render thread/INFO]: ok\n\xff\xfe\x00\x00garbage\x00\n"
                    + b"\x00" * 4096 + b"\n[10:00:05] [Render thread/INFO]: Connecting to 2b2t.org, 25565\n")
    tail = LogTail(log)
    lines = tail.read_new()
    assert lines and lines[0].endswith("ok") and "Connecting to 2b2t.org" in lines[-1]
    events = LogParser(tomllib.loads(config.default_config_text())["logs"]["events"]).parse(lines)
    assert [e.kind for e in events][-1] == "connect"


def test_tail_huge_log_is_read_in_bounded_chunks(tmp_path, monkeypatch):
    """Gros log au premier passage : lu par tranches de MAX_READ, cycle après cycle, sans rien perdre."""
    from mctracker import tailer
    monkeypatch.setattr(tailer, "MAX_READ", 1000)
    log = tmp_path / "latest.log"
    log.write_text("".join(f"[10:00:00] [main/INFO]: ligne {i:05d}\n" for i in range(500)), encoding="utf-8")
    tail = LogTail(log)
    got, cycles = [], 0
    while (lines := tail.read_new()):
        assert len("\n".join(lines)) <= 1000
        got += lines
        cycles += 1
    assert len(got) == 500 and got[-1].endswith("ligne 00499") and cycles > 10

import builtins
from pathlib import Path

from mctracker import worldlock


def test_free_missing_and_locked(tmp_path, monkeypatch):
    f = tmp_path / "session.lock"
    assert worldlock.is_locked(f) is None                        # absent
    f.write_bytes(b"\x00\x00\x00\x00")
    assert worldlock.is_locked(f) is False                       # monde fermé : lecture possible

    real_open = builtins.open

    class Locked:                                                # verrou Minecraft : read(1) -> EACCES
        def read(self, n):
            raise PermissionError(13, "Permission denied")

        def close(self):
            pass

    monkeypatch.setattr(worldlock, "open", lambda *a, **k: Locked(), raising=False)
    assert worldlock.is_locked(f) is True

    def deny(*a, **k):                                           # PermissionError à l'ouverture : pas un verrou
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(worldlock, "open", deny, raising=False)
    assert worldlock.is_locked(f) is None


def test_open_worlds_uses_folder_names(tmp_path):
    for n in ("A", "B", "C"):
        (tmp_path / "saves" / n).mkdir(parents=True)
    (tmp_path / "saves" / "fichier.txt").write_text("x")
    out = worldlock.open_worlds([tmp_path / "saves", tmp_path / "absent"],
                                probe=lambda p: p.parent.name in ("A", "C"))
    assert out == ["A", "C"]

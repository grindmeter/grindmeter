"""Deuxième lancement : il réveille l'instance en cours au lieu d'afficher « tourne déjà »."""
import json
import sys
import threading
import types

import pytest

from mctracker import paths, tray, wakeup
from mctracker.singleton import SingleInstance

windows = pytest.mark.skipif(sys.platform != "win32", reason="événement nommé Windows")


def test_event_name_depends_on_the_data_folder(tmp_path):
    a, b = wakeup.event_name(tmp_path / "a" / "tracker.lock"), wakeup.event_name(tmp_path / "b" / "tracker.lock")
    assert a != b and a.startswith("Local\\Grindmeter-show-")
    assert str(tmp_path) not in a


def test_nobody_listening(tmp_path):
    assert wakeup.request_show(tmp_path / "tracker.lock") is False


@windows
def test_each_request_shows_the_window_and_stop_ends_the_thread(tmp_path):
    lock, shown = tmp_path / "tracker.lock", threading.Semaphore(0)
    calls = []

    def show():
        calls.append(1)
        shown.release()
        if len(calls) == 1:
            raise RuntimeError("fenêtre occupée")        # n'arrête pas l'écoute

    listener = wakeup.ShowListener(lock, show)
    assert listener.start()
    for _ in range(2):
        assert wakeup.request_show(lock)
        assert shown.acquire(timeout=5)
    listener.stop()
    assert len(calls) == 2                               # l'arrêt n'ouvre pas la fenêtre
    assert wakeup.request_show(lock) is False


@windows
@pytest.mark.parametrize("at_login", [False, True])
def test_second_launch_wakes_the_first_without_dialog(cfg, tmp_path, monkeypatch, at_login):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    paths.settings_file().write_text(json.dumps({"language": "fr"}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pystray", types.ModuleType("pystray"))
    boxes, shown = [], threading.Event()
    monkeypatch.setattr(tray, "message_box", lambda text, error=False: boxes.append(text))
    listener = wakeup.ShowListener(paths.lock_file(), shown.set)
    listener.start()
    try:
        with SingleInstance(paths.lock_file()):
            assert tray.main(cfg, at_login=at_login) == 2
        assert shown.wait(0.5 if at_login else 5) is not at_login      # démarrage de Windows : silencieux
    finally:
        listener.stop()
    assert boxes == []

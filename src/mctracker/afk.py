"""Détection AFK : pas d'entrée clavier/souris depuis X min OU fenêtre du jeu pas au premier plan
depuis Y min (`afk_threshold_minutes`, `afk_unfocused_minutes`).

Quand une instance devient AFK, l'AFK est daté du début de l'inactivité (dernière entrée, ou
perte du premier plan) : ces minutes-là n'étaient pas du jeu.
Sous Windows : GetLastInputInfo + GetForegroundWindow/GetWindowThreadProcessId (ctypes).
Ailleurs (tests sous WSL) : sonde nulle, AFK inconnu.
"""
from __future__ import annotations

import sys
from typing import Protocol


class InputProbe(Protocol):
    available: bool

    def idle_seconds(self) -> float | None: ...
    def foreground_pid(self) -> int | None: ...


class NullInputProbe:
    available = False

    def idle_seconds(self) -> float | None:
        return None

    def foreground_pid(self) -> int | None:
        return None


class WindowsInputProbe:
    available = True

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        self._ct = ctypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.GetTickCount.restype = wintypes.DWORD
        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self._lii = LASTINPUTINFO()
        self._lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        self._dword = wintypes.DWORD

    def idle_seconds(self) -> float | None:
        if not self._user32.GetLastInputInfo(self._ct.byref(self._lii)):
            return None
        # compteurs 32 bits en ms : la soustraction modulo 2^32 gère le rebouclage (~49 jours)
        ms = (self._kernel32.GetTickCount() - self._lii.dwTime) & 0xFFFFFFFF
        return ms / 1000.0

    def foreground_pid(self) -> int | None:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = self._dword(0)
        self._user32.GetWindowThreadProcessId(hwnd, self._ct.byref(pid))
        return pid.value or None


def default_probe() -> InputProbe:
    if sys.platform == "win32":
        try:
            return WindowsInputProbe()
        except (OSError, AttributeError):
            pass
    return NullInputProbe()


class AfkDetector:
    def __init__(self, probe: InputProbe, *, idle_minutes: float = 5, unfocused_minutes: float = 5):
        self.probe = probe
        self.idle_limit = idle_minutes * 60.0
        self.unfocused_limit = unfocused_minutes * 60.0
        self.last_input: float | None = None
        self.foreground: int | None = None
        self._unfocused_since: dict[int, float] = {}

    @property
    def available(self) -> bool:
        return self.probe.available

    def sample(self, now: float) -> None:
        """Une lecture par cycle, partagée par toutes les instances."""
        idle = self.probe.idle_seconds()
        self.last_input = None if idle is None else now - idle
        self.foreground = self.probe.foreground_pid()

    def state(self, pid: int, now: float) -> tuple[int | None, float]:
        """(afk, depuis) : afk = 1/0, ou None si inconnu."""
        if not self.available:
            return None, now
        if self.foreground == pid:
            self._unfocused_since.pop(pid, None)
        else:
            self._unfocused_since.setdefault(pid, now)
        since: list[float] = []
        if self.last_input is not None and now - self.last_input >= self.idle_limit:
            since.append(self.last_input)
        unf = self._unfocused_since.get(pid)
        if unf is not None and now - unf >= self.unfocused_limit:
            since.append(unf)
        return (1, min(since)) if since else (0, now)

    def forget(self, pid: int) -> None:
        self._unfocused_since.pop(pid, None)

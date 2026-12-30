"""Faits bruts sur un processus java, SANS ligne de commande ni dossier de travail.

Sous Windows, `cmdline()` passe par NtQueryInformationProcess et `cwd()` lit la mémoire du
processus (ReadProcessMemory sur le PEB) : deux comportements typiques des voleurs de tokens.
On n'utilise que des informations publiques : nom et chemin de l'exe, heure de création,
nom du processus parent, fenêtres du processus (EnumWindows : classe `GLFW30`). Le titre et la
classe ne sont lus que pour les fenêtres des processus java (pid vérifié d'abord).
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol

GLFW_CLASS = "GLFW30"

# Runtime java fourni par le launcher -> launcher (sous-chaîne du chemin de l'exe, minuscules)
EXE_LAUNCHERS: tuple[tuple[str, str], ...] = (
    ("\\modrinthapp\\", "modrinth"),
    ("\\com.modrinth.theseus\\", "modrinth"),
    ("\\curseforge\\", "curseforge"),
    ("\\.lunarclient\\", "lunar"),
    ("\\prismlauncher\\", "prism"),
    ("\\polymc\\", "polymc"),
    ("\\multimc\\", "multimc"),
    ("\\atlauncher\\", "atlauncher"),
    ("\\gdlauncher", "gdlauncher"),
    ("\\.minecraft\\runtime\\", "official"),
    ("\\packages\\microsoft.4297127d64ec6_", "official"),     # launcher du Store
)

_TITLE_RE = re.compile(r"^(?:Minecraft\*?|Lunar Client)\s*\(?(?P<mc>\d[\w.\-]*)")



# --- faits bruts sur un processus (sans cmdline ni cwd) ----------------------------------

@dataclass(frozen=True)
class Window:
    cls: str
    title: str
    visible: bool


@dataclass(frozen=True)
class ProcFacts:
    pid: int
    create_time: float
    name: str
    exe: str | None
    parent: str | None
    windows: tuple[Window, ...] = ()

    @property
    def game_window(self) -> Window | None:
        return next((w for w in self.windows if w.cls == GLFW_CLASS), None)


def launcher_from_exe(exe: str | None) -> str | None:
    low = (exe or "").replace("/", "\\").lower()
    return next((name for frag, name in EXE_LAUNCHERS if frag in low), None)


def mc_from_title(title: str | None) -> str | None:
    m = _TITLE_RE.match(title or "")
    return m["mc"] if m else None



# --- Windows : fenêtres par pid (EnumWindows), aucune lecture de mémoire ---------------

class WindowApi(Protocol):
    """Accès minimal aux fenêtres (user32 sous Windows, faux objet dans les tests)."""
    def enum(self, on_window: Callable[[int], None]) -> None: ...
    def pid(self, hwnd: int) -> int: ...
    def cls(self, hwnd: int) -> str: ...
    def title(self, hwnd: int) -> str: ...
    def visible(self, hwnd: int) -> bool: ...


def collect_windows(api: WindowApi, pids: Iterable[int]) -> dict[int, list[Window]]:
    """Fenêtres des seuls processus `pids`. Le pid de chaque fenêtre est vérifié D'ABORD :
    pour une fenêtre d'un autre programme, ni la classe ni le titre ne sont lus. Pour un
    processus de `pids`, le titre n'est lu que pour une fenêtre GLFW ou visible."""
    wanted = set(pids)
    found: dict[int, list[Window]] = {}
    if not wanted:
        return found

    def on_window(hwnd: int) -> None:
        pid = api.pid(hwnd)
        if pid not in wanted:
            return
        cls = api.cls(hwnd)
        visible = api.visible(hwnd)
        if cls == GLFW_CLASS or visible:
            found.setdefault(pid, []).append(Window(cls, api.title(hwnd), visible))

    api.enum(on_window)
    return found


class _User32:
    """WindowApi sur user32 (EnumWindows, GetWindowThreadProcessId, GetClassNameW, GetWindowTextW)."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct, self._wt = ctypes, wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        self._proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self._proto, wintypes.LPARAM]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        self._u = u
        self._cls_buf = ctypes.create_unicode_buffer(256)
        self._title_buf = ctypes.create_unicode_buffer(512)

    def enum(self, on_window: Callable[[int], None]) -> None:
        def cb(hwnd: int, _: int) -> bool:
            try:
                on_window(hwnd)
            except Exception:       # une exception ne doit pas traverser le rappel ctypes
                pass
            return True
        self._u.EnumWindows(self._proto(cb), 0)

    def pid(self, hwnd: int) -> int:
        out = self._wt.DWORD(0)
        self._u.GetWindowThreadProcessId(hwnd, self._ct.byref(out))
        return out.value

    def cls(self, hwnd: int) -> str:
        self._cls_buf.value = ""
        self._u.GetClassNameW(hwnd, self._cls_buf, 256)
        return self._cls_buf.value

    def title(self, hwnd: int) -> str:
        self._title_buf.value = ""
        self._u.GetWindowTextW(hwnd, self._title_buf, 512)
        return self._title_buf.value

    def visible(self, hwnd: int) -> bool:
        return bool(self._u.IsWindowVisible(hwnd))


def windows_by_pid(pids: Iterable[int]) -> dict[int, list[Window]]:
    """Fenêtres des processus `pids` seulement (voir `collect_windows`)."""
    pids = set(pids)
    if sys.platform != "win32" or not pids:
        return {}
    return collect_windows(_User32(), pids)


Key = tuple[int, float]          # (pid, heure de création) : identité d'un processus


def scan_java(java_names: Iterable[str], skip: Iterable[Key] = ()) -> tuple[list[ProcFacts], set[Key]]:
    """Processus java : (faits des processus hors `skip`, clés de TOUS les java vivants).
    JAMAIS cmdline() ni cwd(). Exe, parent et fenêtres ne sont lus que pour les non-`skip`."""
    import psutil

    names = {n.lower() for n in java_names}
    skip = set(skip)
    alive: set[Key] = set()
    todo = []
    for proc in psutil.process_iter(["name", "create_time"]):
        name = (proc.info.get("name") or "").lower()
        if name not in names:
            continue
        key = (proc.pid, proc.info.get("create_time") or 0.0)
        alive.add(key)
        if key not in skip:
            todo.append((proc, name, key[1]))
    wins = windows_by_pid({proc.pid for proc, _, _ in todo}) if todo else {}
    out = []
    for proc, name, ctime in todo:
        try:
            exe = proc.exe()
        except (psutil.Error, OSError):
            exe = None
        parent = None
        try:
            par = proc.parent()
            parent = par.name() if par else None
        except (psutil.Error, OSError):
            pass
        out.append(ProcFacts(proc.pid, ctime, name, exe, parent, tuple(wins.get(proc.pid, ()))))
    return out, alive


def java_facts(java_names: Iterable[str]) -> list[ProcFacts]:
    return scan_java(java_names)[0]

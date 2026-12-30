"""Log interne du tracker, avec rotation et filtre anti-fuite : secrets masqués, dossier
utilisateur remplacé par « ~ » (le nom du compte Windows n'apparaît pas dans tracker.log)."""
from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

# Ceinture + bretelles : même si une ligne de commande finissait par erreur dans un log,
# les valeurs sensibles seraient masquées.
_SECRET_RE = re.compile(
    r"(--(?:accessToken|uuid|xuid|clientId|session|userProperties)[\s=]+)\S+"
    r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+",  # JWT (token Microsoft/Minecraft)
    re.IGNORECASE,
)


def redact(text: str) -> str:
    return _SECRET_RE.sub(lambda m: (m.group(1) or "") + "<redacted>", text)


def _short_path(path: str) -> str | None:
    """Nom court 8.3 (C:\\Users\\JEAND~1) : il apparaît dans certains chemins (TEMP…)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))
        return buf.value if 0 < n < len(buf) else None
    except Exception:  # noqa: BLE001 - au pire, pas de forme courte
        return None


def home_pattern(home: str | os.PathLike[str] | None = None) -> re.Pattern[str] | None:
    """Toutes les écritures du dossier utilisateur : `\\` ou `/`, `\\\\` (repr d'un chemin dans
    une exception), casse ignorée, nom court 8.3. Pas pour un préfixe d'un autre nom
    (« C:\\Users\\jean » ne touche pas « C:\\Users\\jeanne »). None si le dossier est une racine."""
    home = os.fspath(home) if home is not None else os.path.expanduser("~")
    forms: set[str] = set()
    for v in filter(None, (home, _short_path(home))):
        v = v.rstrip("\\/")
        if not re.search(r"[\\/][^\\/]", v):        # "", "/", "C:" : on masquerait tout
            continue
        back, fwd = v.replace("/", "\\"), v.replace("\\", "/")
        forms |= {back, fwd, back.replace("\\", "\\\\")}
    if not forms:
        return None
    alts = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    # un point ne coupe que s'il continue un nom (« jean.dupont ») : pas le point final d'une phrase
    return re.compile(rf"(?:{alts})(?![\w\-]|\.[\w\-])", re.IGNORECASE)


class RedactFilter(logging.Filter):
    """Appliqué au message, à la trace d'une exception et à la pile (stack_info)."""

    def __init__(self, home: str | os.PathLike[str] | None = None):
        super().__init__()
        self._home = home_pattern(home)

    def clean(self, text: str) -> str:
        text = redact(text)
        return self._home.sub("~", text) if self._home else text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.clean(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.clean(record.exc_text)
        if record.stack_info:
            record.stack_info = self.clean(record.stack_info)
        return True


def setup(cfg: dict[str, Any], log_path: Path, *, console: bool = False) -> None:
    log_cfg = cfg.get("logging", {})
    log_path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("mctracker")
    root.setLevel(log_cfg.get("level", "INFO"))
    root.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_path,
            maxBytes=int(log_cfg.get("max_bytes", 1_000_000)),
            backupCount=int(log_cfg.get("backup_count", 3)),
            encoding="utf-8",
        )
    ]
    if console:
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(RedactFilter())
        root.addHandler(h)

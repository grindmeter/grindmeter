"""Dashboard local (Flask) : une page statique + `/api/dashboard` (JSON).

- Vraie base : ouverte en **lecture seule** à chaque requête (le tracker écrit en parallèle,
  en WAL ; le dashboard ne peut rien modifier).
- Démo (`--demo`) : base générée en mémoire au démarrage, la vraie base n'est jamais ouverte.
- Écoute sur 127.0.0.1 seulement (config `[dashboard]`). Tout est servi en local, sans CDN.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Callable, Iterator

from flask import Flask, Response, jsonify, request, send_from_directory

from .. import stats
from ..store import Store
from .payload import build_payload, parse_range, readonly_store  # noqa: F401 (réexportés)

CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'; frame-src 'none'; "
       "frame-ancestors 'none'")
STATIC = Path(str(resources.files("mctracker.web").joinpath("static")))


def create_app(*, db_path: Path | None = None, demo_store: Store | None = None,
               include_afk: bool = False, clock: Callable[[], float] | None = None,
               server_colors: list[str] | None = None,
               aliases: "stats.Aliases | Callable[[], stats.Aliases] | None" = None) -> Flask:
    """`db_path` (vraie base, lecture seule) OU `demo_store` (base en mémoire).
    `aliases` : fixe, ou fonction relue à chaque requête (config modifiée sans relancer)."""
    if (db_path is None) == (demo_store is None):
        raise ValueError("donner db_path ou demo_store, pas les deux")
    import time
    clock = clock or time.time
    app = Flask(__name__, static_folder=None)
    lock = threading.Lock()

    @contextmanager
    def open_store() -> Iterator[Store | None]:
        if demo_store is not None:
            with lock:                     # connexion en mémoire partagée entre threads
                yield demo_store
            return
        assert db_path is not None
        if not db_path.exists():
            yield None
            return
        store = Store(db_path, readonly=True)
        try:
            yield store
        finally:
            store.close()

    allowed_hosts = {"127.0.0.1", "localhost", "[::1]"}

    @app.before_request
    def only_local_host() -> Response | None:
        """Anti « DNS rebinding » : une page web quelconque ne peut pas lire le dashboard en
        faisant pointer son nom de domaine vers 127.0.0.1 (l'en-tête Host serait celui du site)."""
        host = (request.host or "").rsplit(":", 1)[0] if not request.host.startswith("[") \
            else request.host.split("]")[0] + "]"
        if host.lower() not in allowed_hosts:
            return Response("Forbidden", status=403)
        return None

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy", CSP)
        return resp

    @app.get("/")
    def index() -> Response:
        return send_from_directory(STATIC, "index.html", max_age=0)

    @app.get("/static/<path:name>")
    @app.get("/<path:name>")
    def static_file(name: str) -> Response:   # la page référence ses fichiers en relatif
        return send_from_directory(STATIC, name, max_age=0)

    @app.get("/api/dashboard")
    def api() -> tuple[Response, int] | Response:
        payload, status = build_payload(
            open_store, request.args, now=clock(), include_afk=include_afk,
            demo=demo_store is not None, server_colors=server_colors, aliases=aliases)
        return jsonify(payload), status

    return app


def serve(app: Flask, host: str, port: int, open_browser: bool = True) -> None:
    from werkzeug.serving import make_server

    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    server = make_server(host, port, app, threaded=True)
    url = f"http://{host}:{port}/"
    print(f"Dashboard : {url}  (Ctrl+C pour arrêter)")
    if open_browser:
        import webbrowser
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

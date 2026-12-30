"""Audit de sécurité (docs/AUDIT-SECURITE.md) : un test par faille corrigée / propriété garantie."""
import gzip
import inspect
import os
import re
import sys
from pathlib import Path

import pytest

from mctracker import importer, tailer
from mctracker.api import ALIAS_MAX, WindowApi
from mctracker.store import Store
from mctracker.web import app as web

from test_window_api import env, offer  # noqa: F401 (fixture)

STATIC = Path(__file__).resolve().parent.parent / "src" / "mctracker" / "web" / "static"

# Surface exposée à JavaScript : toute nouvelle méthode publique doit être ajoutée ici EN CONNAISSANCE
# DE CAUSE (relire docs/AUDIT-SECURITE.md : aucune ne doit lire/écrire un fichier arbitraire ni exécuter).
ALLOWED_API = {
    "about", "add_instance", "dashboard", "dismiss_prompt", "export_csv", "get_plan", "get_settings", "get_state", "launcher_folders",
    "migration_run", "migration_status", "onboarding_finish", "onboarding_import", "onboarding_instances",
    "onboarding_needed", "onboarding_preview", "open_launcher_folder", "open_log", "pick_folder",
    "remove_alias", "remove_instance", "set_alias", "set_license", "set_setting", "set_tracking", "strings", "suggest_folders",
}


def test_js_api_surface_is_exactly_the_reviewed_list():
    public = {n for n, v in inspect.getmembers(WindowApi) if not n.startswith("_") and callable(v)}
    assert public == ALLOWED_API
    # aucun attribut public non appelable qui exposerait un objet interne (pywebview parcourt les attributs)
    attrs = {n for n in vars(WindowApi) if not n.startswith("_") and not callable(getattr(WindowApi, n))}
    assert attrs <= {"TOGGLES"}


def test_no_api_method_takes_a_path_from_the_page():
    """Aucune méthode js_api n'accepte de chemin : dossiers désignés par un identifiant opaque, fichier d'export
    choisi dans la boîte native ouverte côté Python."""
    for name in ALLOWED_API:
        params = set(inspect.signature(getattr(WindowApi, name)).parameters) - {"self"}
        assert not params & {"path", "folder", "dir", "directory", "file", "filename", "file_path", "command",
                             "cmd", "url", "dest", "target", "output"}, name


def test_launcher_folder_key_is_whitelisted(env):
    opened = []
    api = WindowApi(env, opener=opened.append)
    for key in ("../..", "official/../..", "C:\\Windows", "", "<img>", None):
        assert api.open_launcher_folder(key) is False
    assert opened == []


def test_add_instance_refuses_files_and_non_instances(env, tmp_path):
    api = WindowApi(env)
    f = tmp_path / "file.txt"
    f.write_text("x")
    assert api.add_instance(offer(api, f))["code"] == "not_a_folder"
    assert api.add_instance(offer(api, tmp_path / "nope"))["code"] == "not_a_folder"
    (tmp_path / "plain").mkdir()
    assert api.add_instance(offer(api, tmp_path / "plain"))["code"] == "not_an_instance"
    assert api.add_instance(offer(api, "..\\..\\..\\Windows\\System32"))["code"] in ("not_a_folder", "not_an_instance")
    assert env.settings.get("instances") == []


def test_add_instance_accepts_only_ids_offered_by_python(env, tmp_path):
    """Une page compromise ne peut pas désigner un dossier : chemins, ids inventés et objets sont refusés."""
    inst = tmp_path / "inst"
    (inst / "logs").mkdir(parents=True)
    api = WindowApi(env, folder_picker=lambda: str(inst))
    for bogus in (str(inst), "C:\\Windows", "x" * 16, "", None, 3, {"id": "x"}, ["a"]):
        assert api.add_instance(bogus)["code"] == "unknown_choice"
    assert env.settings.get("instances") == []
    picked = api.pick_folder()
    assert picked["path"] == str(inst) and api.add_instance(picked["id"]) == {"path": str(inst)}


def test_settings_cannot_write_dangerous_keys_through_the_api(env):
    api = WindowApi(env)
    for key in ("instances", "advanced", "license", "first_run_done", "../x", "__class__"):
        assert "error" in api.set_setting(key, "x" if key != "advanced" else {"a": 1})
    assert env.settings.get("advanced") == {} and env.settings.get("license") is None


def test_alias_input_is_bounded_and_kind_checked(env):
    api = WindowApi(env)
    assert "error" in api.set_alias("../etc", "a", "b")
    assert "error" in api.set_alias("servers", "a" * (ALIAS_MAX + 1), "b")
    assert "error" in api.set_alias("servers", "a", "b" * (ALIAS_MAX + 1))
    assert "settings" in api.set_alias("servers", "<img src=x onerror=1>", "ok")      # stocké tel quel, rendu en texte


def test_gzip_bomb_is_truncated_not_expanded(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "MAX_LOG_BYTES", 2 * 1024 * 1024)
    p = tmp_path / "2024-01-01-1.log.gz"
    with gzip.open(p, "wb") as fh:
        for _ in range(40):
            fh.write(b"[12:00:00] [main/INFO]: " + b"x" * 1_000_000 + b"\n")      # 40 Mo décompressés
    lines, error = importer.read_lines(p)
    assert error and "volumineux" in error
    assert sum(len(x) for x in lines) <= 4 * 1024 * 1024


def test_oversized_file_is_refused_without_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "MAX_LOG_BYTES", 10)
    p = tmp_path / "latest.log"
    p.write_bytes(b"x" * 100)
    assert importer.read_lines(p) == ([], "fichier trop volumineux")


@pytest.mark.skipif(sys.platform == "win32", reason="liens symboliques : droits requis sous Windows")
def test_symlinked_logs_are_not_followed(tmp_path):
    logs = tmp_path / "inst" / "logs"
    logs.mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    os.symlink(secret, logs / "2024-01-01-1.log.gz")
    os.symlink(secret, logs / "latest.log")
    (logs / "2024-01-02-1.log.gz").write_bytes(gzip.compress(b"[12:00:00] [main/INFO]: ok\n"))
    names = [f.name for f in importer.find_files(str(tmp_path / "inst"))]
    assert names == ["2024-01-02-1.log.gz"]


def test_tailer_skips_a_huge_line_without_newline(tmp_path, monkeypatch):
    monkeypatch.setattr(tailer, "MAX_READ", 1024)
    p = tmp_path / "latest.log"
    p.write_bytes(b"A" * 5000)
    t = tailer.LogTail(p)
    for _ in range(6):
        t.read_new()
    with open(p, "ab") as fh:
        fh.write(b"\n[12:00:00] [main/INFO]: after\n")
    got = []
    for _ in range(3):
        got += t.read_new() or []
    assert any(line.endswith("after") for line in got)         # le suivi n'est pas bloqué à jamais


def test_page_has_strict_csp_and_no_inline_script():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in csp and "script-src 'self'" in csp
    assert "unsafe-inline" not in re.search(r"script-src[^;]*", csp).group(0) and "unsafe-eval" not in csp
    assert "connect-src 'self'" in csp and "object-src 'none'" in csp and "base-uri 'none'" in csp
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)                  # pas de <script> en ligne
    assert not re.search(r"\son[a-z]+\s*=", html)                          # pas de onclick=, onsubmit=…
    for js in ("app.js", "shell.js", "timefmt.js", "statsi18n.js"):
        text = (STATIC / js).read_text(encoding="utf-8")
        assert "eval(" not in text and "new Function" not in text and "document.write" not in text


def test_dashboard_server_rejects_foreign_host_and_sets_headers(tmp_path):
    app = web.create_app(demo_store=Store(":memory:"))
    c = app.test_client()
    ok = c.get("/", headers={"Host": "127.0.0.1:8765"})
    assert ok.status_code == 200
    assert "default-src 'none'" in ok.headers["Content-Security-Policy"]
    assert ok.headers["X-Content-Type-Options"] == "nosniff"
    for host in ("evil.example.com", "evil.example.com:8765", "127.0.0.1.evil.com"):
        assert c.get("/api/dashboard", headers={"Host": host}).status_code == 403
    assert c.get("/api/dashboard", headers={"Host": "localhost:8765"}).status_code in (200, 404)


def test_dashboard_static_route_blocks_path_traversal():
    c = web.create_app(demo_store=Store(":memory:")).test_client()
    for url in ("/../pyproject.toml", "/..%2f..%2fCLAUDE.md", "/%2e%2e/%2e%2e/CLAUDE.md", "/static/../../web/app.py"):
        r = c.get(url, headers={"Host": "127.0.0.1"})
        assert r.status_code == 404, url


# --- export CSV (gratuit) ----------------------------------------------------------------------

def _db_with_session(name="2b2t.org"):
    from mctracker import paths
    st = Store(paths.db_file())
    sid = st.open_session(pid=1, proc_ctime=1.0, start=1_000_000.0, instance="Survie", game_dir="C:/g",
                          launcher="modrinth", mc_version="1.21", loader=None, loader_version=None)
    st.new_segment(sid, 1_000_000.0, state="MULTI", server=name, afk=0)
    st.close_session(sid, 1_003_600.0)
    st.close()


def test_export_csv_uses_native_dialog_and_ignores_paths_from_the_page(env, tmp_path):
    _db_with_session("=HYPERLINK(\"http://x\")")
    dest = tmp_path / "out" / "mon-export"
    dest.parent.mkdir()
    asked = []
    api = WindowApi(env, file_saver=lambda name: asked.append(name) or str(dest))
    evil = tmp_path / "evil.csv"
    res = api.export_csv({"days": "", "file": str(evil), "dest": str(evil), "path": str(evil), "output": str(evil)})
    assert res == {"rows": 1, "file": "mon-export.csv"}
    assert not evil.exists() and asked and asked[0].startswith("grindmeter-") and asked[0].endswith(".csv")
    text = (dest.parent / "mon-export.csv").read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK" in text and ";=HYPERLINK" not in text          # pas de formule dans le tableur
    assert [p.name for p in dest.parent.iterdir()] == ["mon-export.csv"]  # pas de fichier temporaire laissé


def test_export_csv_cancel_and_errors(env, tmp_path, monkeypatch):
    from mctracker import export
    _db_with_session()
    assert WindowApi(env).export_csv({})["error"]                             # pas de boîte : refus
    assert WindowApi(env, file_saver=lambda n: None).export_csv({}) == {"cancelled": True}
    assert "error" in WindowApi(env, file_saver=lambda n: "x.csv").export_csv({"since": "pas une date"})
    old = tmp_path / "old.csv"
    old.write_text("ancien contenu", encoding="utf-8")

    def full_disk(slices, out, sep=";"):
        out.write("début")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(export, "write_csv", full_disk)
    res = WindowApi(env, file_saver=lambda n: str(old)).export_csv({})
    assert "No space left" in res["error"]
    assert old.read_text(encoding="utf-8") == "ancien contenu"            # l'ancien fichier n'est pas abîmé
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".grindmeter-export-")] == []


def test_export_csv_follows_stats_filters(env, tmp_path):
    from mctracker import paths
    _db_with_session("2b2t.org")
    st = Store(paths.db_file())
    sid = st.open_session(pid=2, proc_ctime=2.0, start=1_010_000.0, instance="Créatif", game_dir="C:/h",
                          launcher="official", mc_version="1.21", loader=None, loader_version=None)
    st.new_segment(sid, 1_010_000.0, state="SOLO", world="Monde", afk=0)
    st.close_session(sid, 1_010_600.0)
    st.close()
    dest = tmp_path / "f.csv"
    api = WindowApi(env, file_saver=lambda n: str(dest))
    assert api.export_csv({})["rows"] == 2
    assert api.export_csv({"instance": "créa"})["rows"] == 1
    assert api.export_csv({"server": "2b2t"})["rows"] == 1
    assert api.export_csv({"days": "7"})["rows"] == 0                       # 1970 : hors des 7 derniers jours

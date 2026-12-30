"""`mctracker probe` : rapport de la détection (sans ligne de commande) sur la vraie machine.

Outil de dev / diagnostic : la détection elle-même est dans `detect/`. Rien n'est écrit,
sauf les lignes « probe » du log interne.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any

from .detect import GLFW_CLASS, assign, identify, java_facts, scan_logs
from .discovery import InstanceResolver, discover
from .logparser import LogParser

log = logging.getLogger("mctracker.probe")


# --- commande `mctracker probe` ---------------------------------------------------------

def report(cfg: dict[str, Any]) -> str:
    """Texte du rapport."""
    resolver = InstanceResolver(cfg)
    instances = discover(cfg, resolver)
    parser = LogParser(cfg.get("logs", {}).get("events", {}))
    java = cfg.get("detection", {}).get("java_process_names", ["java.exe", "javaw.exe"])
    procs = java_facts(java)
    if not procs:
        return "Aucun processus java en cours."
    heads = scan_logs(instances, parser, min(p.create_time for p in procs))
    matched = assign(procs, heads)
    lines = []
    for p in sorted(procs, key=lambda p: p.create_time):
        ident = identify(p, matched[p.pid], resolver)
        started = dt.datetime.fromtimestamp(p.create_time).strftime("%H:%M:%S")
        lines.append(f"pid {p.pid} {p.name} lancé à {started}")
        lines.append(f"    exe     : {p.exe or '?'}")
        lines.append(f"    parent  : {p.parent or '?'}")
        for w in p.windows:
            if w.cls == GLFW_CLASS or w.title:
                lines.append(f"    fenêtre : [{w.cls}] {w.title!r}{'' if w.visible else ' (cachée)'}")
        for c in matched[p.pid][:3]:
            lines.append(f"    log     : {c.head.path} (1re ligne {c.delta:+.0f} s, "
                         f"{c.head.launch or 'pas de ligne de lancement'})")
        verdict = "CLIENT" if ident.is_client else "pas un client"
        lines.append(f"    nouvelle méthode : {verdict} ({', '.join(ident.evidence) or 'aucun indice'})"
                     + ("  ⚠ AMBIGU" if ident.ambiguous else ""))
        lines.append("")
        log.info("probe pid=%s client=%s instance=%s launcher=%s mc=%s loader=%s preuves=%s%s",
                 p.pid, ident.is_client, ident.instance, ident.launcher, ident.mc_version,
                 ident.loader, ",".join(ident.evidence), " AMBIGU" if ident.ambiguous else "")
    lines.append(f"{len(procs)} java.")
    return "\n".join(lines)


def watch(cfg: dict[str, Any], interval: float = 2.0, out=print) -> None:
    """Affiche, pour chaque java lancé, quand la fenêtre et le log apparaissent (en s après la
    création du processus), puis le résultat de la nouvelle méthode. Ctrl+C pour arrêter."""
    resolver = InstanceResolver(cfg)
    instances = discover(cfg, resolver)
    parser = LogParser(cfg.get("logs", {}).get("events", {}))
    java = cfg.get("detection", {}).get("java_process_names", ["java.exe", "javaw.exe"])
    seen: dict[int, dict[str, Any]] = {}
    out(f"Surveillance toutes les {interval:g} s (Ctrl+C pour arrêter)…")
    try:
        while True:
            now = time.time()
            stamp = time.strftime("%H:%M:%S")
            procs = java_facts(java)
            heads = scan_logs(instances, parser, min((p.create_time for p in procs), default=now))
            matched = assign(procs, heads)
            alive = set()
            for p in procs:
                alive.add(p.pid)
                st = seen.setdefault(p.pid, {"window": None, "log": None, "ident": None})
                if not st.get("announced"):
                    st["announced"] = True
                    out(f"[{stamp}] + pid {p.pid} {p.name} (créé il y a {now - p.create_time:.0f} s)"
                        f" exe={p.exe} parent={p.parent}")
                win = p.game_window
                if win and st["window"] is None:
                    st["window"] = now - p.create_time
                    out(f"[{stamp}]   pid {p.pid} fenêtre après {st['window']:.0f} s : {win.title!r}")
                cands = matched[p.pid]
                if cands and st["log"] is None:
                    st["log"] = now - p.create_time
                    out(f"[{stamp}]   pid {p.pid} log après {st['log']:.0f} s : {cands[0].head.path}"
                        f" (1re ligne {cands[0].delta:+.0f} s, {cands[0].head.launch})")
                ident = identify(p, cands, resolver)
                key = (ident.is_client, ident.instance, ident.mc_version, ident.loader, ident.ambiguous)
                if key != st["ident"]:
                    st["ident"] = key
                    out(f"[{stamp}]   pid {p.pid} => {'CLIENT' if ident.is_client else 'pas un client'}"
                        f" : {ident.instance or '–'} [{ident.launcher or '–'}] MC {ident.mc_version or '?'}"
                        f" / {ident.loader or '?'} {ident.loader_version or ''}"
                        f"{'  ⚠ AMBIGU' if ident.ambiguous else ''}")
            for pid in list(seen):
                if pid not in alive:
                    out(f"[{stamp}] - pid {pid} terminé")
                    del seen[pid]
            time.sleep(interval)
    except KeyboardInterrupt:
        out("Arrêt.")

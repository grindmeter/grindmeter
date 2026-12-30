"""Base de démonstration : quelques semaines de fausses sessions, pour voir le dashboard et la
CLI remplis sans jouer.

La démo vit **uniquement en mémoire** (`Store(":memory:")`), régénérée à chaque lancement
(relative à aujourd'hui, donc toujours « récente ») : elle ne lit ni n'écrit jamais la vraie
base. `generate()` refuse en plus toute base qui serait un fichier.

Contenu : solo (plusieurs mondes), 2b2t avec file d'attente et longs AFK (Baritone), Hypixel,
un serveur Aternos, un serveur PvP, quelques sessions importées ou reconstituées depuis le log
(AFK inconnu), des jours sans jeu (série), des sessions qui passent minuit.
"""
from __future__ import annotations

import datetime as dt
import random
import time

from .store import Store

DEMO_WEEKS = 6
SEED = 2026

# (nom, launcher, version MC, loader, version loader, gameDir)
INSTANCES = {
    "2b2t": ("official", "1.21.10", "fabric", "0.18.4", r"C:\Users\demo\AppData\Roaming\.minecraft\2b2t"),
    "Vanilla Plus": ("modrinth", "26.2", "fabric", "0.20.1",
                     r"C:\Users\demo\AppData\Roaming\ModrinthApp\profiles\Vanilla Plus"),
    "fabric-loader-1.21.10": ("official", "1.21.10", "fabric", "0.18.4",
                              r"C:\Users\demo\AppData\Roaming\.minecraft"),
    "Survie": ("curseforge", "1.21.8", "fabric", "0.17.2",
               r"C:\Users\demo\curseforge\minecraft\Instances\Survie"),
    "Fabulously Optimized": ("curseforge", "1.21.8", "fabric", "0.17.2",
                             r"C:\Users\demo\curseforge\minecraft\Instances\Fabulously Optimized"),
}

Seg = tuple[str, str | None, str | None, int | None, float]  # état, serveur, monde, afk, durée (s)

MIN = 60.0


def _mins(r: random.Random, lo: float, hi: float) -> float:
    return r.uniform(lo, hi) * MIN


def _menu(r: random.Random, lo: float = 0.5, hi: float = 3) -> Seg:
    return ("MENU", None, None, 0, _mins(r, lo, hi))


def _played(r: random.Random, state: str, server: str | None, world: str | None, total: float,
            afk_chance: float, afk_range: tuple[float, float]) -> list[Seg]:
    """Une période de jeu découpée par des pauses AFK."""
    out: list[Seg] = []
    left = total
    while left > 0:
        chunk = min(left, _mins(r, 15, 70))
        out.append((state, server, world, 0, chunk))
        left -= chunk
        if left > 0 and r.random() < afk_chance:
            afk = min(left, _mins(r, *afk_range))
            out.append((state, server, world, 1, afk))
            left -= afk
    return out


def _session_2b2t(r: random.Random, weekend: bool) -> list[Seg]:
    segs = [_menu(r)]
    for _ in range(1 + (r.random() < 0.25)):   # parfois kické, puis on refait la file
        queue = _mins(r, 25, 75) if weekend else _mins(r, 8, 35)
        segs.append(("QUEUE", "2b2t.org", None, 0, queue))
        # Baritone : longues phases AFK
        segs += _played(r, "MULTI", "2b2t.org", None, _mins(r, 50, 200), 0.55, (20, 90))
        segs.append(_menu(r, 0.3, 2))
    return segs


def _session_hypixel(r: random.Random) -> list[Seg]:
    segs = [_menu(r)]
    segs += _played(r, "MULTI", "mc.hypixel.net", None, _mins(r, 25, 110), 0.15, (5, 12))
    if r.random() < 0.3:
        segs.append(_menu(r))
        segs += _played(r, "MULTI", "eu.minemen.club", None, _mins(r, 15, 45), 0.05, (5, 8))
    segs.append(_menu(r, 0.2, 1))
    return segs


def _session_aternos(r: random.Random) -> list[Seg]:
    segs = [_menu(r)]
    segs += _played(r, "MULTI", "amis.aternos.me", None, _mins(r, 60, 170), 0.2, (6, 20))
    segs.append(_menu(r, 0.2, 1))
    return segs


def _session_solo(r: random.Random, worlds: list[str]) -> list[Seg]:
    segs = [_menu(r)]
    world = r.choice(worlds)
    segs += _played(r, "SOLO", None, world, _mins(r, 30, 140), 0.25, (6, 25))
    if r.random() < 0.2:
        segs.append(_menu(r, 0.5, 2))
        other = r.choice([w for w in worlds if w != world] or worlds)
        segs += _played(r, "SOLO", None, other, _mins(r, 15, 50), 0.1, (6, 10))
    segs.append(_menu(r, 0.2, 1))
    return segs


def _pick(r: random.Random, weekend: bool) -> tuple[str, list[Seg]]:
    x = r.random()
    if x < 0.30:
        return "2b2t", _session_2b2t(r, weekend)
    if x < 0.50:
        return "Vanilla Plus", _session_solo(r, ["Life Word", "Base créative"])
    if x < 0.65:
        return "fabric-loader-1.21.10", _session_solo(r, ["Survie hardcore", "Monde de test"])
    if x < 0.85:
        return r.choice(["Vanilla Plus", "Fabulously Optimized"]), _session_hypixel(r)
    return "Survie", _session_aternos(r)


def _add(store: Store, instance: str, start: float, segs: list[Seg], pid: int,
         source: str = "live") -> float:
    launcher, mc, loader, loader_v, game_dir = INSTANCES[instance]
    state, server, world, afk, _ = segs[0]
    sid = store.open_session(pid=pid, proc_ctime=start, start=start, instance=instance,
                             game_dir=game_dir, launcher=launcher, mc_version=mc, loader=loader,
                             loader_version=loader_v, state=state, afk=afk)
    store.update_open_segment(sid, state, server, world, afk)
    t = start + segs[0][4]
    for state, server, world, afk, dur in segs[1:]:
        store.new_segment(sid, t, state=state, server=server, world=world, afk=afk)
        t += dur
    store.close_session(sid, t)
    if source == "import":
        store.db.execute("UPDATE sessions SET source = 'import', pid = NULL, proc_ctime = NULL, "
                         "import_key = ? WHERE id = ?", (f"demo/{sid}.log.gz", sid))
        store.db.execute("UPDATE segments SET afk = NULL WHERE session_id = ?", (sid,))
    return t


def generate(store: Store, now: float | None = None, *, weeks: int = DEMO_WEEKS,
             seed: int = SEED) -> int:
    """Remplit `store` (base en mémoire, vide) ; renvoie le nombre de sessions créées."""
    if str(store.path) != ":memory:":
        raise ValueError("la démo ne s'écrit que dans une base en mémoire (jamais sur disque)")
    if store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]:
        raise ValueError("la base de démo doit être vide")
    now = time.time() if now is None else now
    r = random.Random(seed)
    today = dt.datetime.fromtimestamp(now).date()
    first = today - dt.timedelta(days=weeks * 7 - 1)
    off_days = {today - dt.timedelta(days=d) for d in (8, 9, 17, 25)}   # séries interrompues
    n = 0
    with store.tx():
        day = first
        while day <= today:
            age = (today - day).days
            weekend = day.weekday() >= 5
            played = day not in off_days and (age <= 6 or r.random() < (0.9 if weekend else 0.7))
            if played:
                hour = r.uniform(13, 16) if weekend else r.uniform(17.5, 20)
                t = dt.datetime.combine(day, dt.time()).timestamp() + hour * 3600
                for _ in range(r.choice((1, 2, 2, 3) if weekend else (1, 1, 2))):
                    instance, segs = _pick(r, weekend)
                    end = t + sum(s[4] for s in segs)
                    if end > now - 5 * MIN:
                        break
                    imported = age >= weeks * 7 - 10   # le début de l'historique vient de l'import
                    t = _add(store, instance, t, segs, pid=r.randint(1000, 60000),
                             source="import" if imported else "live")
                    n += 1
                    t += _mins(r, 20, 120)
            day += dt.timedelta(days=1)
        _reconstituted(store, random.Random(seed + 1))
    return n


def _reconstituted(store: Store, r: random.Random) -> None:
    """Quelques sessions live « reconstituées depuis le log » (jeu lancé avant le tracker,
    ou tracker relancé) : AFK inconnu (NULL) sur le début de la session."""
    sids = [row[0] for row in store.db.execute(
        "SELECT id FROM sessions WHERE source = 'live' ORDER BY start")]
    for sid in sids:
        if r.random() >= 0.15:
            continue
        segs = store.db.execute("SELECT id FROM segments WHERE session_id = ? ORDER BY start",
                                (sid,)).fetchall()
        cut = max(1, len(segs) // 2)
        store.db.executemany("UPDATE segments SET afk = NULL WHERE id = ?", segs[:cut])


def demo_store(now: float | None = None) -> Store:
    store = Store(":memory:")
    generate(store, now)
    return store

"""Identité d'un processus : client Minecraft ou non, instance, launcher, version, loader."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..discovery import InstanceResolver, norm
from .facts import GLFW_CLASS, ProcFacts, launcher_from_exe, mc_from_title
from .logmatch import Candidate

@dataclass(frozen=True)
class Identity:
    is_client: bool
    evidence: tuple[str, ...]
    instance: str | None
    launcher: str | None
    game_dir: str | None
    mc_version: str | None
    loader: str | None
    loader_version: str | None
    ambiguous: bool = False


def identify(proc: ProcFacts, cands: Sequence[Candidate], resolver: InstanceResolver) -> Identity:
    evidence = []
    win = proc.game_window
    if win:
        evidence.append(f"fenêtre {GLFW_CLASS}")
    exe_launcher = launcher_from_exe(proc.exe)
    if exe_launcher:
        evidence.append(f"runtime {exe_launcher}")
    best = cands[0] if cands else None
    if best:
        evidence.append(f"log {best.delta:+.0f} s")
    is_client = bool(win or best)
    mc = (best.head.launch.get("mc") if best else None) or mc_from_title(win.title if win else None)
    loader = loader_version = None
    if best and best.head.launch.get("loader"):
        loader = best.head.launch["loader"].lower()
        loader_version = best.head.launch.get("loader_version")
    elif best:
        loader = "vanilla"
    instance = launcher = game_dir = None
    if best:
        inst = best.head.instance
        if norm(inst.game_dir) == norm(resolver.official_dir):
            inst = resolver.identify_logged(inst.game_dir, mc, loader, loader_version)
        else:
            inst = resolver.identify(inst.game_dir, None, proc.parent)
        instance, launcher, game_dir = inst.name, inst.launcher, inst.game_dir
    elif is_client:
        instance, launcher = "Instance inconnue", exe_launcher or "unknown"
    # deux logs à moins de 30 s d'écart : on le signale (le choix peut être faux)
    ambiguous = len(cands) > 1 and abs(cands[1].delta) - abs(cands[0].delta) < 30
    return Identity(is_client, tuple(evidence), instance, launcher, game_dir, mc, loader,
                    loader_version, ambiguous)

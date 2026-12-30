"""Confirmation du multi par le réseau : la connexion TCP du processus vers LE serveur.

Après `Connecting to <host>, <port>`, on cherche une connexion ESTABLISHED du processus dont
l'IP distante est une IP de `host` ou de la cible SRV `_minecraft._tcp.<host>`, et dont le port
distant est le port logué ou celui du SRV. On loggue la variante qui correspond (pour trancher
la question « port logué avant ou après le SRV »). Les ports 80/443 (auth, skins, mises à jour
de mods…) sont toujours ignorés. MULTI se termine quand CETTE connexion disparaît.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import time
from dataclasses import dataclass
from typing import Callable, Iterable, NamedTuple

log = logging.getLogger("mctracker.net")


class Conn(NamedTuple):
    lip: str
    lport: int
    rip: str
    rport: int


def norm_ip(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    return str(addr)


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class Target:
    host: str
    port: int
    host_ips: frozenset[str]
    srv: tuple[str, int] | None = None
    srv_ips: frozenset[str] = frozenset()

    @property
    def resolved(self) -> bool:
        return bool(self.host_ips or self.srv_ips)

    def variants(self) -> list[tuple[str, frozenset[str], int]]:
        out = [(f"IP de {self.host}, port logué", self.host_ips, self.port)]
        if self.srv:
            name, sport = self.srv
            out += [
                (f"IP de {self.host}, port SRV", self.host_ips, sport),
                (f"IP de la cible SRV {name}, port logué", self.srv_ips, self.port),
                (f"IP de la cible SRV {name}, port SRV", self.srv_ips, sport),
            ]
        return out

    def describe(self) -> str:
        srv = f", SRV -> {self.srv[0]}:{self.srv[1]} {sorted(self.srv_ips)}" if self.srv else ""
        return f"{self.host}:{self.port} {sorted(self.host_ips)}{srv}"


def match(target: Target, conns: Iterable[Conn], ignored_ports: Iterable[int] = (80, 443)
          ) -> tuple[Conn, str] | None:
    ignored = set(ignored_ports)
    conns = [c for c in conns if c.rport not in ignored]
    for name, ips, port in target.variants():
        for c in conns:
            if c.rport == port and norm_ip(c.rip) in ips:
                return c, name
    return None


# --- résolution ---------------------------------------------------------------------

def lookup_ips(host: str) -> frozenset[str]:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return frozenset()
    return frozenset(norm_ip(str(i[4][0])) for i in infos)


def lookup_srv(host: str) -> tuple[str, int] | None:
    """Enregistrement `_minecraft._tcp.<host>` (dnspython), None si absent ou indisponible."""
    try:
        import dns.resolver  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        answers = dns.resolver.resolve(f"_minecraft._tcp.{host}", "SRV", lifetime=3.0)
    except Exception:
        return None
    best = min(answers, key=lambda r: (r.priority, -r.weight), default=None)
    if best is None:
        return None
    return str(best.target).rstrip("."), int(best.port)


class Resolver:
    """Résolution host -> Target, avec cache (TTL) pour les rafales de reconnexion."""

    def __init__(self, *, ips: Callable[[str], frozenset[str]] = lookup_ips,
                 srv: Callable[[str], tuple[str, int] | None] = lookup_srv,
                 ttl: float = 300.0, clock: Callable[[], float] = time.monotonic):
        self._ips, self._srv, self.ttl, self.clock = ips, srv, ttl, clock
        self._cache: dict[tuple[str, int], tuple[float, Target]] = {}

    def resolve(self, host: str, port: int) -> Target:
        key = (host.lower(), port)
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < self.ttl and hit[1].resolved:
            return hit[1]
        h = host.strip("[]")
        if is_ip(h):
            target = Target(host, port, frozenset({norm_ip(h)}))
        else:
            srv = self._srv(h)
            srv_ips = self._ips(srv[0]) if srv else frozenset()
            target = Target(host, port, self._ips(h), srv, srv_ips)
        log.info("Résolution %s", target.describe())
        self._cache[key] = (self.clock(), target)
        return target


# --- connexions du processus ----------------------------------------------------------

class NetProbe:
    """Connexions TCP ESTABLISHED d'un processus (psutil, sans droits admin)."""

    def connections(self, pid: int) -> list[Conn] | None:
        import psutil
        try:
            proc = psutil.Process(pid)
            raw = proc.net_connections(kind="tcp")
        except (psutil.Error, OSError) as exc:
            log.debug("Connexions du pid %s illisibles : %s", pid, exc)
            return None
        return [Conn(c.laddr.ip, c.laddr.port, c.raddr.ip, c.raddr.port)
                for c in raw if c.status == psutil.CONN_ESTABLISHED and c.raddr]

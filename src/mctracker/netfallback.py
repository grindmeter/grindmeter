"""Multi sans trace dans le log (Lunar 1.20 n'écrit pas « Connecting to ») : repli par le réseau.

Ce module est pur (sauf lecture de fichiers) :
- `candidates` : parmi les connexions TCP établies du jeu, celles qui peuvent être un serveur de
  jeu. Exclusion **par principe** (pas de liste de services) : ports ignorés (80/443), boucle
  locale (lien avec le launcher), IPv6 Cloudflare. Un serveur sur le port 443 est donc manqué.
- `ServerBook` : noms de serveurs connus (servers.dat de l'instance et de .minecraft, liste
  épinglée de Lunar). **Rien n'est lu ni résolu tant qu'aucune connexion de jeu sans trace dans le
  log n'a été détectée** (`InstanceWatch._probe_network`, connexion vue 2 cycles de suite). Alors
  seulement, les adresses de la liste sont résolues (tous les A/AAAA + cible SRV, voir
  `net.Resolver` ; IP écrites telles quelles d'abord, sans DNS) jusqu'à trouver celle qui
  correspond à l'IP:port de la connexion. Sans correspondance : l'IP. Le résultat (trouvé ou
  non) est gardé 1 h par IP:port et liste de serveurs (`NameCache`) : une reconnexion au même
  serveur ne refait aucune requête DNS.

On lit la table TCP (psutil, comme netstat) : jamais d'inspection du processus du jeu.
Le cache DNS de Windows n'est PAS utilisé : son API (`DnsGetCacheDataTable`) échoue sans droits
administrateur sur cette machine, comme `ipconfig /displaydns`.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import struct
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from .net import Conn, Resolver, is_ip, match, norm_ip

log = logging.getLogger("mctracker.netfallback")

CLOUDFLARE_V6 = ipaddress.ip_network("2606:4700::/32")
DEFAULT_PORT = 25565


def candidates(conns: Iterable[Conn], ignored_ports: Iterable[int] = (80, 443)) -> list[Conn]:
    ignored = set(ignored_ports)
    out = []
    for c in conns:
        if c.rport in ignored:
            continue
        try:
            ip = ipaddress.ip_address(norm_ip(c.rip))
        except ValueError:
            continue
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
            continue
        if ip.version == 6 and ip in CLOUDFLARE_V6:
            continue
        out.append(c)
    return sorted(out, key=lambda c: (c.rport != DEFAULT_PORT, c.rip, c.rport))


def display(conn: Conn) -> str:
    ip = norm_ip(conn.rip)
    return ip if conn.rport == DEFAULT_PORT else f"{ip}:{conn.rport}"


# --- listes de serveurs --------------------------------------------------------------------

def _nbt_skip(data: bytes, pos: int, tag: int) -> int:
    fixed = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}
    if tag in fixed:
        return pos + fixed[tag]
    if tag == 7:
        return pos + 4 + struct.unpack_from(">i", data, pos)[0]
    if tag == 8:
        return pos + 2 + struct.unpack_from(">H", data, pos)[0]
    if tag == 9:
        sub, n = data[pos], struct.unpack_from(">i", data, pos + 1)[0]
        pos += 5
        for _ in range(n):
            pos = _nbt_skip(data, pos, sub)
        return pos
    if tag == 10:
        while data[pos] != 0:
            t = data[pos]
            pos += 3 + struct.unpack_from(">H", data, pos + 1)[0]
            pos = _nbt_skip(data, pos, t)
        return pos + 1
    if tag == 11:
        return pos + 4 + 4 * struct.unpack_from(">i", data, pos)[0]
    if tag == 12:
        return pos + 4 + 8 * struct.unpack_from(">i", data, pos)[0]
    raise ValueError(f"tag NBT inconnu {tag}")


def read_servers_dat(path: Path) -> list[str]:
    """Adresses (champ `ip`) de `servers.dat` (NBT non compressé). Les noms d'affichage et le
    reste (icônes…) sont ignorés."""
    try:
        data = path.read_bytes()
        if data[:1] != b"\x0a":
            return []
        pos = 3 + struct.unpack_from(">H", data, 1)[0]          # compound racine + son nom
        out: list[str] = []
        while data[pos] != 0:
            tag = data[pos]
            name = data[pos + 3:pos + 3 + struct.unpack_from(">H", data, pos + 1)[0]]
            pos += 3 + len(name)
            if tag == 9 and name == b"servers":
                sub, n = data[pos], struct.unpack_from(">i", data, pos + 1)[0]
                pos += 5
                for _ in range(n):
                    if sub != 10:
                        pos = _nbt_skip(data, pos, sub)
                        continue
                    while data[pos] != 0:                       # un serveur = un compound
                        t = data[pos]
                        nlen = struct.unpack_from(">H", data, pos + 1)[0]
                        key = data[pos + 3:pos + 3 + nlen]
                        pos += 3 + nlen
                        if t == 8 and key == b"ip":
                            slen = struct.unpack_from(">H", data, pos)[0]
                            out.append(data[pos + 2:pos + 2 + slen].decode("utf-8", "replace"))
                        pos = _nbt_skip(data, pos, t)
                    pos += 1
            else:
                pos = _nbt_skip(data, pos, tag)
        return out
    except (OSError, ValueError, struct.error, IndexError):
        return []


def read_lunar_pinned(path: Path) -> list[str]:
    """Serveurs épinglés de Lunar (`settings/game/metadata_fallback.json` : metaData.pinnedServers)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [s["ip"] for s in data["metaData"]["pinnedServers"] if isinstance(s.get("ip"), str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def split_address(addr: str) -> tuple[str, int]:
    host, sep, port = addr.strip().rpartition(":")
    if sep and port.isdigit() and not host.endswith(":"):
        return host.strip("[]"), int(port)
    return addr.strip().strip("[]"), DEFAULT_PORT


class NameCache:
    """Résultat de `ServerBook.name_for` par (IP, port) de connexion, y compris « pas trouvé ».
    Valable `ttl` secondes et tant que la liste de serveurs n'a pas changé."""

    def __init__(self, ttl: float = 3600.0, clock: Callable[[], float] = time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._data: dict[tuple[str, int], tuple[float, tuple, Any]] = {}

    MISS = object()

    def get(self, key: tuple[str, int], addresses: tuple) -> Any:
        hit = self._data.get(key)
        if hit and hit[1] == addresses and self.clock() - hit[0] < self.ttl:
            return hit[2]
        return self.MISS

    def put(self, key: tuple[str, int], addresses: tuple, value: Any) -> None:
        if len(self._data) > 256:                       # borne : jamais plus que quelques serveurs
            self._data.clear()
        self._data[key] = (self.clock(), addresses, value)


class ServerBook:
    """Adresses de serveurs connues (listes du jeu) -> nom, par comparaison avec l'IP:port."""

    def __init__(self, resolver: Resolver, servers_dats: Iterable[Path] = (),
                 lunar_files: Iterable[Path] = (), cache: NameCache | None = None):
        self.resolver = resolver
        self.servers_dats = list(servers_dats)
        self.lunar_files = list(lunar_files)
        self.cache = cache if cache is not None else NameCache()

    def addresses(self) -> list[tuple[str, int]]:
        seen: dict[str, tuple[str, int]] = {}
        raw = [a for p in self.servers_dats for a in read_servers_dat(p)]
        raw += [a for p in self.lunar_files for a in read_lunar_pinned(p)]
        for a in raw:
            host, port = split_address(a)
            seen.setdefault(f"{host.lower()}:{port}", (host, port))
        return list(seen.values())

    def name_for(self, conn: Conn, ignored_ports: Iterable[int] = (80, 443)) -> tuple[str, str] | None:
        """(adresse telle qu'écrite dans la liste, variante qui correspond), ou None.
        À n'appeler qu'une fois une connexion de jeu détectée (voir l'en-tête du module)."""
        addrs = self.addresses()
        key, frozen = (norm_ip(conn.rip), conn.rport), tuple(addrs)
        hit = self.cache.get(key, frozen)
        if hit is not NameCache.MISS:
            return hit
        result = None
        for host, port in sorted(addrs, key=lambda a: not is_ip(a[0])):   # IP écrites : sans DNS
            try:
                target = self.resolver.resolve(host, port)
            except Exception:
                log.exception("Résolution de %s:%s impossible", host, port)
                continue
            found = match(target, [conn], ignored_ports)
            if found:
                result = (host, found[1])
                break
        self.cache.put(key, frozen, result)
        return result

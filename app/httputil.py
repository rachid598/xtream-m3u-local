"""Outils HTTP communs aux ports 7777 et 7778 : compression gzip et validation par ETag.

- gzip uniquement si le client l'annonce (``Accept-Encoding: gzip``) et pour les contenus texte
  (M3U, XML, JSON, CSS/JS) d'au moins 1 Kio : une grosse playlist VOD est divisée par 5 à 10.
- ETag + ``If-None-Match`` → ``304 Not Modified`` : un lecteur qui recharge une playlist
  inchangée ne retélécharge rien.
"""
from __future__ import annotations

import gc
import gzip
import hashlib
import http.client
import json
import os
import re
import socket
import threading
import time
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import Callable
from urllib.request import HTTPHandler, HTTPSHandler, build_opener

COMPRESSIBLE = ("text/", "audio/x-mpegurl", "application/json", "application/xml",
                "application/vnd.apple.mpegurl", "image/svg+xml", "application/javascript")
MIN_GZIP_SIZE = 1024
PROCESS_STARTED_AT = time.time()


def tune_stream_socket(sock, *, keepalive: bool = True) -> None:
    """Optimise une socket vidéo (TCP_NODELAY et TCP Keepalive). Tolère tout échec OS.

    Les tampons sont laissés au système : fixer ``SO_RCVBUF``/``SO_SNDBUF`` désactive leur réglage automatique et
    les plafonnait à environ 200 Kio, trop peu pour remplir vite une TV depuis un fournisseur éloigné.
    """
    if sock is None:
        return
    opts: list[tuple[int, int, int]] = [
        (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
    ]
    if keepalive:
        opts.append((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1))
        for name, val in (("TCP_KEEPIDLE", 20), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
            opt = getattr(socket, name, None)
            if opt is not None:
                opts.append((socket.IPPROTO_TCP, opt, val))
    for level, opt, val in opts:
        try:
            sock.setsockopt(level, opt, val)
        except OSError:
            pass


def loads_gently(raw: bytes) -> object:
    """``json.loads`` sans bloquer les autres threads : une grande liste est lue élément par élément.

    ``json.loads`` garde le verrou de Python jusqu'au bout : un catalogue de 60 Mo figeait la vidéo de toutes les TV
    et retardait le zapping d'une demi-seconde à plusieurs secondes selon la machine.
    """
    if len(raw) < 1024 * 1024 or raw[:64].lstrip()[:1] != b"[":
        return json.loads(raw)
    text = raw.decode("utf-8")
    decode, items = json.JSONDecoder().raw_decode, []
    pos = _JSON_GAP.match(text, text.index("[") + 1).end()
    if text[pos:pos + 1] == "]":
        return items
    while True:
        item, pos = decode(text, pos)
        items.append(item)
        pos = _JSON_GAP.match(text, pos).end()
        mark = text[pos:pos + 1]
        pos = _JSON_GAP.match(text, pos + 1).end()
        if mark == "]" and pos == len(text):
            return items
        if mark != ",":
            raise ValueError("JSON invalide")


_JSON_GAP = re.compile(r"[ \t\r\n]*")


def settle_memory() -> None:
    """Sort les gros catalogues du ramasse-miettes : son passage complet arrêtait tout le programme à chaque fois."""
    gc.collect(0)
    gc.freeze()


class CancellableOpen:
    """Ouverture HTTP annulable depuis un autre thread (zapping pendant qu'une chaîne lente répond).

    ``urlopen`` ne donne pas accès à sa socket avant d'avoir reçu les en-têtes : sans cela, une ouverture
    abandonnée garde la place chez le fournisseur jusqu'à sa réponse.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._socks: list = []
        self._cancelled = False

    @staticmethod
    def _shutdown(sock) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, ValueError):
            pass

    def _track(self, sock) -> None:
        with self._lock:
            if not self._cancelled:
                self._socks.append(sock)
                return
        self._shutdown(sock)
        raise ConnectionAbortedError("ouverture annulée")

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            socks, self._socks = self._socks, []
        for sock in socks:
            self._shutdown(sock)

    def open(self, request, *, timeout: float):
        """Équivalent de ``urlopen`` (redirections et proxys compris)."""
        scope = self

        class Plain(http.client.HTTPConnection):
            def connect(self):
                super().connect()
                scope._track(self.sock)

        class Secure(http.client.HTTPSConnection):
            def connect(self):
                super().connect()
                scope._track(self.sock)

        class PlainHandler(HTTPHandler):
            def http_open(self, req):
                return self.do_open(Plain, req)

        class SecureHandler(HTTPSHandler):
            def https_open(self, req):
                return self.do_open(Secure, req)

        try:
            return build_opener(PlainHandler, SecureHandler).open(request, timeout=timeout)
        finally:
            with self._lock:
                self._socks = []


def runtime_metrics(data_dir: str | None = None) -> dict:
    """Métriques légères du conteneur (RAM RSS, uptime, threads, descripteurs, taille du cache disque)."""
    ram_mb = 0.0
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    ram_mb = round(int(parts[1]) / 1024.0, 1)
                break
    except OSError:
        pass
    if ram_mb <= 0:
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # Sur Linux ru_maxrss est en Kio (sur macOS en octets)
            ram_mb = round(rss / (1024.0 * 1024.0 if os.uname().sysname == "Darwin" else 1024.0), 1)
        except Exception:
            ram_mb = 0.0
    fds = 0
    try:
        fds = len(os.listdir("/proc/self/fd"))
    except OSError:
        fds = 0
    cache_mb = 0.0
    if data_dir:
        total = 0
        seen = 0
        for sub in ("cache", "epg"):
            root = Path(data_dir) / sub
            if not root.is_dir():
                continue
            try:
                for dirpath, _, filenames in os.walk(root):
                    for fn in filenames:
                        seen += 1
                        if seen > 10_000:
                            break
                        try:
                            total += os.path.getsize(os.path.join(dirpath, fn))
                        except OSError:
                            pass
                    if seen > 10_000:
                        break
            except OSError:
                pass
        cache_mb = round(total / (1024.0 * 1024.0), 1)
    return {
        "uptime_seconds": max(0, int(time.time() - PROCESS_STARTED_AT)),
        "ram_mb": ram_mb,
        "threads": threading.active_count(),
        "fds": fds,
        "cache_mb": cache_mb,
    }


def accepts_gzip(headers) -> bool:
    raw = (headers.get("Accept-Encoding") or "").lower()
    for part in raw.split(","):
        token, _, params = part.strip().partition(";")
        if token.strip() in ("gzip", "*"):
            q = params.strip()
            if q.startswith("q="):
                try:
                    return float(q[2:]) > 0
                except ValueError:
                    return False
            return True
    return False


def compressible(content_type: str) -> bool:
    return content_type.lower().startswith(COMPRESSIBLE)


def etag_of(content: bytes) -> str:
    return '"' + hashlib.sha1(content).hexdigest()[:20] + '"'


def etag_matches(headers, etag: str) -> bool:
    raw = headers.get("If-None-Match")
    if not raw:
        return False
    candidates = [c.strip().removeprefix("W/") for c in raw.split(",")]
    return "*" in candidates or etag in candidates


def encode_body(headers, content: bytes, content_type: str) -> tuple[bytes, dict[str, str]]:
    """Retourne ``(corps, en-têtes supplémentaires)`` en compressant si pertinent."""
    if len(content) >= MIN_GZIP_SIZE and compressible(content_type) and accepts_gzip(headers):
        return gzip.compress(content, compresslevel=6), {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
    if compressible(content_type):
        return content, {"Vary": "Accept-Encoding"}
    return content, {}


def gzip_stream(src, write, chunk: int = 256 * 1024) -> None:
    """Compresse un fichier en flux (gros guides XMLTV) sans le charger en mémoire."""
    compressor = zlib.compressobj(6, zlib.DEFLATED, 31)
    while True:
        data = src.read(chunk)
        if not data:
            break
        out = compressor.compress(data)
        if out:
            write(out)
    write(compressor.flush())


class ResponseCache:
    """Cache RAM LRU pré-compressé (brut + gzip + ETag) pour les grosses réponses TV (M3U, player_api.php).

    Borné en nombre d'entrées et en mémoire totale : évite de resérialiser et re-compresser 50 000+
    entrées à chaque ouverture de TiviMate / Smarters / UHF.
    """

    def __init__(self, *, max_entries: int = 32, max_bytes: int = 48 * 1024 * 1024):
        self.max_entries = max(1, int(max_entries))
        self.max_bytes = max(1024 * 1024, int(max_bytes))
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple, tuple[tuple, bytes, bytes | None, str, int]] = OrderedDict()
        self._bytes = 0

    def get_or_build(self, key: tuple, signature: tuple, build: Callable[[], bytes],
                     *, compress: bool = True) -> tuple[bytes, bytes | None, str]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] == signature:
                self._entries.move_to_end(key)
                return entry[1], entry[2], entry[3]
        raw = build()
        packed = gzip.compress(raw, compresslevel=6) if (compress and len(raw) >= MIN_GZIP_SIZE) else None
        etag = etag_of(raw)
        size = len(raw) + (len(packed) if packed else 0)
        if size <= self.max_bytes:
            with self._lock:
                prev = self._entries.pop(key, None)
                if prev is not None:
                    self._bytes -= prev[4]
                self._entries[key] = (signature, raw, packed, etag, size)
                self._bytes += size
                while len(self._entries) > self.max_entries or self._bytes > self.max_bytes:
                    _, evicted = self._entries.popitem(last=False)
                    self._bytes -= evicted[4]
        return raw, packed, etag

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0


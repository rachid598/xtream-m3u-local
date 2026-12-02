"""Outils HTTP communs aux ports 7777 et 7778 : compression gzip et validation par ETag.

- gzip uniquement si le client l'annonce (``Accept-Encoding: gzip``) et pour les contenus texte
  (M3U, XML, JSON, CSS/JS) d'au moins 1 Kio : une grosse playlist VOD est divisée par 5 à 10.
- ETag + ``If-None-Match`` → ``304 Not Modified`` : un lecteur qui recharge une playlist
  inchangée ne retélécharge rien.
"""
from __future__ import annotations

import gzip
import hashlib
import socket
import threading
import zlib
from collections import OrderedDict
from typing import Callable

COMPRESSIBLE = ("text/", "audio/x-mpegurl", "application/json", "application/xml",
                "application/vnd.apple.mpegurl", "image/svg+xml", "application/javascript")
MIN_GZIP_SIZE = 1024


def tune_stream_socket(sock, *, buf_bytes: int = 256 * 1024) -> None:
    """Optimise une socket vidéo (TCP_NODELAY + buffers élargis pour 4K/HEVC). Tolère tout échec OS."""
    if sock is None:
        return
    for level, opt, val in (
        (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
        (socket.SOL_SOCKET, socket.SO_SNDBUF, buf_bytes),
        (socket.SOL_SOCKET, socket.SO_RCVBUF, buf_bytes),
    ):
        try:
            sock.setsockopt(level, opt, val)
        except OSError:
            pass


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


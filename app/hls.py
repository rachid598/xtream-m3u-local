"""Relais HLS : manifestes ``.m3u8`` réécrits et segments relayés par le serveur local.

Le fournisseur sert ``/live/USER/PASS/<id>.m3u8`` (souvent après redirection vers un serveur
de diffusion avec jeton). Le relais :

1. télécharge le manifeste et le **réécrit** : chaque URI (segments, variantes de qualité,
   pistes audio/sous-titres, clés ``EXT-X-KEY``, ``EXT-X-MAP``…) devient une adresse locale
   opaque ``/hls/v/<code>.m3u8`` (manifeste) ou ``/hls/s/<code>.<ext>`` (segment) ;
2. relaie ensuite chaque requête vers l'URL d'origine, connue uniquement du serveur.

Aucune URL du fournisseur (ni identifiant, ni jeton) n'est transmise au lecteur.
"""
from __future__ import annotations

import hashlib
import http.client
import re
import secrets
import socket
import ssl
import threading
import time
from collections import OrderedDict
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from .httputil import tune_stream_socket

MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_CACHED_SEGMENT_BYTES = 8 * 1024 * 1024
HANDLE_RE = re.compile(r"^[A-Za-z0-9_-]{16,32}$")
URI_ATTR_RE = re.compile(r'URI="([^"]*)"')
# Balises dont l'attribut URI désigne un autre manifeste (sinon : segment / clé / init).
PLAYLIST_TAGS = ("#EXT-X-MEDIA", "#EXT-X-I-FRAME-STREAM-INF", "#EXT-X-RENDITION-REPORT", "#EXT-X-IMAGE-STREAM-INF")
EXT_RE = re.compile(r"\.([A-Za-z0-9]{1,5})$")
SEGMENT_MIME = {
    "ts": "video/mp2t", "aac": "audio/aac", "mp4": "video/mp4", "m4s": "video/iso.segment",
    "m4a": "audio/mp4", "mp3": "audio/mpeg", "vtt": "text/vtt", "webvtt": "text/vtt", "key": "application/octet-stream",
}
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class LargeSegment:
    """Transfert de propriété de la réponse HTTP en cours, sans seconde requête."""

    def __init__(self, conn, response, prefix, length):
        self.conn, self.response = conn, response
        self.prefix, self.length = prefix, length

    def chunks(self):
        total = 0
        for i in range(0, len(self.prefix), 65536):
            part = self.prefix[i:i + 65536]
            total += len(part)
            yield part
        self.prefix = b""
        while chunk := self.response.read(65536):
            total += len(chunk)
            yield chunk
        if self.length is not None and total != self.length:
            raise http.client.IncompleteRead(b"", self.length - total)

    def close(self):
        try:
            self.response.close()
        finally:
            self.conn.close()


class UpstreamPool:
    """Pool HTTP/1.1 Keep-Alive léger (stdlib) pour les manifestes et segments HLS.

    Évite de recréer une connexion TCP + négociation TLS pour chaque segment de 4–6 s.
    """

    def __init__(self, *, max_per_host: int = 4, idle_ttl: float = 45.0):
        self.max_per_host = max(1, int(max_per_host))
        self.idle_ttl = max(5.0, float(idle_ttl))
        self._lock = threading.Lock()
        self._pools: dict[tuple[str, str, int], list[tuple[http.client.HTTPConnection, float]]] = {}
        self._ssl_ctx = ssl.create_default_context()

    def _borrow(self, scheme: str, host: str, port: int, timeout: float) -> tuple[http.client.HTTPConnection, bool]:
        key = (scheme, host, port)
        now = time.monotonic()
        with self._lock:
            bucket = self._pools.get(key)
            while bucket:
                conn, used = bucket.pop()
                if now - used <= self.idle_ttl and conn.sock is not None:
                    conn.timeout = timeout
                    try:
                        conn.sock.settimeout(timeout)
                    except OSError:
                        self._close_quiet(conn)
                        continue
                    return conn, True
                self._close_quiet(conn)
        if scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl_ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        return conn, False

    def _release(self, scheme: str, host: str, port: int, conn: http.client.HTTPConnection) -> None:
        if conn.sock is None:
            self._close_quiet(conn)
            return
        key = (scheme, host, port)
        now = time.monotonic()
        with self._lock:
            bucket = self._pools.setdefault(key, [])
            if len(bucket) < self.max_per_host:
                bucket.append((conn, now))
                return
        self._close_quiet(conn)

    @staticmethod
    def _close_quiet(conn: http.client.HTTPConnection) -> None:
        try:
            conn.close()
        except Exception:
            pass

    def close_all(self) -> None:
        with self._lock:
            all_conns = [c for bucket in self._pools.values() for c, _ in bucket]
            self._pools.clear()
        for conn in all_conns:
            self._close_quiet(conn)

    TRANSIENT_HTTP = (502, 503, 504)

    def fetch(self, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0,
              max_bytes: int = MAX_CACHED_SEGMENT_BYTES, max_redirects: int = 5,
              retries: int = 1, retry_delay: float = 0.35, stream_large: bool = False
              ) -> tuple[int, str, dict[str, str], bytes | LargeSegment]:
        """GET HTTP/1.1 avec réutilisation Keep-Alive, suivi de redirections et 1 mini-retry transitoire.

        Ne retente JAMAIS sur 429/458/509/401/403/404 : uniquement sur 502/503/504 ou coupure TCP.
        Lève :class:`urllib.error.HTTPError` pour les statuts >= 400 (compatible avec ``urlopen``).
        """
        current_url = url
        req_headers = {"Connection": "keep-alive", **(headers or {})}
        transient_left = max(0, int(retries))
        for _ in range(max_redirects + 1):
            parts = urlsplit(current_url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("URL HLS invalide")
            host = parts.hostname
            port = parts.port or (443 if parts.scheme == "https" else 80)
            target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            attempt = 0
            while True:
                attempt += 1
                conn, reused = self._borrow(parts.scheme, host, port, timeout)
                try:
                    conn.request("GET", target, headers=req_headers)
                    if conn.sock is not None:
                        tune_stream_socket(conn.sock)
                    resp = conn.getresponse()
                    status = resp.status
                    resp_headers = {k: v for k, v in resp.getheaders()}
                    if status in _REDIRECT_CODES and resp.getheader("Location"):
                        resp.read(4096)
                        if resp.will_close:
                            self._close_quiet(conn)
                        else:
                            self._release(parts.scheme, host, port, conn)
                        current_url = urljoin(current_url, resp.getheader("Location"))
                        break
                    length = getattr(resp, "length", None)
                    streaming = stream_large and status == 200
                    if streaming and length is not None and length > max_bytes:
                        return status, current_url, resp_headers, LargeSegment(conn, resp, b"", length)
                    data = resp.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        if streaming:
                            return status, current_url, resp_headers, LargeSegment(conn, resp, data, length)
                        self._close_quiet(conn)
                        raise ValueError("Réponse HLS trop volumineuse")
                    if streaming and length is not None and len(data) < length:
                        raise http.client.IncompleteRead(b"", length - len(data))
                    if resp.will_close:
                        self._close_quiet(conn)
                    else:
                        self._release(parts.scheme, host, port, conn)
                    if status in self.TRANSIENT_HTTP and transient_left > 0:
                        transient_left -= 1
                        if retry_delay > 0:
                            time.sleep(retry_delay)
                        continue
                    if status >= 400:
                        raise HTTPError(current_url, status, resp.reason, resp.headers, None)
                    return status, current_url, resp_headers, data
                except http.client.IncompleteRead:
                    self._close_quiet(conn)
                    raise
                except HTTPError:
                    raise
                except (http.client.RemoteDisconnected, http.client.BadStatusLine,
                        ConnectionResetError, BrokenPipeError, OSError):
                    self._close_quiet(conn)
                    if reused and attempt == 1:
                        continue  # connexion Keep-Alive expirée côté serveur : on réessaie à neuf une fois
                    if transient_left > 0:
                        transient_left -= 1
                        if retry_delay > 0:
                            time.sleep(retry_delay)
                        continue
                    raise
        raise ValueError("Trop de redirections HLS")


class HlsSegmentCache:
    """Micro-cache RAM partagé (LRU borné) pour segments HLS et manifestes frais.

    Permet à plusieurs écrans locaux regardant la même chaîne HLS de partager une seule requête fournisseur.
    """

    def __init__(self, *, max_bytes: int = 32 * 1024 * 1024, segment_ttl: float = 25.0,
                 manifest_ttl: float = 1.5):
        self.max_bytes = max(1024 * 1024, int(max_bytes))
        self.segment_ttl = max(1.0, float(segment_ttl))
        self.manifest_ttl = max(0.0, float(manifest_ttl))
        self._lock = threading.Lock()
        self._items: OrderedDict[str, tuple[float, int, str, dict[str, str], bytes]] = OrderedDict()
        self._bytes = 0

    def get(self, key: str) -> tuple[int, str, dict[str, str], bytes] | None:
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires, status, final_url, hdrs, body = entry
            if expires <= now:
                self._items.pop(key, None)
                self._bytes -= len(body)
                return None
            self._items.move_to_end(key)
            return status, final_url, hdrs, body

    def put(self, key: str, status: int, final_url: str, hdrs: dict[str, str], body: bytes,
            *, ttl: float | None = None) -> None:
        size = len(body)
        if size <= 0 or size > MAX_CACHED_SEGMENT_BYTES or size > self.max_bytes:
            return
        expires = time.monotonic() + (self.segment_ttl if ttl is None else ttl)
        with self._lock:
            prev = self._items.pop(key, None)
            if prev is not None:
                self._bytes -= len(prev[4])
            self._items[key] = (expires, status, final_url, dict(hdrs), body)
            self._bytes += size
            while self._bytes > self.max_bytes and self._items:
                _, evicted = self._items.popitem(last=False)
                self._bytes -= len(evicted[4])

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0


def parse_hls_progress(manifest_text: str) -> tuple[str, float] | None:
    """Extrait ``(signature_progression, target_duration)`` d'un manifeste média HLS en direct.

    Retourne ``None`` pour les manifestes maîtres (``#EXT-X-STREAM-INF``) ou VOD (``#EXT-X-ENDLIST``).
    """
    if "#EXT-X-STREAM-INF" in manifest_text or "#EXT-X-ENDLIST" in manifest_text:
        return None
    seq = ""
    target = 6.0
    last_uri = ""
    for raw_line in manifest_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = line.split(":", 1)[1].strip()
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target = max(2.0, min(20.0, float(line.split(":", 1)[1].strip())))
            except ValueError:
                pass
        elif not line.startswith("#"):
            last_uri = line
    if not seq and not last_uri:
        return None
    # Un jeton de signature peut changer à chaque rechargement du même fragment.
    # Sans numéro de séquence, la requête peut être le seul identifiant utile.
    if seq.isdecimal():
        last_uri = last_uri.partition("?")[0].partition("#")[0]
    return f"{seq}|{last_uri}", target


class HlsFreezeTracker:
    """Détecte un flux HLS en direct figé :
    - manifeste bloqué 24–45 s, ou plus tôt après trois relectures sans nouveau fragment ;
    - ≥ 2 segments consécutifs en erreur ou vides ;
    - ≥ 3 URL de segments différentes renvoyant exactement le même contenu (tampon figé en boucle).
    """

    def __init__(self, *, min_freeze_seconds: float = 24.0, max_freeze_seconds: float = 45.0,
                 max_gap_seconds: float = 120.0):
        self.min_freeze_seconds = max(5.0, float(min_freeze_seconds))
        self.max_freeze_seconds = max(self.min_freeze_seconds, float(max_freeze_seconds))
        self.max_gap_seconds = max(self.max_freeze_seconds, float(max_gap_seconds))
        self._lock = threading.Lock()
        # source_sid -> (progress_token, since_mono, last_seen_mono)
        self._state: dict[str, tuple[str, float, float]] = {}
        # source_sid -> {"fails": int, "last_url": str, "last_hash": bytes, "same_count": int, "ts": float}
        self._segs: dict[str, dict] = {}

    def check(self, session, source_sid: str, manifest_text: str, *, now: float | None = None) -> bool:
        """Retourne ``True`` si le manifeste en direct n'a plus avancé au-delà du seuil de gel."""
        parsed = parse_hls_progress(manifest_text)
        if parsed is None or not source_sid:
            return False
        token, target = parsed
        if hasattr(session, "manifest_progress"):
            session.manifest_progress(source_sid, target, now=now)
        if hasattr(session, "stagnant") and session.stagnant(source_sid, token, target, now):
            return True
        threshold = min(self.max_freeze_seconds, max(self.min_freeze_seconds, target * 3.5))
        now = time.monotonic() if now is None else now
        key = str(source_sid)
        with self._lock:
            if len(self._state) > 500:
                cutoff = now - 300.0
                for old_k, entry in list(self._state.items()):
                    if entry[2] < cutoff:
                        self._state.pop(old_k, None)
            prev = self._state.get(key)
            if prev is None or prev[0] != token or (now - prev[2]) > self.max_gap_seconds:
                self._state[key] = (token, now, now)
                return False
            self._state[key] = (token, prev[1], now)
            return (now - prev[1]) >= threshold

    def record_segment(self, source_sid: str, seg_url: str, body: bytes = b"", *,
                       ok: bool = True, now: float | None = None, size: int | None = None) -> str:
        """Observe un segment HLS. Retourne ``""`` si sain ou ``"seg-fail"`` / ``"seg-loop"`` si figé."""
        if not source_sid:
            return ""
        now = time.monotonic() if now is None else now
        key = str(source_sid)
        with self._lock:
            if len(self._segs) > 500:
                cutoff = now - 300.0
                for old_k, st in list(self._segs.items()):
                    if st.get("ts", 0.0) < cutoff:
                        self._segs.pop(old_k, None)
            st = self._segs.get(key)
            if st is None or (now - st.get("ts", 0.0)) > self.max_gap_seconds:
                st = {"fails": 0, "last_url": "", "last_hash": b"", "same_count": 0, "ts": now}
                self._segs[key] = st
            st["ts"] = now
            length = len(body) if size is None else size
            if not ok or length < 188:
                st["fails"] = int(st["fails"]) + 1
                if st["fails"] >= 2:
                    return "seg-fail"
                return ""
            st["fails"] = 0
            if seg_url and seg_url != st["last_url"]:
                fp = hashlib.sha1(body[:8192]).digest() + length.to_bytes(8, "big", signed=False)
                if fp == st["last_hash"]:
                    st["same_count"] = int(st["same_count"]) + 1
                    st["last_url"] = seg_url
                    if st["same_count"] >= 2:  # 3 URLs distinctes d'affilée au contenu identique
                        return "seg-loop"
                else:
                    st["last_hash"] = fp
                    st["same_count"] = 0
                    st["last_url"] = seg_url
            return ""

    def reset(self, session=None, source_sid: str | None = None) -> None:
        with self._lock:
            if source_sid is not None:
                key = str(source_sid)
                self._state.pop(key, None)
                self._segs.pop(key, None)
            elif session is None:
                self._state.clear()
                self._segs.clear()


class HlsRegistry:
    """Codes opaques -> URL d'origine (expiration 15 min sans usage, 50 000 entrées au maximum)."""

    def __init__(self, ttl: int = 900, max_entries: int = 50_000, *,
                 pool: UpstreamPool | None = None, cache: HlsSegmentCache | None = None,
                 freeze: HlsFreezeTracker | None = None):
        self.ttl = ttl
        self.max_entries = max_entries
        self._entries: OrderedDict[str, tuple[str, str, object, float, str]] = OrderedDict()
        self._by_key: dict[tuple[str, str, int, str], str] = {}
        self._lock = threading.Lock()
        self.pool = pool if pool is not None else UpstreamPool()
        self.cache = cache if cache is not None else HlsSegmentCache()
        self.freeze = freeze if freeze is not None else HlsFreezeTracker()

    def register(self, url: str, kind: str, session, source: str = "") -> str:
        key = (url, kind, id(session), source)
        now = time.monotonic()
        with self._lock:
            handle = self._by_key.get(key)
            if handle and handle in self._entries:
                self._entries[handle] = (url, kind, session, now, source)
                self._entries.move_to_end(handle)
                return handle
            handle = secrets.token_urlsafe(12)
            self._entries[handle] = (url, kind, session, now, source)
            self._by_key[key] = handle
            while len(self._entries) > self.max_entries:
                old, (old_url, old_kind, old_session, _, old_source) = self._entries.popitem(last=False)
                self._by_key.pop((old_url, old_kind, id(old_session), old_source), None)
            return handle

    def resolve(self, handle: str, kind: str, *, with_source: bool = False):
        """``(url, session)`` ou ``None`` si le code est inconnu ou expiré."""
        if not HANDLE_RE.fullmatch(handle):
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(handle)
            if entry is None or entry[1] != kind:
                return None
            url, _, session, used, source = entry
            if now - used > self.ttl:
                del self._entries[handle]
                self._by_key.pop((url, kind, id(session), source), None)
                return None
            self._entries[handle] = (url, kind, session, now, source)
            self._entries.move_to_end(handle)
            return (url, session, source) if with_source else (url, session)

    def __len__(self) -> int:
        return len(self._entries)


def _is_playlist_uri(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return path.endswith(".m3u8") or path.endswith(".m3u")


def segment_ext(url: str) -> str:
    match = EXT_RE.search(urlsplit(url).path)
    ext = match.group(1).lower() if match else "ts"
    return ext if ext not in ("m3u8", "m3u") else "ts"


def inject_discontinuity(manifest_text: str) -> str:
    """Insère ``#EXT-X-DISCONTINUITY`` avant le premier segment média après une bascule de source HLS.

    Indique aux lecteurs (AVPlayer/Apple TV, ExoPlayer, TiviMate, VLC) de réinitialiser proprement
    le décodeur sans figer l'image. Sans effet sur un manifeste maître (``#EXT-X-STREAM-INF``).
    """
    if "#EXT-X-STREAM-INF" in manifest_text or "#EXT-X-DISCONTINUITY" in manifest_text:
        return manifest_text
    lines = manifest_text.splitlines()
    for idx, line in enumerate(lines):
        if line.strip().startswith("#EXTINF"):
            lines.insert(idx, "#EXT-X-DISCONTINUITY")
            return "\n".join(lines) + "\n"
    return manifest_text


def rewrite_manifest(text: str, base_url: str, link) -> str:
    """Réécrit un manifeste HLS. ``link(url_absolue, est_un_manifeste) -> url_locale``."""
    if not text.lstrip("\ufeff").lstrip().startswith("#EXTM3U"):
        raise ValueError("Réponse du fournisseur qui n'est pas un manifeste HLS")
    out: list[str] = []
    expect_playlist = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            out.append("")
            continue
        if line.startswith("#"):
            if line.startswith("#EXT-X-STREAM-INF"):
                expect_playlist = True
            if 'URI="' in line:
                is_playlist = line.startswith(PLAYLIST_TAGS)

                def replace(match: re.Match) -> str:
                    target = urljoin(base_url, match.group(1))
                    if urlsplit(target).scheme not in ("http", "https"):
                        return match.group(0)  # data:, skd:// … laissés tels quels
                    return f'URI="{link(target, is_playlist)}"'

                line = URI_ATTR_RE.sub(replace, line)
            out.append(line)
            continue
        target = urljoin(base_url, line)
        if urlsplit(target).scheme in ("http", "https"):
            out.append(link(target, expect_playlist or _is_playlist_uri(target)))
        else:
            out.append(line)
        expect_playlist = False
    return "\n".join(out) + "\n"


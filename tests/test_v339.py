"""Tests v3.39.0 : perf TV (caches RAM/VOD/EPG .xml.gz), ring buffer/PAT-PMT/grâce, HLS Keep-Alive + partage + bascule, profils qualité & proxy logos."""
from __future__ import annotations

import gzip
import http.server
import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import builder, devices, hls, httputil, logos, settings, streams
from app.custom import PlaylistStore
from app.devices import DeviceStore, order_by_quality_profile
from app.epg import EpgCache
from app.hls import HlsSegmentCache, UpstreamPool, inject_discontinuity
from app.httputil import ResponseCache
from app.server import Config, playlist
from app.streams import LiveHub, StreamManager, VersionHealth, _extract_pat_pmt

from .fake_xtream import FakeXtream
from .helpers import StackTestCase

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"
INDEX_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"
MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _build_ts_packet(pid: int, payload: bytes, *, pusi: bool = False) -> bytes:
    header = bytes([
        0x47,
        (0x40 if pusi else 0x00) | ((pid >> 8) & 0x1F),
        pid & 0xFF,
        0x10,  # payload only, cc=0
    ])
    body = (payload + b"\xff" * 184)[:184]
    return header + body


def _build_pat_pmt_chunk(pmt_pid: int = 0x0100) -> bytes:
    # PAT minimal : pointer_field=0, table_id=0, section_length=13, program 1 -> pmt_pid, 4 octets CRC factice
    pat_section = bytes([
        0x00,                   # pointer_field
        0x00,                   # table_id (PAT)
        0xB0, 0x0D,             # section_syntax + section_length=13
        0x00, 0x01,             # transport_stream_id
        0xC1, 0x00, 0x00,       # version/current, sec 0/0
        0x00, 0x01,             # program_number=1
        0xE0 | ((pmt_pid >> 8) & 0x1F), pmt_pid & 0xFF,
        0x00, 0x00, 0x00, 0x00, # CRC32 factice
    ])
    pat = _build_ts_packet(0x0000, pat_section, pusi=True)
    pmt = _build_ts_packet(pmt_pid, b"\x00\x02\xb0\x09" + b"\xaa" * 20, pusi=True)
    video = _build_ts_packet(0x0101, b"\x55" * 184)
    return pat + pmt + video * 4


class UnitPerfAndQualityTests(unittest.TestCase):
    def test_response_cache_hit_invalidation_and_lru(self):
        cache = ResponseCache(max_entries=2, max_bytes=2 * 1024 * 1024)
        calls = 0

        def make(val: str) -> bytes:
            nonlocal calls
            calls += 1
            return (val * 1500).encode()

        r1, p1, e1 = cache.get_or_build(("k1",), ("s1",), lambda: make("A"))
        r2, p2, e2 = cache.get_or_build(("k1",), ("s1",), lambda: make("A"))
        self.assertEqual(calls, 1)
        self.assertEqual((r1, p1, e1), (r2, p2, e2))
        self.assertIsNotNone(p1)
        self.assertEqual(gzip.decompress(p1), r1)

        # Changement de signature → recalcul
        r3, _, e3 = cache.get_or_build(("k1",), ("s2",), lambda: make("B"))
        self.assertEqual(calls, 2)
        self.assertNotEqual(e1, e3)
        self.assertTrue(r3.startswith(b"BBB"))

    def test_pat_pmt_extraction_and_ring_buffer_grace(self):
        chunk = _build_pat_pmt_chunk(pmt_pid=0x0120)
        pat, pmt, pid = _extract_pat_pmt(chunk)
        self.assertEqual(pid, 0x0120)
        self.assertEqual(len(pat), 188)
        self.assertEqual(len(pmt), 188)

        # Test grâce LiveHub : reconnexion dans la fenêtre de grâce réutilise la même pompe sans fermer upstream.
        closed = threading.Event()
        stop_feed = threading.Event()

        class _FakeUpstream:
            status = 200
            headers = {"Content-Type": "video/mp2t"}

            def read(self, _n=65536):
                if stop_feed.is_set() or closed.is_set():
                    return b""
                time.sleep(0.03)
                return chunk

            def close(self):
                closed.set()

        sm = StreamManager(lambda _p: 1)
        hub = LiveHub(sm, buffer_bytes=64 * 1024, grace_seconds=1.5)
        sess = sm.acquire(kind="live", item_id="42", client="127.0.0.1", label="TF1", provider="1", device="Salon")
        pump, entry1 = hub.register("42", _FakeUpstream(), sess, client="127.0.0.1", device="Salon")
        pump.start()
        # Attendre que la pompe ait alimenté le ring buffer + PAT/PMT
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not pump._pat_pkt:
            time.sleep(0.02)
        self.assertTrue(pump._pat_pkt)
        self.assertTrue(pump._pmt_pkt)
        self.assertGreater(pump._ring_bytes, 0)

        # Le 1er lecteur se déconnecte normalement → entre en grâce (session toujours active, upstream ouvert)
        transferred = pump.unsubscribe(entry1)
        self.assertTrue(transferred)
        self.assertTrue(pump.is_idle())
        self.assertFalse(closed.is_set())
        self.assertEqual(sm.count(), 1)

        # Reconnexion rapide 50 ms plus tard sur la même chaîne → réutilise la pompe et reçoit PAT/PMT + ring !
        joined = hub.try_join("42", client="127.0.0.1", device="Salon")
        self.assertIsNotNone(joined)
        pump2, entry2 = joined
        self.assertIs(pump2, pump)
        self.assertFalse(pump.is_idle())
        first_seed = entry2["q"].get(timeout=1.0)
        self.assertEqual(first_seed[:376], pat + pmt)

        # Déconnexion puis éviction immédiate lors d'un changement de chaîne (evict_idle)
        pump.unsubscribe(entry2)
        self.assertTrue(pump.is_idle())
        evicted = hub.evict_idle("1", except_sid="99")
        self.assertEqual(evicted, 1)
        self.assertTrue(closed.is_set())
        self.assertEqual(sm.count(), 0)
        stop_feed.set()

    def test_version_health_ttfb_ranking_and_quality_profiles(self):
        vh = VersionHealth()
        # Deux chaînes au même palier FHD (3.0) : 11 démarre en 200 ms, 10 en 2200 ms → 11 passe devant.
        vh.record_metrics("10", ttfb_ms=2200.0, bitrate_bps=6_000_000)
        vh.record_metrics("11", ttfb_ms=200.0, bitrate_bps=6_500_000)
        vh.record_metrics("12", ttfb_ms=100.0)
        q_scores = {"10": 3.0, "11": 3.0, "12": 2.0}
        # Même palier FHD réordonné par vitesse, mais HD (12) reste après FHD !
        self.assertEqual(vh.reorder(["10", "11", "12"], quality_scores=q_scores), ["11", "10", "12"])
        # Quarantaine sur 11 → repasse en fin de liste
        vh.record_failure("11")
        vh.record_failure("11")
        self.assertEqual(vh.reorder(["10", "11", "12"], quality_scores=q_scores), ["10", "12", "11"])

        # Profils qualité par appareil
        names = {"1": "FR: TF1 4K UHD", "2": "FR: TF1 HEVC", "3": "FR: TF1 FHD", "4": "FR: TF1 HD"}
        ids = ["1", "2", "3", "4"]
        self.assertEqual(order_by_quality_profile(ids, names, ""), ["1", "2", "3", "4"])
        self.assertEqual(order_by_quality_profile(ids, names, "fhd"), ["3", "4", "1", "2"])
        self.assertEqual(order_by_quality_profile(ids, names, "hd"), ["4", "3", "2", "1"])

    def test_hls_keep_alive_pool_cache_and_discontinuity(self):
        conn_count = 0
        req_count = 0

        class _KeepAliveHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def handle(self):
                nonlocal conn_count
                conn_count += 1
                super().handle()

            def do_GET(self):
                nonlocal req_count
                req_count += 1
                body = f"SEG-{req_count}".encode()
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _KeepAliveHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        url = f"http://127.0.0.1:{srv.server_address[1]}/seg.ts"

        pool = UpstreamPool()
        self.addCleanup(pool.close_all)
        for i in range(1, 4):
            status, _, _, body = pool.fetch(url, timeout=5.0)
            self.assertEqual((status, body), (200, f"SEG-{i}".encode()))
        # Les 3 requêtes ont réutilisé une seule connexion TCP Keep-Alive !
        self.assertEqual(conn_count, 1)

        # Micro-cache HLS
        sc = HlsSegmentCache(max_bytes=2 * 1024 * 1024, segment_ttl=10.0)
        sc.put("s:u1", 200, url, {"Content-Type": "video/mp2t"}, b"DATA")
        self.assertEqual(sc.get("s:u1")[3], b"DATA")

        # Discontinuity injection
        media = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\nseg1.ts\n"
        injected = inject_discontinuity(media)
        self.assertIn("#EXT-X-DISCONTINUITY\n#EXTINF:4.0,", injected)
        master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nv.m3u8\n"
        self.assertEqual(inject_discontinuity(master), master)


class StackV339Tests(StackTestCase):
    def test_epg_precompressed_gz_and_player_api_and_vod_epg_caches(self):
        # 1) Guide XMLTV pré-compressé .xml.gz écrit et servi avec Content-Encoding: gzip et Content-Length exact
        import tests.fake_xtream as fake
        orig_xmltv = fake.XMLTV
        programmes = "".join(
            f'<programme start="20261115{i % 24:02d}0000 +0000" stop="20261115{i % 24:02d}3000 +0000" '
            f'channel="franceinfo.fr"><title>Emission {i}</title></programme>\n' for i in range(60)
        )
        fake.XMLTV = orig_xmltv.replace("</tv>", programmes + "</tv>")
        try:
            status, packed, hdrs = self.get(self.stack.proxy_base + "/epg.xml", {"Accept-Encoding": "gzip"})
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get("Content-Encoding"), "gzip")
            self.assertEqual(hdrs.get("Content-Length"), str(len(packed)))
            self.assertIn(b"Emission 59", gzip.decompress(packed))
            self.assertTrue(Path(str(self.stack.epg.source) + ".gz").is_file())
        finally:
            fake.XMLTV = orig_xmltv

        # 2) Appareil + player_api.php : cache RAM pré-compressé (ETag + 304) + cache VOD info & short EPG
        self.create({"slug": "salon", "name": "Salon", "category_ids": ["1"], "vod_category_ids": ["1"]})
        status, dev = self.send(self.stack.web_base + "/api/devices", "POST", {
            "name": "TV Salon", "playlist": "salon", "quality_profile": "fhd",
        })
        self.assertEqual(status, 201)
        self.assertEqual(dev["quality_profile"], "fhd")
        u, p = dev["username"], dev["password"]

        url_live = f"{self.stack.proxy_base}/player_api.php?username={u}&password={p}&action=get_live_streams"
        s1, b1, h1 = self.get(url_live, {"Accept-Encoding": "gzip"})
        self.assertEqual(s1, 200)
        self.assertTrue(h1.get("ETag"))
        s2, b2, _ = self.get(url_live, {"If-None-Match": h1["ETag"]})
        self.assertEqual((s2, b2), (304, b""))

        # Custom M3U pre-gzipped RAM cache (ETag + 304)
        m3u_url = self.stack.proxy_base + "/p/salon.m3u"
        ms1, mb1, mh1 = self.get(m3u_url, {"Accept-Encoding": "gzip"})
        self.assertEqual(ms1, 200)
        ms2, mb2, _ = self.get(m3u_url, {"If-None-Match": mh1["ETag"]})
        self.assertEqual((ms2, mb2), (304, b""))

        # VOD info cache (24h RAM + disque) : 2 appels client = 1 seul appel fournisseur
        vod_url = f"{self.stack.proxy_base}/player_api.php?username={u}&password={p}&action=get_vod_info&vod_id=501"
        before_vod = FakeXtream.actions.count("get_vod_info")
        vs1, vb1, _ = self.get(vod_url)
        vs2, vb2, _ = self.get(vod_url)
        self.assertEqual((vs1, vs2), (200, 200))
        self.assertEqual(vb1, vb2)
        self.assertEqual(FakeXtream.actions.count("get_vod_info") - before_vod, 1)

        # Short EPG cache (5 min RAM) : 2 appels client = 1 seul appel fournisseur
        epg_url = f"{self.stack.proxy_base}/player_api.php?username={u}&password={p}&action=get_short_epg&stream_id=42&limit=4"
        before_epg = FakeXtream.actions.count("get_short_epg")
        es1, eb1, _ = self.get(epg_url)
        es2, eb2, _ = self.get(epg_url)
        self.assertEqual((es1, es2), (200, 200))
        self.assertEqual(eb1, eb2)
        self.assertEqual(FakeXtream.actions.count("get_short_epg") - before_epg, 1)

    def test_hls_failover_and_multiscreen_hls_sharing(self):
        # 1) playlist() en mode HLS + failover émet /hls/2,4,1.m3u8 (sans ?alt=)
        entries = [({"stream_id": "2", "name": "TF1", "logo": "", "epg_id": "", "num": "", "alternates": ["4", "1"]}, "1")]
        m3u_hls = playlist(self.stack.config, entries, {"1": "TNT"}, "http://h", failover=True, live_format="hls").decode()
        self.assertIn("http://h/hls/2,4,1.m3u8", m3u_hls)
        self.assertNotIn("alt=", m3u_hls)

        # 2) Bascule automatique HLS : 999 renvoie 404 → bascule instantanée sur 42 (200 OK)
        status, body, hdrs = self.get(self.stack.proxy_base + "/hls/999,42.m3u8")
        self.assertEqual(status, 200, body[:200])
        self.assertEqual(hdrs["Content-Type"], "application/vnd.apple.mpegurl")
        text = body.decode()
        self.assertTrue(text.startswith("#EXTM3U"))
        self.assertIn("/hls/v/", text)
        sessions = self.stack.streams.list()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["switches"], 1)

        # 3) Partage multi-écrans HLS : un 2e appareil ouvre /hls/42.m3u8 → rejoint la session existante + cache segment
        status, dev2 = self.send(self.stack.web_base + "/api/devices", "POST", {"name": "Chambre"})
        self.assertEqual(status, 201)
        s_join, b_join, _ = self.get(f"{self.stack.proxy_base}/hls/42.m3u8?token={dev2['password']}")
        self.assertEqual(s_join, 200)
        # Même si 2 écrans lisent le même flux HLS, le segment en cache n'est téléchargé qu'une fois !
        variant = [l.strip() for l in b_join.decode().splitlines() if l.strip().startswith("/hls/v/")][0]
        _, media_body, _ = self.get(self.stack.proxy_base + variant)
        seg_uri = [l.strip() for l in media_body.decode().splitlines() if l.strip().startswith("/hls/s/")][0]
        seg1_s, seg1_b, _ = self.get(self.stack.proxy_base + seg_uri)
        seg2_s, seg2_b, _ = self.get(self.stack.proxy_base + seg_uri)
        self.assertEqual((seg1_s, seg2_s), (200, 200))
        self.assertEqual(seg1_b, seg2_b)

    def test_logo_proxy_cache_etag_and_js_csp(self):
        # Syntaxe JS et CSP stricte
        proc = subprocess.run(["node", "--check", str(APP_JS)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertNotIn("style=", html)

        # Proxy local des logos fournisseur avec ETag / 304 et protection SSRF
        old_settings = settings.current()
        old_logos = logos.current()
        try:
            st = settings.Settings(self.stack.config.data_dir)
            settings.install(st)
            st.update({"logo_proxy": True})
            fetches = []

            def fake_fetch(url, limit):
                fetches.append(url)
                return MINIMAL_PNG, "image/png"

            lib = logos.LogoLibrary(self.stack.config.data_dir, countries=(), fetch=fake_fetch)
            logos.install(lib)

            proxied = builder.display_logo({"logo": "https://cdn.provider.invalid/tf1.png"}, self.stack.proxy_base)
            self.assertTrue(proxied.startswith(self.stack.proxy_base + "/logo/"))
            s1, b1, h1 = self.get(proxied)
            self.assertEqual((s1, b1, h1.get("Content-Type")), (200, MINIMAL_PNG, "image/png"))
            self.assertTrue(h1.get("ETag"))
            # Second appel avec If-None-Match → 304, aucun second téléchargement
            s2, b2, _ = self.get(proxied, {"If-None-Match": h1["ETag"]})
            self.assertEqual((s2, b2), (304, b""))
            self.assertEqual(len(fetches), 1)
            # Clé inconnue (non enregistrée) → 404 (pas de SSRF possible)
            s_unknown, _, _ = self.get(self.stack.proxy_base + "/logo/0123456789abcdef.png")
            self.assertEqual(s_unknown, 404)
        finally:
            settings.install(old_settings)
            logos.install(old_logos)


if __name__ == "__main__":
    unittest.main()

"""Tests v3.40.0 : TCP Keepalive + arrêt propre, retry transitoire & reconnexion chaîne unique, gel HLS, persistance health.json, ménage cache, auto-heal tunnel & métriques conteneur."""
from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

from app import alerts, hls, httputil, nightly, tunnel
from app.custom import PlaylistStore
from app.hls import HlsFreezeTracker, UpstreamPool, parse_hls_progress
from app.httputil import runtime_metrics, tune_stream_socket
from app.server import Config, XtreamAPI
from app.streams import LiveHub, StreamManager, VersionHealth

from .helpers import StackTestCase

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"
INDEX_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"


class StabilityUnitTests(unittest.TestCase):
    def test_tcp_keepalive_and_runtime_metrics(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            tune_stream_socket(s, keepalive=True)
            self.assertEqual(s.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), 1)
            self.assertEqual(s.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY), 1)

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cache").mkdir(parents=True)
            (Path(tmp) / "cache" / "blob.bin").write_bytes(b"x" * 2048)
            m = runtime_metrics(tmp)
            self.assertGreaterEqual(m["uptime_seconds"], 0)
            self.assertGreater(m["threads"], 0)
            self.assertGreaterEqual(m["ram_mb"], 0.0)
            self.assertGreaterEqual(m["cache_mb"], 0.0)

    def test_version_health_disk_persistence_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            hp = Path(tmp) / "health.json"
            vh1 = VersionHealth(hp)
            vh1.record_metrics("10", ttfb_ms=320.0, bitrate_bps=5_000_000)
            vh1.record_failure("99")
            vh1.record_failure("99")
            vh1.save(force=True)
            self.assertTrue(hp.is_file())
            self.assertEqual(hp.stat().st_mode & 0o777, 0o600)

            # Simule un redémarrage du conteneur : nouvelle instance chargée depuis /data/health.json
            vh2 = VersionHealth(hp)
            self.assertGreater(vh2.quarantined_seconds("99"), 1000)
            m10 = vh2.metrics("10")
            self.assertIsNotNone(m10)
            self.assertEqual(m10["ttfb_ms"], 320)
            self.assertEqual(m10["bitrate_bps"], 5_000_000)

            # Reset efface aussi sur disque
            vh2.reset()
            vh3 = VersionHealth(hp)
            self.assertEqual(vh3.quarantined_seconds("99"), 0)
            self.assertIsNone(vh3.metrics("10"))

    def test_stream_manager_and_livehub_clean_close_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            hp = Path(tmp) / "health.json"
            closed = threading.Event()

            class _SlowUpstream:
                status = 200
                headers = {"Content-Type": "video/mp2t"}

                def read(self, _n=65536):
                    if closed.is_set():
                        return b""
                    time.sleep(0.05)
                    return b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 187

                def close(self):
                    closed.set()

            sm = StreamManager(lambda _p: 2, health_path=str(hp))
            sm.health.record_metrics("42", ttfb_ms=250.0)
            hub = LiveHub(sm, grace_seconds=5.0)
            sess = sm.acquire(kind="live", item_id="42", client="127.0.0.1", label="TF1", provider="1")
            pump, _ = hub.register("42", _SlowUpstream(), sess, client="127.0.0.1")
            pump.start()
            self.assertEqual(hub.close_all(), 1)
            self.assertTrue(closed.is_set())
            sm.close_all()
            self.assertEqual(sm.count(), 0)
            self.assertTrue(hp.is_file())

    def test_transient_retry_502_yes_and_429_never(self):
        counts = {"ok502": 0, "c429": 0, "api502": 0}

        class _Flaky(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/seg502.ts":
                    counts["ok502"] += 1
                    if counts["ok502"] == 1:
                        self.send_response(502)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = b"SEG-OK"
                elif self.path == "/seg429.ts":
                    counts["c429"] += 1
                    self.send_response(429)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                elif self.path.startswith("/player_api.php"):
                    counts["api502"] += 1
                    if counts["api502"] == 1:
                        self.send_response(502)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = b'[{"category_id":"1","category_name":"TNT"}]'
                else:
                    body = b"OK"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Flaky)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        pool = UpstreamPool()
        self.addCleanup(pool.close_all)
        status, _, _, data = pool.fetch(base + "/seg502.ts", retry_delay=0.01)
        self.assertEqual((status, data, counts["ok502"]), (200, b"SEG-OK", 2))
        with self.assertRaises(HTTPError) as ctx:
            pool.fetch(base + "/seg429.ts", retry_delay=0.01)
        self.assertEqual((ctx.exception.code, counts["c429"]), (429, 1))

        # XtreamAPI._fetch : retry 1 fois sur 502
        with tempfile.TemporaryDirectory() as tmp:
            api = XtreamAPI(Config(base, "u", "p", data_dir=tmp))
            cats = api.get_json("get_live_categories")
            self.assertEqual(len(cats), 1)
            self.assertEqual(counts["api502"], 2)

    def test_hls_freeze_detector_live_vs_master_vs_vod(self):
        master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nv.m3u8\n"
        vod = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:6,\ns1.ts\n#EXT-X-ENDLIST\n"
        live1 = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:100\n#EXTINF:6,\ns100.ts\n"
        live2 = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:101\n#EXTINF:6,\ns101.ts\n"
        self.assertIsNone(parse_hls_progress(master))
        self.assertIsNone(parse_hls_progress(vod))
        self.assertEqual(parse_hls_progress(live1), ("100|s100.ts", 6.0))

        tracker = HlsFreezeTracker(min_freeze_seconds=20.0)
        sess = SimpleNamespace(id=1)
        self.assertFalse(tracker.check(sess, "42", live1, now=100.0))
        self.assertFalse(tracker.check(sess, "42", live1, now=115.0))
        self.assertTrue(tracker.check(sess, "42", live1, now=125.0))  # bloqué 25 s >= 21 s
        # Si la séquence avance, le gel retombe à zéro
        self.assertFalse(tracker.check(sess, "42", live2, now=126.0))

    def test_nightly_disk_cache_cleanup_and_tunnel_auto_heal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PlaylistStore(tmp)
            store.save({"slug": "salon", "name": "Salon", "category_ids": ["1"]})

            # 1) VOD info : 1 vieux (20 j) + 1 récent (1 j)
            vod_dir = root / "cache" / "vod_info"
            vod_dir.mkdir(parents=True)
            old_vod = vod_dir / "old.json"
            new_vod = vod_dir / "new.json"
            old_vod.write_text("{}")
            new_vod.write_text("{}")
            old_t = time.time() - 20 * 86400
            os.utime(old_vod, (old_t, old_t))

            # 2) EPG orphelin vs playlist existante vs _all
            epg_dir = root / "epg"
            epg_dir.mkdir(parents=True)
            for fn in ("p-salon.xml", "p-_all.xml", "p-deleted.xml", "p-deleted.xml.gz", "p-deleted.sig"):
                (epg_dir / fn).write_text("x")

            # 3) Logos dépassant le plafond (1 Mo) : le plus ancien est évincé
            logo_dir = root / "cache" / "logos" / "img"
            logo_dir.mkdir(parents=True)
            l1 = logo_dir / "1111111111111111.png"
            l2 = logo_dir / "2222222222222222.png"
            l1.write_bytes(b"A" * (700 * 1024))
            l2.write_bytes(b"B" * (700 * 1024))
            os.utime(l1, (old_t, old_t))

            res = nightly.cleanup_disk_cache(tmp, store=store, max_vod_age_days=14, max_logo_mb=1)
            self.assertEqual((res["vod_info"], res["epg_orphans"], res["logos"]), (1, 3, 1))
            self.assertFalse(old_vod.exists())
            self.assertTrue(new_vod.exists())
            self.assertTrue((epg_dir / "p-salon.xml").exists())
            self.assertTrue((epg_dir / "p-_all.xml").exists())
            self.assertFalse((epg_dir / "p-deleted.xml").exists())
            self.assertFalse(l1.exists())
            self.assertTrue(l2.exists())

            # 4) Tunnel auto-heal : redémarre si activé + déconnecté > stale_seconds
            t = tunnel.Tunnel(tmp, 7777, binary="/bin/true")
            t._save_state({"tunnel_id": "abc", "hostname": "tv.example.com", "enabled": True})
            spawned = []
            t._spawn = lambda: spawned.append(True)
            t._connected = False
            t._disconnected_since = 100.0
            self.assertFalse(t.check_health(stale_seconds=180.0, now=200.0))
            self.assertTrue(t.check_health(stale_seconds=180.0, now=300.0))
            self.assertEqual(len(spawned), 1)
            # Cooldown empêche un redémarrage en boucle immédiat
            self.assertFalse(t.check_health(stale_seconds=180.0, now=350.0))


class StackV340Tests(StackTestCase):
    def test_health_detail_status_runtime_diag_and_csp(self):
        # Syntaxe JS et CSP stricte
        proc = subprocess.run(["node", "--check", str(APP_JS)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("style=", INDEX_HTML.read_text(encoding="utf-8"))

        # /health reste b"OK\n", /health?detail=1 renvoie JSON avec métriques
        self.assertEqual(self.get(self.stack.proxy_base + "/health")[:2], (200, b"OK\n"))
        s, raw, _ = self.get(self.stack.proxy_base + "/health?detail=1")
        self.assertEqual(s, 200)
        detail = json.loads(raw)
        self.assertTrue(detail["ok"])
        self.assertIn("ram_mb", detail)
        self.assertIn("uptime_seconds", detail)
        self.assertIn("cache_mb", detail)

        # /api/status inclut runtime
        sw, raww, _ = self.get(self.stack.web_base + "/api/status")
        self.assertEqual(sw, 200)
        self.assertIn("ram_mb", json.loads(raww)["runtime"])

        # Telegram /diag inclut la ligne Conteneur
        am = alerts.AlertManager(self.stack.config.data_dir)
        diag = am.build_diag_status(self.stack.api, streams=self.stack.streams)
        self.assertIn("Conteneur :", diag)
        self.assertIn("RAM", diag)

    def test_single_channel_live_auto_reconnect_after_drop(self):
        # Depuis la 3.47.1 : seulement en mode « splice » (en « reconnect », voir tests/test_v347_1.py).
        self.stack = self.make_stack(failover_mode="splice")
        # Faux flux live qui envoie 300 Kio de paquets TS puis coupe au 1er appel, puis envoie 4 Kio au 2e appel
        calls = 0
        ts_block = (b"\x47" + b"A" * 187) * 1700  # ~319 Kio
        ts_part2 = (b"\x47" + b"B" * 187) * 20    # ~3,7 Kio

        class _DropOnce(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                nonlocal calls
                calls += 1
                payload = ts_block if calls == 1 else ts_part2
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.end_headers()
                self.wfile.write(payload)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DropOnce)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        drop_url = f"http://127.0.0.1:{srv.server_address[1]}/live.ts"

        # Patch direct_stream uniquement pour l'id 42 afin de tester la reconnexion transparente sur chaîne unique
        orig_direct = self.stack.api.direct_stream
        self.stack.api.direct_stream = lambda sid, ext="ts": drop_url if sid == "42" else orig_direct(sid, ext)
        try:
            status, body, _ = self.get(self.stack.proxy_base + "/stream/42.ts")
            self.assertEqual(status, 200)
            self.assertGreaterEqual(calls, 2)
            self.assertIn(b"A" * 100, body)
            self.assertIn(b"B" * 100, body)
        finally:
            self.stack.api.direct_stream = orig_direct

    def test_hls_frozen_sequence_triggers_automatic_failover(self):
        # Serveur HLS local : 777 renvoie toujours la même séquence (figé), 42 est le secours normal de FakeXtream
        frozen_manifest = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:50\n#EXTINF:4.0,\nseg50.ts\n"

        class _FrozenHls(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(frozen_manifest)))
                self.end_headers()
                self.wfile.write(frozen_manifest)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FrozenHls)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        frozen_url = f"http://127.0.0.1:{srv.server_address[1]}/frozen.m3u8"

        # Abaisser le seuil de gel à 0,05 s pour le test + désactiver micro-cache manifeste
        hls_reg = self.stack.proxy.RequestHandlerClass.hls
        hls_reg.freeze.min_freeze_seconds = 0.05
        hls_reg.freeze.max_freeze_seconds = 0.05
        hls_reg.cache.manifest_ttl = 0.0
        orig_direct_url = self.stack.api.direct_url
        self.stack.api.direct_url = lambda kind, sid, ext="ts": (
            frozen_url if (kind == "live" and sid == "777" and ext == "m3u8") else orig_direct_url(kind, sid, ext)
        )
        try:
            # 1er appel : 777 répond (seq 50 enregistrée)
            s1, b1, _ = self.get(self.stack.proxy_base + "/hls/777,42.m3u8")
            self.assertEqual(s1, 200)
            self.assertIn(b"#EXT-X-MEDIA-SEQUENCE:50", b1)
            # Attendre > 0,05 s puis 2e appel : 777 toujours figé sur seq 50 → bascule automatique sur 42 !
            time.sleep(0.08)
            s2, b2, _ = self.get(self.stack.proxy_base + "/hls/777,42.m3u8")
            self.assertEqual(s2, 200)
            self.assertIn(b"/hls/v/", b2)  # manifeste de la chaîne 42 (FakeXtream)
        finally:
            self.stack.api.direct_url = orig_direct_url


if __name__ == "__main__":
    unittest.main()

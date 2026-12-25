"""Tests v3.43.0 : quota strict d'écrans simultanés par appareil (max_connections)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import __version__, restoration
from app.backups import BackupManager
from app.custom import PlaylistStore
from app.devices import DeviceStore, InvalidDevice
from app.server import Config, XtreamAPI, make_server, make_streams
from app.streams import LimitReached, StreamManager
from app.web import make_web_server
from app.xtream_emu import XtreamEmulator


class DeviceMaxConnectionsStoreTests(unittest.TestCase):
    def test_validation_persistence_and_v342_simulated_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            devices = DeviceStore(tmp)
            store = PlaylistStore(tmp)
            bkp = BackupManager(tmp)
            store.save({"slug": "proches", "name": "Proches", "category_ids": ["1"]})

            soeur = devices.create("TV Sœur", playlist="proches", max_connections=1)
            ami = devices.create("TV Ami", playlist="proches", max_connections="2")
            libre = devices.create("Salon", playlist="proches")
            self.assertEqual(soeur["max_connections"], 1)
            self.assertEqual(ami["max_connections"], 2)
            self.assertEqual(libre["max_connections"], 0)

            for bad in (-1, 10, "abc", True):
                with self.assertRaises(InvalidDevice):
                    devices.update(soeur["id"], {"max_connections": bad})

            updated = devices.update(ami["id"], {"max_connections": 1})
            self.assertEqual(updated["max_connections"], 1)

            # Vérifier la préservation à travers sauvegarde + restauration simulée v3.42.0
            snapshot = {"playlists": store.list(), "devices": devices.export()}
            devices.update(ami["id"], {"max_connections": 0})
            sim = restoration.restore(bkp, store, devices, {
                "backup": snapshot, "mode": "replace", "device_mode": "replace", "dry_run": True,
            })
            restoration.restore(bkp, store, devices, {
                "backup": snapshot, "mode": "replace", "device_mode": "replace",
                "revision": sim["revision"],
            })
            reloaded = {d["name"]: d["max_connections"] for d in DeviceStore(tmp).list()}
            self.assertEqual(reloaded, {"TV Sœur": 1, "TV Ami": 1, "Salon": 0})


class PerDeviceQuotaStreamManagerTests(unittest.TestCase):
    def test_three_screen_provider_sister_friend_and_backup_protected(self):
        # Abonnement 3 écrans : Sœur (1 max), Ami (1 max), 1 place réservée/libre pour secours
        mgr = StreamManager(lambda _p: 3, takeover=True)
        s_soeur = mgr.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1",
                              device="TV Sœur", device_id="dev_soeur", max_connections=1)
        s_ami_1 = mgr.acquire(kind="live", item_id="20", client="2.2.2.1", label="M6",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertEqual(mgr.count("1"), 2)

        # Ami ouvre un 2e écran (autre IP) avec ses identifiants → sa propre 1re lecture est coupée (avec cooldown),
        # Sœur N'EST JAMAIS coupée, et la 3e connexion (secours) reste libre !
        s_ami_2 = mgr.acquire(kind="live", item_id="21", client="2.2.2.2", label="Arte",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s_ami_1.cancelled.is_set())
        self.assertFalse(s_soeur.cancelled.is_set())
        self.assertFalse(s_ami_2.cancelled.is_set())
        self.assertEqual(mgr.count("1"), 2)
        self.assertTrue(mgr.in_cooldown("2.2.2.1", "TV Ami", "live", "20"))

        # Zapping d'Ami depuis la même IP (2.2.2.2) → remplacement fluide sans cooldown
        s_ami_3 = mgr.acquire(kind="live", item_id="22", client="2.2.2.2", label="France 2",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s_ami_2.cancelled.is_set())
        self.assertFalse(mgr.in_cooldown("2.2.2.2", "TV Ami", "live", "21"))
        self.assertEqual(mgr.count("1"), 2)

        # La 3e connexion (secours) est toujours immédiatement disponible !
        s_secours = mgr.acquire(kind="live", item_id="30", client="3.3.3.3", label="Canal+",
                                device="Salon", device_id="dev_salon", max_connections=0)
        self.assertFalse(s_secours.cancelled.is_set())
        self.assertFalse(s_soeur.cancelled.is_set())
        self.assertFalse(s_ami_3.cancelled.is_set())
        self.assertEqual(mgr.count("1"), 3)

    def test_no_takeover_refuses_second_screen_with_device_limit_flag(self):
        mgr = StreamManager(lambda _p: 3, takeover=False)
        s1 = mgr.acquire(kind="live", item_id="10", client="2.2.2.1", label="TF1",
                         device="TV Ami", device_id="dev_ami", max_connections=1)
        with self.assertRaises(LimitReached) as ctx:
            mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                        device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(ctx.exception.device_limit)
        self.assertEqual(ctx.exception.args[0], 1)
        self.assertFalse(s1.cancelled.is_set())
        # Même IP (zapping) continue de fonctionner même avec takeover=False
        s2 = mgr.acquire(kind="live", item_id="20", client="2.2.2.1", label="M6",
                         device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())

    def test_shared_stream_with_other_device_is_never_killed_by_device_limit(self):
        mgr = StreamManager(lambda _p: 3, takeover=True)
        # Sœur et Ami regardent TF1 ensemble (flux partagé, 1 connexion fournisseur)
        shared = mgr.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1",
                             device="TV Sœur", device_id="dev_soeur", max_connections=1)
        shared.add_viewer(client="1.1.1.1", device="TV Sœur", device_id="dev_soeur")
        shared.add_viewer(client="2.2.2.1", device="TV Ami", device_id="dev_ami")
        self.assertFalse(shared.exclusive_to_device("dev_ami"))
        # Ami ouvre M6 : le flux partagé de Sœur n'est PAS coupé
        s_ami = mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                            device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertFalse(shared.cancelled.is_set())
        self.assertFalse(s_ami.cancelled.is_set())

    def test_enforce_device_limit_trims_excess_oldest_streams(self):
        mgr = StreamManager(lambda _p: 5, takeover=True)
        s1 = mgr.acquire(kind="live", item_id="10", client="2.2.2.1", label="TF1",
                         device="TV Ami", device_id="dev_ami", max_connections=0)
        s1.started -= 60
        s2 = mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                         device="TV Ami", device_id="dev_ami", max_connections=0)
        trimmed = mgr.enforce_device_limit("dev_ami", 1)
        self.assertEqual(trimmed, 1)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())


class EndToEndDeviceQuotaWebAndXtreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

        class MiniXtream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if "player_api.php" in self.path:
                    if "get_live_categories" in self.path:
                        body = json.dumps([{"category_id": "1", "category_name": "TNT"}]).encode()
                    elif "get_live_streams" in self.path:
                        body = json.dumps([
                            {"stream_id": 100, "name": "TF1", "category_id": "1", "num": 1},
                            {"stream_id": 101, "name": "M6", "category_id": "1", "num": 2},
                        ]).encode()
                    else:
                        body = json.dumps({
                            "user_info": {"auth": 1, "status": "Active", "max_connections": "3"},
                            "server_info": {"url": "127.0.0.1", "port": str(self.server.server_port)},
                        }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_error(404)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), MiniXtream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        up_url = f"http://127.0.0.1:{self.upstream.server_address[1]}"

        self.config = Config(
            xtream_url=up_url, username="u", password="p",
            port=0, web_port=0, data_dir=self.data_dir, enable_epg=False,
            stream_takeover=False,
        )
        self.api = XtreamAPI(self.config)
        self.store = PlaylistStore(self.data_dir)
        self.devices = DeviceStore(self.data_dir)
        self.streams = make_streams(self.config, self.api)
        self.proxy = make_server(self.config, host="127.0.0.1", port=0, api=self.api,
                                 store=self.store, streams=self.streams, devices=self.devices)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.web = make_web_server(self.config, self.api, self.store, host="127.0.0.1", port=0,
                                   streams=self.streams, devices=self.devices)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.web_base = f"http://127.0.0.1:{self.web.server_address[1]}"

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()
        self.proxy.shutdown()
        self.proxy.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.tmp.cleanup()

    def test_web_api_and_xtream_account_report_device_cap(self):
        # Créer un appareil limité à 1 écran via POST /api/devices
        req = Request(
            f"{self.web_base}/api/devices",
            data=json.dumps({"name": "TV Ami", "max_connections": 1}).encode(),
            method="POST",
            headers={
                "Origin": self.web_base,
                "Content-Type": "application/json",
                "X-Requested-With": "XtreamM3ULocal",
            },
        )
        with urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 201)
            dev = json.loads(r.read().decode())
        self.assertEqual(dev["max_connections"], 1)

        # L'API Xtream annonce bien max_connections="1" pour TV Ami (alors que l'abonnement a 3 écrans)
        emu = XtreamEmulator(self.api, self.store, self.config, streams=self.streams)
        acc = emu.account(dev, "127.0.0.1", "7777")
        self.assertEqual(acc["user_info"]["max_connections"], "1")

        # Si on abaisse ensuite le quota via PUT pendant que 2 flux tournent, l'excédent est coupé aussitôt
        s1 = self.streams.acquire(kind="live", item_id="100", client="9.9.9.1", label="TF1",
                                  device="TV Ami", device_id=dev["id"], max_connections=0)
        s1.started -= 30
        s2 = self.streams.acquire(kind="live", item_id="101", client="9.9.9.2", label="M6",
                                  device="TV Ami", device_id=dev["id"], max_connections=0)
        put_req = Request(
            f"{self.web_base}/api/devices/{dev['id']}",
            data=json.dumps({"max_connections": 1}).encode(),
            method="PUT",
            headers={
                "Origin": self.web_base,
                "Content-Type": "application/json",
                "X-Requested-With": "XtreamM3ULocal",
            },
        )
        with urlopen(put_req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())

    def test_version_js_syntax_and_strict_csp(self):
        self.assertGreaterEqual(tuple(map(int, __version__.split("."))), (3, 43, 1))
        root = Path(__file__).resolve().parents[1]
        res = subprocess.run(["node", "--check", str(root / "app" / "static" / "app.js")],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(html, re.compile(r'\s(?:style|on[a-z]+)\s*=', re.I))


class ZappingAndBlackScreenFixTests(unittest.TestCase):
    def test_livehub_ts_reassembly_keeps_exact_188_byte_packet_alignment(self):
        import io
        from app.streams import LiveHub
        from tests.test_v341 import _pat_pkt, _pmt_pkt, _ts_pkt, _video_pes_pkt

        # Construit un flux MPEG-TS valide découpé en morceaux NON multiples de 188 (ex. 65536 et 1448 octets)
        raw_stream = bytearray()
        for i in range(600):
            if i % 50 == 0:
                raw_stream.extend(_pat_pkt())
                raw_stream.extend(_pmt_pkt())
            raw_stream.extend(_video_pes_pkt(pts=90_000 + i * 3600))
            raw_stream.extend(_ts_pkt(0x0100, bytes([i & 0xFF]) * 184))

        chunks = []
        pos = 0
        sizes = (1448, 65536, 8192, 16384, 1448, 4096)
        si = 0
        while pos < len(raw_stream):
            sz = sizes[si % len(sizes)]
            chunks.append(bytes(raw_stream[pos:pos + sz]))
            pos += sz
            si += 1

        class ChunkedUpstream:
            status = 200
            headers = {"Content-Type": "video/mp2t"}

            def __init__(self, parts):
                self._it = iter(parts)
                self.closed = False

            def read1(self, _n):
                if self.closed:
                    return b""
                return next(self._it, b"")

            def close(self):
                self.closed = True

        sm = StreamManager(lambda _p: 1)
        hub = LiveHub(sm, buffer_bytes=512 * 1024, grace_seconds=0.0)
        sess = sm.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1")
        pump, entry1 = hub.register("10", ChunkedUpstream(chunks), sess, client="1.1.1.1")

        # Alimenter manuellement _consume_ts + _push_ring_locked pour vérifier le 2e écran (seed + live)
        collected_primary = bytearray()
        for c in chunks[:4]:
            out, aligned = pump._consume_ts(c)
            self.assertEqual(len(out) % 188, 0)
            self.assertEqual(len(aligned) % 188, 0)
            if aligned:
                with pump._lock:
                    pump._push_ring_locked(aligned)
            collected_primary.extend(out)

        # Un 2e écran rejoint : _seed_chunks_locked() + flux suivant doivent rester 100 % alignés sur 188 octets !
        with pump._lock:
            seeded = b"".join(pump._seed_chunks_locked())
        self.assertGreater(len(seeded), 0)
        self.assertEqual(len(seeded) % 188, 0)
        for off in range(0, len(seeded), 188):
            self.assertEqual(seeded[off], 0x47, f"Perte synchro MPEG-TS à l'octet {off} du burst")
        # Et le bloc suivant envoyé après le burst reste aussi exactement aligné
        out_next, _ = pump._consume_ts(chunks[4])
        combined = seeded + out_next
        self.assertEqual(len(combined) % 188, 0)
        for off in range(0, len(combined), 188):
            self.assertEqual(combined[off], 0x47, f"Désalignement MPEG-TS après le burst à l'octet {off}")
        pump.force_close()

    def test_shutdown_upstream_unblocks_stalled_socket_immediately(self):
        import io
        import time
        from app.streams import LiveHub

        release_srv = threading.Event()

        class StallingServer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.end_headers()
                self.wfile.write(b"\x47" * 376)
                self.wfile.flush()
                release_srv.wait(10.0)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), StallingServer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            sm = StreamManager(lambda _p: 1)
            hub = LiveHub(sm, grace_seconds=0.0)
            sess = sm.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1")
            up = urlopen(f"http://127.0.0.1:{srv.server_address[1]}/live.ts", timeout=10)
            pump, entry = hub.register("10", up, sess, client="1.1.1.1", stall_timeout=10.0)
            buf = io.BytesIO()
            t_stream = threading.Thread(target=pump.stream_to, args=(buf, entry), daemon=True)
            t_stream.start()
            time.sleep(0.15)  # laisse _run() lire les premiers 376 octets puis se bloquer sur read1()
            t0 = time.monotonic()
            pump.force_close()
            t_stream.join(timeout=2.0)
            elapsed = time.monotonic() - t0
            self.assertFalse(t_stream.is_alive())
            self.assertLess(elapsed, 0.8, "SHUT_RDWR doit débloquer read() en quelques ms (pas attendre 10 s)")
        finally:
            release_srv.set()
            srv.shutdown()
            srv.server_close()

    def test_ts_freeze_detector_ignores_zero_pts_and_large_iframe_chunks(self):
        from app.streams import TsFreezeDetector
        from tests.test_v341 import _pat_pkt, _pmt_pkt, _ts_pkt, _video_pes_pkt

        # 1) Remuxeur IPTV sans vrai PTS (PTS == 0 sur chaque image) : ne doit JAMAIS couper une chaîne lisible
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        for _ in range(15):
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=0) + _ts_pkt(0x0100) * 120
            self.assertEqual(det.feed(chunk, now=t), "")
            t += 0.4
        self.assertFalse(det.has_seen_pts)

        # 2) Grosse I-frame 4K/FHD où le PES vidéo est après le paquet #220 (> MAX_SCAN_PACKETS=192)
        det2 = TsFreezeDetector(freeze_seconds=3.0, low_bitrate_seconds=4.0, sample_interval=0.35)
        t = 200.0
        # Init avec un premier PTS
        self.assertEqual(det2.feed(_pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=90_000) + _ts_pkt(0x0100) * 210, now=t), "")
        for i in range(1, 20):
            t += 0.5
            # 240 paquets de payload I-frame AVANT le paquet PES vidéo suivant !
            big_chunk = _ts_pkt(0x0100) * 240 + _video_pes_pkt(pts=90_000 + i * 45_000) + _ts_pkt(0x0100) * 20
            self.assertEqual(det2.feed(big_chunk, now=t), "")

    def test_safe_defaults_grace_zero_and_freeze_20(self):
        cfg = Config(xtream_url="http://127.0.0.1:8080", username="u", password="p")
        self.assertEqual(cfg.live_grace_seconds, 0.0)
        self.assertEqual(cfg.failover_freeze_seconds, 20.0)


if __name__ == "__main__":
    unittest.main()

"""Tests v3.41.0 : garde-fous anti-gel MPEG-TS, HLS (inter-zapping & segments) et bascule manuelle 1 clic."""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from app import __version__
from app.alerts import AlertManager
from app.hls import HlsFreezeTracker
from app.server import Config, XtreamAPI, make_server, make_streams
from app.streams import StreamManager, TsFreezeDetector, VersionHealth
from app.web import make_web_server


# --------------------------------------------------------- générateurs MPEG-TS
def _ts_pkt(pid: int, payload: bytes = b"", *, pusi: bool = False) -> bytes:
    b1 = (0x40 if pusi else 0x00) | ((pid >> 8) & 0x1F)
    b2 = pid & 0xFF
    b3 = 0x10  # payload only, cc=0
    body = payload[:184].ljust(184, b"\xff")
    return bytes([0x47, b1, b2, b3]) + body


def _pat_pkt(pmt_pid: int = 0x1000) -> bytes:
    # pointer=0, table_id=0x00, sec_len=13, tsid=1, ver=0, sec=0, last=0, prog=1 -> pmt_pid, crc=0
    sec = bytes([
        0x00,  # pointer_field
        0x00, 0xB0, 0x0D,
        0x00, 0x01, 0xC1, 0x00, 0x00,
        0x00, 0x01, 0xE0 | ((pmt_pid >> 8) & 0x1F), pmt_pid & 0xFF,
        0x00, 0x00, 0x00, 0x00,
    ])
    return _ts_pkt(0x0000, sec, pusi=True)


def _pmt_pkt(pmt_pid: int = 0x1000, streams: list[tuple[int, int]] | None = None) -> bytes:
    streams = streams if streams is not None else [(0x1B, 0x0100), (0x0F, 0x0101)]
    es_bytes = b"".join(
        bytes([stype, 0xE0 | ((epid >> 8) & 0x1F), epid & 0xFF, 0xF0, 0x00])
        for stype, epid in streams
    )
    sec_len = 9 + len(es_bytes) + 4
    sec = bytes([
        0x00,  # pointer_field
        0x02, 0xB0 | ((sec_len >> 8) & 0x0F), sec_len & 0xFF,
        0x00, 0x01, 0xC1, 0x00, 0x00,
        0xE1, 0x00,  # PCR PID
        0xF0, 0x00,  # program_info_length = 0
    ]) + es_bytes + b"\x00\x00\x00\x00"
    return _ts_pkt(pmt_pid, sec, pusi=True)


def _encode_pts(pts: int) -> bytes:
    pts &= (1 << 33) - 1
    b0 = 0x21 | (((pts >> 30) & 0x07) << 1)
    b1 = (pts >> 22) & 0xFF
    b2 = 0x01 | (((pts >> 15) & 0x7F) << 1)
    b3 = (pts >> 7) & 0xFF
    b4 = 0x01 | ((pts & 0x7F) << 1)
    return bytes([b0, b1, b2, b3, b4])


def _video_pes_pkt(pid: int = 0x0100, pts: int = 90_000) -> bytes:
    pes = bytes([0x00, 0x00, 0x01, 0xE0, 0x00, 0x00, 0x80, 0x80, 0x05]) + _encode_pts(pts)
    return _ts_pkt(pid, pes, pusi=True)


def _audio_pkt(pid: int = 0x0101) -> bytes:
    return _ts_pkt(pid, b"\x00\x00\x01\xC0" + b"\xaa" * 100, pusi=True)


def _null_pkt() -> bytes:
    return _ts_pkt(0x1FFF, b"\xff" * 184, pusi=False)


class TsFreezeDetectorTests(unittest.TestCase):
    def test_healthy_h264_stream_never_triggers(self):
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        for i in range(40):
            # ~18 Ko toutes les 0,25 s = ~72 Ko/s, PTS qui avance normalement (+22 500 ticks / 0,25 s)
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=90_000 + i * 22_500) + _ts_pkt(0x0100) * 90 + _audio_pkt() * 5
            self.assertEqual(det.feed(chunk, now=t), "")
            t += 0.25
        self.assertIn(0x0100, det.video_pids)
        self.assertTrue(det.has_seen_pts)

    def test_audio_only_radio_low_bitrate_never_triggers(self):
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        # Radio AAC uniquement (stream_type 0x0F, aucun PID vidéo) à ~8 Ko/s
        for _ in range(30):
            chunk = _pat_pkt() + _pmt_pkt(streams=[(0x0F, 0x0101)]) + _audio_pkt() * 10
            self.assertEqual(det.feed(chunk, now=t), "")
            t += 0.5
        self.assertEqual(det.video_pids, set())

    def test_null_packet_flood_triggers_null(self):
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        reason = ""
        for _ in range(15):
            chunk = _pat_pkt() + _null_pkt() * 40
            reason = det.feed(chunk, now=t)
            if reason:
                break
            t += 0.5
        self.assertEqual(reason, "null")

    def test_missing_video_pid_triggers_no_video(self):
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        reason = ""
        # La PMT annonce H.264 sur PID 0x0100, mais seul l'audio (0x0101) arrive
        for _ in range(15):
            chunk = _pat_pkt() + _pmt_pkt(streams=[(0x1B, 0x0100), (0x0F, 0x0101)]) + _audio_pkt() * 120
            reason = det.feed(chunk, now=t)
            if reason:
                break
            t += 0.5
        self.assertEqual(reason, "no-video")

    def test_frozen_pts_and_looping_buffer_trigger_pts(self):
        # 1) PTS figé sur la même image alors que le débit reste élevé
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 100.0
        reason = ""
        for _ in range(15):
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=900_000) + _ts_pkt(0x0100) * 120
            reason = det.feed(chunk, now=t)
            if reason:
                break
            t += 0.4
        self.assertEqual(reason, "pts")

        # 2) Tampon figé qui tourne en boucle sur les 4 mêmes PTS
        det2 = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=3.0, sample_interval=0.0)
        t = 200.0
        reason2 = ""
        loop_pts = [180_000, 183_600, 187_200, 190_800]
        for i in range(25):
            pts = loop_pts[i % len(loop_pts)]
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=pts) + _ts_pkt(0x0100) * 120
            reason2 = det2.feed(chunk, now=t)
            if reason2:
                break
            t += 0.3
        self.assertEqual(reason2, "pts")

    def test_already_frozen_low_bitrate_video_triggers_without_warmup(self):
        det = TsFreezeDetector(freeze_seconds=2.0, low_bitrate_seconds=2.5, sample_interval=0.0)
        t = 100.0
        reason = ""
        # Seulement ~3 Ko/s dès la 1re seconde (PTS qui avance mais débit ridiculement bas pour de la vidéo)
        for i in range(25):
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=90_000 + i * 45_000) + _ts_pkt(0x0100) * 4
            reason = det.feed(chunk, now=t)
            if reason:
                break
            t += 0.5
        self.assertEqual(reason, "low-bitrate")


class HlsGuardrailsTests(unittest.TestCase):
    def test_freeze_tracker_persists_across_zaps_and_detects_bad_segments(self):
        tr = HlsFreezeTracker(min_freeze_seconds=10.0, max_freeze_seconds=20.0)
        frozen_m3u8 = "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:500\n#EXTINF:4.0,\nseg500.ts\n"
        sess1, sess2 = object(), object()
        # 1er passage (avant zapping)
        self.assertFalse(tr.check(sess1, "100", frozen_m3u8, now=100.0))
        # L'utilisateur zappe et revient 16 s plus tard (nouvelle session) : gel détecté aussitôt !
        self.assertTrue(tr.check(sess2, "100", frozen_m3u8, now=116.0))

        # 2 segments consécutifs en erreur → seg-fail
        self.assertEqual(tr.record_segment("200", "http://x/1.ts", ok=False, now=100.0), "")
        self.assertEqual(tr.record_segment("200", "http://x/2.ts", ok=False, now=104.0), "seg-fail")

        # 3 URLs différentes renvoyant exactement le même segment figé → seg-loop
        same = b"\x47" * 2048
        self.assertEqual(tr.record_segment("300", "http://x/10.ts", same, ok=True, now=100.0), "")
        self.assertEqual(tr.record_segment("300", "http://x/11.ts", same, ok=True, now=104.0), "")
        self.assertEqual(tr.record_segment("300", "http://x/12.ts", same, ok=True, now=108.0), "seg-loop")


class EndToEndFreezeAndManualSwitchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

        class MockFrozenXtream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if "player_api.php" in self.path:
                    if "get_live_categories" in self.path:
                        body = json.dumps([{"category_id": "1", "category_name": "TNT"}]).encode()
                    elif "get_live_streams" in self.path:
                        body = json.dumps([
                            {"stream_id": 100, "name": "FR: TF1 FHD", "category_id": "1", "num": 1},
                            {"stream_id": 101, "name": "FR: TF1 HD", "category_id": "1", "num": 2},
                        ]).encode()
                    else:
                        body = json.dumps({
                            "user_info": {"auth": 1, "status": "Active", "max_connections": "2"},
                            "server_info": {"url": "127.0.0.1", "port": str(self.server.server_port)},
                        }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.endswith("/100.ts"):
                    # TF1 FHD figée : envoie en continu des paquets MPEG-TS avec PTS bloqué (ne coupe jamais TCP !)
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp2t")
                    self.end_headers()
                    chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=500_000) + _ts_pkt(0x0100) * 120
                    try:
                        for _ in range(40):
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            time.sleep(0.15)
                    except OSError:
                        pass
                    return
                if self.path.endswith("/101.ts"):
                    # TF1 HD secours : flux sain avec PTS qui progresse
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp2t")
                    self.end_headers()
                    try:
                        for i in range(6):
                            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=90_000 + i * 22_500) + _ts_pkt(0x0100) * 80
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            time.sleep(0.05)
                    except OSError:
                        pass
                    return
                self.send_error(404)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockFrozenXtream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        self.up_url = f"http://127.0.0.1:{self.upstream.server_address[1]}"

        self.config = Config(
            xtream_url=self.up_url, username="u", password="p",
            port=0, web_port=0, data_dir=self.data_dir, enable_epg=False,
            failover_stall_seconds=5.0, failover_freeze_seconds=1.2,
            failover_mode="reconnect", live_grace_seconds=0.0,
        )
        self.api = XtreamAPI(self.config)
        self.streams = make_streams(self.config, self.api)
        self.proxy = make_server(self.config, host="127.0.0.1", port=0, api=self.api, streams=self.streams)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.proxy_base = f"http://127.0.0.1:{self.proxy.server_address[1]}"

        self.web = make_web_server(self.config, self.api, self.proxy.RequestHandlerClass.store,
                                   host="127.0.0.1", port=0, streams=self.streams)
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

    def test_frozen_mpegts_auto_failover_quarantines_and_switches(self):
        # 1re lecture : 100 est figée (PTS bloqué) -> détectée en ~1,2 s, connexion coupée, 100 mise en quarantaine
        t0 = time.monotonic()
        with urlopen(f"{self.proxy_base}/stream/100.ts?alt=101", timeout=10) as r:
            body1 = r.read()
        elapsed = time.monotonic() - t0
        self.assertGreater(len(body1), 0)
        self.assertLess(elapsed, 4.5, "Le gel MPEG-TS doit couper bien avant la fin du flux figé (6 s)")
        # 100 est immédiatement en quarantaine dans VersionHealth
        self.assertGreater(self.streams.health.quarantined_seconds("100"), 1000)
        # Reconnexion suivante (même sans adaptive_failover=1 !) : 101 (secours) est servie directement !
        with urlopen(f"{self.proxy_base}/stream/100.ts?alt=101", timeout=10) as r:
            body2 = r.read()
        # Le PTS de 101 commence à 90_000 (différent du PTS figé 500_000 de 100)
        self.assertIn(_encode_pts(90_000), body2)
        self.assertNotIn(_encode_pts(500_000), body2)

    def test_manual_switch_api_and_telegram_command_quarantine_without_cooldown(self):
        # 1) API Web POST /api/streams/<id>/switch
        sess = self.streams.acquire(kind="live", item_id="100", client="192.168.1.50",
                                    label="FR: TF1 FHD", device="TV Maman")
        sess.active_sid = "100"
        sess.has_backups = True
        req = Request(
            f"{self.web_base}/api/streams/{sess.id}/switch",
            data=b"{}", method="POST",
            headers={
                "Origin": self.web_base,
                "Content-Type": "application/json",
                "X-Requested-With": "XtreamM3ULocal",
            },
        )
        with urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
            payload = json.loads(r.read().decode("utf-8"))
        self.assertTrue(payload["switched"])
        self.assertEqual(payload["bad_sid"], "100")
        self.assertTrue(sess.cancelled.is_set())
        # Aucun cooldown : la TV peut se reconnecter dans la seconde !
        self.assertFalse(self.streams.in_cooldown("192.168.1.50", "TV Maman", "live", "100"))
        # Source 100 en quarantaine manuelle (2 h) et persistée sur disque
        self.assertTrue(self.streams.health.is_manual("100"))
        self.assertGreater(self.streams.health.quarantined_seconds("100"), 7000)
        # Même rechargée depuis /data/health.json, la quarantaine manuelle est conservée
        reloaded = VersionHealth(self.data_dir / "health.json")
        self.assertTrue(reloaded.is_manual("100"))

        # 2) Commande Telegram /bascule et bouton inline switch:<id> sur /statut
        self.streams.health.reset()
        sess2 = self.streams.acquire(kind="live", item_id="100", client="192.168.1.51",
                                     label="FR: TF1 FHD", device="TV Maman")
        sess2.active_sid = "100"
        mgr = AlertManager(str(self.data_dir))
        txt, markup = mgr.handle_command_rich("/statut", api=self.api, streams=self.streams)
        self.assertIn("TV Maman", txt)
        flat_cb = [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]
        self.assertIn(f"switch:{sess2.id}", flat_cb)

        # Clic sur le bouton inline switch:<id>
        toast, new_txt, _ = mgr.handle_callback(f"switch:{sess2.id}", api=self.api, streams=self.streams)
        self.assertIn("quarantaine", toast)
        self.assertTrue(sess2.cancelled.is_set())
        self.assertTrue(self.streams.health.is_manual("100"))

        # /bascule par nom de chaîne
        self.streams.health.reset()
        sess3 = self.streams.acquire(kind="live", item_id="100", client="192.168.1.52",
                                     label="FR: TF1 FHD", device="Salon")
        sess3.active_sid = "100"
        reply, _ = mgr.handle_command_rich("/bascule TF1", api=self.api, streams=self.streams)
        self.assertIn("quarantaine", reply)
        self.assertTrue(sess3.cancelled.is_set())
        self.assertTrue(self.streams.health.is_manual("100"))

    def test_version_js_syntax_and_csp(self):
        self.assertGreaterEqual(tuple(map(int, __version__.split("."))), (3, 41, 0))
        js_path = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"
        res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()

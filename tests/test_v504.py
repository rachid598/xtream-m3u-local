"""Régressions 5.0.4. Uniquement des appareils et des flux fictifs locaux."""
import json
import shutil
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from app.hls import HlsFreezeTracker
from app.signalwatch import Drift, Signal
from app.streams import StreamManager
from app.telemetry import Monitor
from app.veille import Halt, Watch, parse_list
from .helpers import StackTestCase


class Observation(unittest.TestCase):
    def setUp(self):
        self.manager = StreamManager(lambda _: 1)
        self.s = self.manager.acquire(kind="hls", item_id="42", client="tv", virtual=True)
        self.s.confirm_source("42")
        self.tracker = HlsFreezeTracker()

    def check(self, now, seq=77):
        text = f"#EXTM3U\n#EXT-X-TARGETDURATION:11\n#EXT-X-MEDIA-SEQUENCE:{seq}\ns.ts?token={now}"
        return self.tracker.check(self.s, "42", text, now=now)

    def test_trace_11_seconds(self):
        self.assertFalse(self.check(10))
        self.s.segment_sent("42", now=11.777)
        for t in (18.626, 22.869, 27.045):
            self.assertFalse(self.check(t))
        self.assertTrue(self.check(31.338))

    def test_pause_fresh_fragment_and_burst(self):
        self.check(10)
        self.s.segment_sent("42", now=11)
        for t in (13, 17, 18, 19, 20, 23):
            self.assertFalse(self.check(t))
        self.s.segment_sent("42", now=24)
        self.assertFalse(self.check(32))
        self.assertFalse(self.check(38, 78))
        for t in (46, 46.1, 46.2, 46.3, 54):
            self.assertFalse(self.check(t, 78))
        self.assertFalse(self.check(74, 78))

    def test_unchanged_no_media_no_fast_switch(self):
        for t in (1, 8, 15, 21, 29):
            self.assertFalse(self.check(t))
        self.assertTrue(self.check(40))

    def test_timing_noise_drift_and_reset(self):
        clock = Drift()
        for i in range(120):
            clock.add(i/2, i/2 + (-.21 if i%2 else .01))
        self.assertFalse(clock.warning)
        for i in range(120, 200):
            clock.add(i/2, i/2 + .4)
        self.assertTrue(clock.warning)
        clock.add(0, 0)
        self.assertIsNone(clock.delta)
        self.assertFalse(clock.warning)

    def test_signals_never_override_rights(self):
        self.s.analysis_enabled = True
        self.s.confirm_source("43")
        s = self.s.signal
        for line in (b"freeze_start: 3", b"freeze_duration: 4.52", b"silence_start: 0",
                     b"silence_duration: 0.60", b"Packet corrupt"):
            s.parse(line)
        self.assertEqual((s.longest, s.max_silence, s.errors), (4520, 600, 1))
        self.assertFalse(self.s._hls_force_switch)
        self.assertFalse(s.verified)
        self.s.confirm_source("44")
        self.assertTrue(s.stop.is_set())
        self.assertEqual(self.s.signal.freezes, 0)

    def test_decoded_requires_both_recent_tracks(self):
        events = []
        signal = Signal(lambda name, ms: events.append(name))
        with patch("app.signalwatch.time.monotonic", return_value=100) as now:
            for _ in range(4):
                signal.parse(b"[Parsed_showinfo_1 @ test] n: 1 pts:1 pts_time:0.1 ")
                signal.parse(b"[Parsed_ashowinfo_1 @ test] n:1 pts:1 pts_time:0.1 ")
            self.assertTrue(signal.snapshot()["av"])
            now.return_value = 119
            signal.parse(b"[Parsed_showinfo_1 @ test] n: 2 pts:2 pts_time:0.2 ")
            self.assertFalse(signal.snapshot()["av"])
            signal.parse(b"[Parsed_ashowinfo_1 @ test] n:2 pts:2 pts_time:0.2 ")
            self.assertTrue(signal.snapshot()["av"])
            self.assertEqual(events, ["decoded"])

    def test_stagger(self):
        clients = [SimpleNamespace(_account_expires=0, account_sample={}) for _ in range(5)]
        m = Monitor(SimpleNamespace(indices=range(1, 6), apis=clients), self.manager, None)
        launches = []
        def measure(i, api):
            launches.append(i)
            api._account_expires = 200
        m.measure = measure
        for now in range(100, 117):
            with patch("app.telemetry.time.monotonic", return_value=now), \
                    patch("app.telemetry.runtime_metrics", return_value={}):
                m.tick()
                for w in m.workers.values():
                    w.join()
            self.assertEqual(len(launches), (now-100)//4+1)
        self.assertEqual(launches, [1,2,3,4,5])

    def test_hls_links_sanitized(self):
        s = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:5\n/hls/s/abcdefghijklmnopqrst.ts?token=hidden"
        self.assertEqual(parse_list(s)[1], [(5, "/hls/s/abcdefghijklmnopqrst.ts")])
        for bad in (s.replace("/hls/", "https://example.invalid/hls/"), s.replace("/hls/", "/other/"),
                    s.replace("#EXTM3U", "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128"), s+"\n#EXT-X-ENDLIST"):
            with self.assertRaises(Halt):
                parse_list(bad)


class SilentWeb(StackTestCase):
    def setUp(self):
        super().setUp()
        self.stack.store.save(dict(name="alpha", slug="alpha", provider="1", included_stream_ids=["42"]))
        self.d = self.stack.devices.create("local", playlist="alpha")
        self.m = self.stack.streams
        self.handler = self.stack.proxy.RequestHandlerClass
        self.watch = self.m.watch = Watch(self.m, self.stack.devices, self.handler.emulator,
                                         self.stack.proxy.server_port)
        self.m.monitor = SimpleNamespace(snapshot=lambda: {"1":dict(checked_at=time.time(), stale=False,
                                                                     used=0, capacity=1)})
        self.url = self.stack.web_base + "/api/veille"
        self.start = dict(action="start", sid="42", device=self.d["id"], minutes=5)
        self.addCleanup(self.watch.close)

    def tearDown(self):
        self.watch.close()
        super().tearDown()

    def test_rights_and_inputs(self):
        with patch("app.veille.FFMPEG", "test"):
            results = json.loads(self.get(self.url+"?device="+self.d["id"])[1])
            self.assertIn("42", [x["id"] for x in results["channels"]])
            self.assertNotIn(self.d["password"], str(results))
            for invalid in [dict(sid="999"), dict(sid="42,998"), dict(device="missing"), dict(minutes=7)]:
                self.assertEqual(self.send(self.url, "POST", {**self.start, **invalid})[0], 409)
            self.assertEqual(self.send(self.url, "POST", self.start, headers={})[0], 403)
            self.assertFalse(self.m.list())
            s = self.m.acquire(kind="live", item_id="42", client="tv")
            self.assertEqual(self.send(self.url, "POST", self.start)[0], 409)
            self.assertFalse(s.cancelled.is_set())

    def test_busy_and_stop_wait(self):
        with patch("app.veille.FFMPEG", "test"):
            self.m.monitor.snapshot = lambda: {"1": dict(checked_at=time.time(), stale=False, used=1, capacity=1)}
            self.watch.start(self.d["id"], "42", 5)
            self.watch.thread.join(3)
            self.assertIn("complet", self.watch.status()["status"])
            self.m.monitor.snapshot = lambda: {}
            self.watch.start(self.d["id"], "42", 5)
            self.assertEqual(self.send(self.url, "POST", {"action":"stop"})[0], 200)
            self.watch.thread.join(3)
            self.assertFalse(self.watch.status()["running"])
            self.assertFalse(self.m.list())

    @unittest.skipUnless(shutil.which("ffmpeg"), "test de décodage avec FFmpeg")
    def test_real_decode_then_tv_priority(self):
        body = subprocess.check_output(["ffmpeg","-v","error","-nostdin","-f","lavfi","-i",
            "testsrc2=size=480x270:rate=25:duration=5,tpad=stop_mode=clone:stop_duration=5",
            "-f","lavfi","-i","sine=frequency=700:duration=10,volume=enable='between(t,2,2.7)':volume=0",
            "-threads","1","-c:v","mpeg2video","-q:v","2","-bf","0","-c:a","mp2","-f","mpegts","-"], timeout=20)
        class Media(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        srv = ThreadingHTTPServer(("127.0.0.1",0), Media)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        manifest = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:5\n#EXT-X-TARGETDURATION:8\n#EXTINF:8,\ns.ts\n"
        self.m.analysis_enabled = True
        with patch.object(self.handler, "_fetch_hls_manifest", return_value=(manifest,
                         f"http://127.0.0.1:{srv.server_port}/master.m3u8")):
            self.assertEqual(self.send(self.url, "POST", self.start)[0], 200)
            for _ in range(140):
                if self.watch.status().get("stills") or not self.watch.status()["running"]:
                    break
                time.sleep(.05)
            result = self.watch.status(True)
            self.assertTrue(result["running"], result)
            self.assertEqual(result["segments"], 1, result)
            self.assertTrue(result["analysis"]["av"], result)
            self.assertGreaterEqual(result["silences"], 1, result)
            self.assertGreaterEqual(result["stills"], 1, result)
            self.assertNotIn(self.d["password"], str(result))
            self.assertFalse(self.m.try_join_hls("42",client="tv",device="local",
                             playback_scope=self.m.watching().playback_scope))
            s = self.m.acquire(kind="live", item_id="42", client="tv")
            self.watch.thread.join(2)
            self.assertFalse(self.watch.status()["running"])
            self.assertFalse(s.cancelled.is_set())
            self.assertEqual([x["id"] for x in self.m.list()], [s.id])

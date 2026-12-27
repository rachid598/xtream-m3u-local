"""Détection des incidents audio/vidéo sur le temps du programme, sans données réelles."""
import shutil
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen

from app.signalwatch import Signal
from app.streams import StreamManager
from .helpers import StackTestCase
from . import test_v501 as ts


def frame(signal, t, audio=False):
    name = "ashowinfo" if audio else "showinfo"
    signal.parse(f"[Parsed_{name}_1 @ test] n: 9 pts:1 pts_time:{t:.2f} duration:1".encode())


def play(signal, video=(), audio=(), duration=10, offset=0):
    """Les filtres FFmpeg annoncent leurs débuts à deux seuils différents."""
    for tick in range(round(10 * duration)):
        t = tick / 10 + offset
        for a, b in video:
            if t == a + 2:
                signal.parse(f"lavfi.freezedetect.freeze_start: {a}".encode())
            if t == b:
                signal.parse(f"lavfi.freezedetect.freeze_duration: {b-a}".encode())
        for a, b in audio:
            if round(t-a, 2) == .3:
                signal.parse(f"silence_start: {a}".encode())
            if t == b:
                signal.parse(f"silence_end: {b} | silence_duration: {b-a}".encode())
        frame(signal, t)
        frame(signal, t, True)


def inject(signal):
    play(signal, [(1, 8)], [(2, 9)])


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.s = Signal(lambda k, ms: self.events.append((k, ms)))

    def test_long_overlap_while_both_are_still_active(self):
        play(self.s, [(1, 15)], [(2, 16)], 7)
        self.assertIsNone(self.s.take_alert())
        play(self.s, duration=5, offset=7)
        self.assertTrue(self.s.fixed and self.s.quiet)
        self.assertEqual(self.s.take_alert(), "av-freeze")
        self.assertIsNone(self.s.take_alert())
        self.assertEqual(self.s.snapshot()["combined"], 1)
        self.assertIn(("av-freeze", 5000), self.events)

    def test_short_overlaps_with_delayed_video_detection(self):
        play(self.s, [(1, 4), (12, 15)], [(1, 2.2), (12, 13.2)], 17)
        self.assertEqual(self.s.take_alert(), "av-repeat")
        self.assertEqual(self.s.incidents, 1)

    def test_limit_is_measured_from_the_two_media_starts(self):
        play(self.s, [(1, 4), (31, 34)], [(1, 3), (31, 33)], 36)
        self.assertEqual(self.s.take_alert(), "av-repeat")
        self.assertEqual(self.s.incidents, 1)

    def test_no_false_positive(self):
        for v, a in (
            ([(1, 10)], []), ([], [(1, 10)]),
            ([(1, 4), (8, 11)], [(4, 8), (11, 16)]),
            ([(1, 4), (7, 10)], [(1, 10)]),
            ([(1, 12)], [(1, 3), (6, 8)]),
            ([(1, 4), (7, 10)], [(1, 1.6), (7, 7.8)]),
            ([(1, 4), (35, 38)], [(1, 3), (35, 37)]),
        ):
            with self.subTest(v=v, a=a):
                signal = Signal(lambda *_: None)
                play(signal, v, a, 40)
                self.assertIsNone(signal.take_alert())
                self.assertEqual(signal.incidents, 0)

    def test_reset_on_pts_gap_and_no_cross_source_matching(self):
        play(self.s, [(1, 4)], [(1, 3)])
        play(self.s, [(20, 23)], [(20, 22)], offset=20)
        self.assertIsNone(self.s.take_alert())
        frame(self.s, 0)
        play(self.s, [(2, 5)], [(2, 4)])
        self.assertIsNone(self.s.take_alert())

    def test_one_track_must_not_advance_the_other(self):
        play(self.s, [(1, 15)], [(2, 16)], 5)
        for t in range(5, 14):
            frame(self.s, t)
        self.assertIsNone(self.s.take_alert())

    def test_old_or_closed_alert_not_reused(self):
        inject(self.s)
        with patch("app.signalwatch.time.monotonic", return_value=time.monotonic()+25):
            self.assertIsNone(self.s.take_alert())
        another = Signal(lambda *_: None)
        inject(another)
        another.close()
        self.assertIsNone(another.take_alert())

    def test_cooldown_does_not_quarantine_other_users(self):
        manager = StreamManager(lambda _: 4)
        manager.analysis_enabled = True
        s = manager.acquire(kind="live", item_id="1", client="tv")
        s.set_versions(["1", "2"])
        s.confirm_source("1")
        inject(s.signal)
        self.assertTrue(s.check_combined("1", lambda *_: "2"))
        s.confirm_source("2")
        inject(s.signal)
        self.assertFalse(s.check_combined("2", lambda *_: "1"))
        self.assertFalse(s.combined_target)
        self.assertFalse(manager.health.quarantined_seconds("1"))

    def test_permission_lookup_race_and_failed_choice(self):
        for result in ("", "1", "not-in-plan", "cancel"):
            m = StreamManager(lambda _: 4)
            m.analysis_enabled = True
            s = m.acquire(kind="live", item_id="1", client="tv")
            s.set_versions(["1", "2"])
            s.confirm_source("1")
            inject(s.signal)
            def choose(*_):
                if result == "cancel":
                    s.cancel()
                    return "2"
                return result
            self.assertFalse(s.check_combined("1", choose))
            self.assertFalse(s.combined_target)
            self.assertFalse(s.switches)


class LiveHls(StackTestCase):
    def setUp(self):
        super().setUp()
        self.m = self.stack.streams
        self.m.analysis_enabled = True
        self.handler = self.stack.proxy.RequestHandlerClass
        self.stack.store.save(dict(name="alpha", slug="alpha", provider="1", included_stream_ids=["42"]))
        self.d = self.stack.devices.create("local", playlist="alpha")
        self.route = self.stack.proxy_base + "/hls/42,999.m3u8?token=" + self.d["password"]
        self.allowed = ["42", "43", "200000000044"]
        self.seen = []
        self.revoke = False
        self.media = "http://example.invalid/list.m3u8"
        self.master = False
        self.enterContext(patch.object(self.handler.emulator, "stream_plan",
                                       side_effect=lambda *a, **k: (self.allowed.copy(), True)))
        self.enterContext(patch.object(self.handler, "_fetch_hls_manifest", side_effect=self.manifest))
        self.enterContext(patch.object(self.stack.api, "provider_of",
                                       side_effect=lambda sid: "2" if sid == "200000000044" else "1"))

    def manifest(self, url, **_):
        self.seen.append(url.rsplit("/", 1)[-1])
        if self.revoke and "/200000000044.m3u8" in url:
            self.allowed.remove("200000000044")
        if self.master and "/42.m3u8" in url:
            return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=400000\nlow.m3u8\n", self.media
        return b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:4\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\ns.ts\n", self.media

    def begin(self):
        code, manifest, _ = self.get(self.route)
        self.assertEqual(code, 200)
        s, = self.m._sessions.values()
        self.assertEqual(s.served_sid, "42")
        self.assertNotIn("999", s.versions)
        return s, manifest.decode()

    def test_new_provider_and_no_global_penalty(self):
        s, _ = self.begin()
        inject(s.signal)
        self.assertIn(b"#EXT-X-DISCONTINUITY", self.get(self.route)[1])
        self.assertEqual((s.served_sid, s.provider, s.switches), ("200000000044", "2", 1))
        self.assertEqual(s.reason, "av-freeze")
        self.assertFalse(s.signal.verified)
        self.assertFalse(self.m.health.quarantined_seconds("42"))
        self.get(self.route)
        self.assertEqual(s.switches, 1)

    def test_current_version_kept_if_full_or_reserved(self):
        self.allowed.remove("43")
        s, _ = self.begin()
        self.m._limit_for = lambda _: 1
        other = self.m.acquire(kind="live", item_id="200000000099", client="elsewhere", provider="2")
        inject(s.signal)
        self.assertEqual(self.get(self.route)[0], 200)
        self.assertFalse(other.cancelled.is_set())
        self.m.release(other)
        self.m._reservation_for = lambda provider: ("other-profile", 1) if provider == "2" else None
        s.combined_until = 0
        play(s.signal, [(12, 20)], [(12, 20)], 10, offset=10)
        self.assertEqual(self.get(self.route)[0], 200)
        self.assertEqual((s.provider, s.switches), ("1", 0))
        self.assertFalse(any("200000000044" in item or "999" in item for item in self.seen))

    def test_revoke_during_open_and_quarantined_alternative(self):
        self.m.health.quarantine("43", manual=True)
        s, _ = self.begin()
        self.revoke = True
        inject(s.signal)
        self.assertEqual(self.get(self.route)[0], 200)
        self.assertNotIn("200000000044", self.allowed)
        self.assertEqual((s.served_sid, s.provider, s.switches), ("42", "1", 0))
        self.assertNotIn("43.m3u8", self.seen)
        self.assertFalse(s.combined_target)

    def test_variant_and_repeat(self):
        self.master = True
        s, master = self.begin()
        variant = next(l for l in master.splitlines() if l.startswith("/hls/v/"))
        play(s.signal, [(1, 4), (6, 9)], [(1, 3), (6, 8)])
        self.assertIn(b"#EXT-X-DISCONTINUITY", self.get(self.stack.proxy_base + variant)[1])
        self.assertEqual((s.provider, s.switches, s.reason), ("2", 1, "av-repeat"))
        self.assertFalse(self.m.health.quarantined_seconds("42"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg nécessaire")
    def test_real_decode_then_authorised_backup(self):
        body = subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
            "testsrc2=size=480x270:rate=25:duration=5,tpad=stop_mode=clone:stop_duration=8",
            "-f", "lavfi", "-i", "sine=frequency=700:duration=13,volume=enable='between(t,5,12.5)':volume=0",
            "-threads", "1", "-c:v", "mpeg2video", "-q:v", "2", "-bf", "0", "-c:a", "mp2",
            "-f", "mpegts", "-"], timeout=20)
        class Media(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Media)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.media = f"http://127.0.0.1:{srv.server_port}/master.m3u8"
        s, text = self.begin()
        seg = next(line for line in text.splitlines() if line.startswith("/hls/s/"))
        self.assertEqual(self.get(self.stack.proxy_base + seg)[0], 200)
        until = time.monotonic()+6
        while not s.signal.incidents and time.monotonic() < until:
            time.sleep(.025)
        self.assertTrue(s.signal.verified)
        self.assertEqual(s.signal.incidents, 1)
        self.assertEqual(self.get(self.route)[0], 200)
        self.assertEqual((s.provider, s.switches, s.reason), ("2", 1, "av-freeze"))
        self.assertFalse(s.signal.verified)


class LiveTS(StackTestCase):
    overrides = dict(failover_stall_seconds=1.0, failover_mode="reconnect", max_connections=9)

    @classmethod
    def setUpClass(cls):
        cls.provider = ThreadingHTTPServer(("127.0.0.1", 0), ts.TestSource)
        cls.provider_url = f"http://127.0.0.1:{cls.provider.server_port}"
        threading.Thread(target=cls.provider.serve_forever, daemon=True).start()

    def test_shared_and_direct_ts(self):
        for shared in (True, False):
            with self.subTest(shared=shared):
                ts.TestSource.opened, ts.TestSource.refuse, ts.TestSource.started = [], 0, time.monotonic()
                stack = self.make_stack(**self.overrides, share_streams=shared)
                stack.streams.analysis_enabled = True
                def simulate(signal, block):
                    if not signal.incidents:
                        inject(signal)
                path = stack.proxy_base + "/stream/77.ts?alt=4"
                headers = {} if shared else {"Range": "bytes=188-"}
                with patch.object(Signal, "feed", simulate):
                    with urlopen(Request(path, headers=headers), timeout=7) as reader:
                        deadline = time.monotonic()+4
                        while reader.read1(65536) and time.monotonic() < deadline:
                            if not shared:
                                continue
                            session = next(iter(stack.streams._sessions.values()))
                            if session.switches:
                                break
                    if shared:
                        self.assertEqual((session.reason, session.served_sid), ("av-freeze", "4"))
                    else:
                        self.assertEqual(stack.proxy.RequestHandlerClass.failover_memory["77"]["sid"], "4")
                    self.assertFalse(stack.streams.health.quarantined_seconds("77"))

"""Relais des gros fragments et décision de secours HLS, sans fournisseur réel."""
from __future__ import annotations

import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.hls import MAX_CACHED_SEGMENT_BYTES, UpstreamPool
from app.hlsvideo import GapHistory, SegmentVideo
from .helpers import StackTestCase
from .test_v501 import looped, signal


def probe(data, step=65536):
    video = SegmentVideo()
    for i in range(0, len(data), step):
        video.feed(data[i:i + step], 10)
    return video


class ClockTests(unittest.TestCase):
    def test_media_clock_not_network_timing(self):
        for size in (173, 1019, 65536):
            tracker = GapHistory()
            for n in range(2):
                video = probe(signal((26,), base=90000 + 100 * n * 3600, frames=100), size)
                self.assertEqual(tracker.observe(video, 10 + n * 2),
                                 ([600], "video-gaps" if n == 1 else ""))
                self.assertEqual(tracker.observe(video, 10 + n * 2), ([], ""))

    def test_half_second_clock_jumps_and_wrap(self):
        video = probe(signal((35, 90, 150), base=(1 << 33) - 200000, frames=200))
        self.assertEqual(GapHistory().observe(video, 1), ([600]*2, "video-gaps"))
        for step in (470, 500):
            from app.raccord import _write_stamp, payload, stamp
            from .test_v420 import VIDEO
            data = bytearray(signal(frames=180))
            n = 0
            for i in range(0, len(data), 188):
                if ((data[i+1] & 31) << 8 | data[i+2]) != VIDEO or not data[i+1] & 64:
                    continue
                _write_stamp(data, payload(data, i)+9, stamp(data, i)+(n//50)*(step-40)*90)
                n += 1
            result = GapHistory().observe(probe(bytes(data)), 1)
            self.assertEqual(result, ([], "") if step < 480 else ([500]*2, "video-gaps"))

    def test_isolated_gap_then_three_in_ninety_seconds(self):
        tracker = GapHistory()
        for n in range(16):
            v = probe(signal((26,) if n % 6 == 0 else (), base=90000 + 360000 * n, frames=100))
            self.assertEqual(tracker.observe(v, n * 4)[1], "video-gaps" if n == 12 else "")

    def test_retries_discontinuities_and_expired_series(self):
        for bases, times in (((1, 1, 1), (0, 5, 6)), ((1, 2, 3), (0, 25, 100)),
                             ((1, 4, 8), (0, 1, 2)), ((3, 2, 1), (0, 1, 2))):
            tracker = GapHistory()
            for start, now in zip(bases, times):
                v = probe(signal((24,), base=90000 + 360000 * start, frames=100))
                self.assertFalse(tracker.observe(v, now)[1])

    def test_steady_scene_foreign_format_and_loop(self):
        for data in (looped(1), signal(), b"fragment mp4" * 1000, b"\x47" * 4096):
            self.assertEqual(GapHistory().observe(probe(data), 1), ([], ""))
        self.assertEqual(GapHistory().observe(probe(looped(50)), 1)[1], "video-loop")


class DeliveryTests(StackTestCase):
    def origin(self, body, *, length=True, overrun=0):
        hits = []
        class Segment(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                if length:
                    self.send_header("Content-Length", str(len(body) + overrun))
                self.end_headers()
                self.wfile.write(body)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Segment)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}/seg.ts", hits

    def session(self):
        manager = self.stack.streams
        s = manager.acquire(kind="hls", item_id="42", client="tv", provider="1", virtual=True)
        s.set_versions(["42", "43"])
        s._hls_active_sid = "42"
        s._hls_fallback_ids = s.versions
        s.confirm_source("42")
        return s

    def fragment(self, s, url):
        reg = self.stack.proxy.RequestHandlerClass.hls
        return self.stack.proxy_base + "/hls/s/" + reg.register(url, "s", s, "42") + ".ts"

    def test_single_request_large_known_and_unknown_no_cache(self):
        # Début de flux valide, puis paquets nuls au-delà du cache.
        data = signal((32, 90, 140), frames=200) + (b"\x47\x1f\xff\x10" + b"\xff"*184)*46000
        self.assertGreater(len(data), MAX_CACHED_SEGMENT_BYTES)
        for length in (True, False):
            s = self.session()
            url, hits = self.origin(data, length=length)
            path = self.fragment(s, url)
            self.assertEqual(self.get(path)[:2], (200, data))
            for _ in range(100):
                if s.segment_at:
                    break
                time.sleep(.01)
            self.assertTrue(s.segment_at)
            self.assertEqual(s._hls_force_switch, "42")
            self.assertEqual(s.reason, "video-gaps")
            self.assertIsNone(self.stack.proxy.RequestHandlerClass.hls.cache.get("s:" + url))
            self.assertEqual(hits, ["/seg.ts"])
            self.stack.streams.release(s)

    def test_short_transfer_not_confirmed(self):
        s = self.session()
        url, hits = self.origin(b"x"*90000, overrun=9000000)
        from http.client import IncompleteRead
        with self.assertRaises(IncompleteRead):
            self.get(self.fragment(s, url))
        self.assertFalse(s.segment_at)
        self.assertEqual(len(hits), 1)

    def test_exact_limit_keeps_cache_and_manifest_limit(self):
        data = b"x"*MAX_CACHED_SEGMENT_BYTES
        s = self.session()
        url, hits = self.origin(data)
        path = self.fragment(s, url)
        for _ in range(2):
            self.assertEqual(self.get(path)[:2], (200, data))
        self.assertEqual(len(hits), 1)
        with self.assertRaises(ValueError):
            UpstreamPool().fetch(url, max_bytes=len(data)-1)

    def test_old_source_and_no_other_eligible(self):
        s = self.session()
        v = probe(signal((27, 85, 145)))
        s.observe_hls("44", v, "", None)
        self.assertEqual(s._hls_force_switch, "")
        s._hls_fallback_ids = ["42"]
        s.observe_hls("42", v, "", None)
        self.assertEqual(s._hls_force_switch, "")
        self.assertTrue(s.as_dict()["no_backup"])

    def test_repeated_gaps_change_source_once_and_stay_there(self):
        handler = self.stack.proxy.RequestHandlerClass
        source, hits = self.origin(signal((40, 91, 158), frames=220))
        def manifest(url, **kw):
            return b"#EXTM3U\n#EXTINF:8,\nseg.ts\n", source
        with patch.object(handler, "_fetch_hls_manifest", side_effect=manifest):
            path = self.stack.proxy_base + "/hls/42,43.m3u8"
            first = self.get(path)[1].decode()
            seg = next(line for line in first.splitlines() if line.startswith("/hls/s/"))
            self.assertEqual(self.get(self.stack.proxy_base + seg)[0], 200)
            for _ in range(100):
                if self.stack.streams.list()[0]["playback"]["reason"]:
                    break
                time.sleep(.01)
            self.assertEqual(self.stack.streams.list()[0]["switches"], 0)
            changed = self.get(path)[1].decode()
            self.assertIn("#EXT-X-DISCONTINUITY", changed)
            self.assertEqual(self.get(self.stack.proxy_base + seg)[0], 409)
            self.assertNotIn("#EXT-X-DISCONTINUITY", self.get(path)[1].decode())
            record, = self.stack.streams.list()
            self.assertEqual((record["active_sid"], record["switches"]), ("43", 1))
            self.assertEqual(hits, ["/seg.ts"])
            self.assertEqual(record["playback"]["reason"], "video-gaps")

    def test_plan_rechecked_and_full_subscription_not_taken(self):
        handler = self.stack.proxy.RequestHandlerClass
        manager = self.stack.streams
        self.stack.store.save(dict(name="alpha", slug="alpha", provider="1", included_stream_ids=["42"]))
        dev = self.stack.devices.create("local", playlist="alpha")
        path = self.stack.proxy_base + "/hls/42,999.m3u8?token=" + dev["password"]
        text = b"#EXTM3U\n#EXTINF:9,\nseg.ts\n"
        seen = []
        permitted = ["42", "43"]
        def manifest(url, **kw):
            seen.append(url)
            if "/43.m3u8" in url:
                permitted.remove("43")
            return text, "http://example.invalid/list.m3u8"
        with patch.object(handler.emulator, "stream_plan", side_effect=lambda *a, **k: (permitted.copy(), True)), \
                patch.object(handler, "_fetch_hls_manifest", side_effect=manifest), \
                patch.object(self.stack.api, "provider_of", side_effect=lambda sid: "2" if sid == "43" else "1"):
            self.assertEqual(self.get(path)[0], 200)
            session = next(iter(manager._sessions.values()))
            session._hls_force_switch = "42"
            with patch.object(manager, "move", return_value=False):
                self.assertEqual(self.get(path)[0], 200)
            self.assertTrue(all("/42.m3u8" in url for url in seen))
            session._hls_force_switch = "42"
            self.assertEqual(self.get(path)[0], 200)
            self.assertEqual(permitted, ["42"])
            self.assertFalse(any("/999.m3u8" in url for url in seen))
            self.assertEqual((session.served_sid, session.provider, session.switches), ("42", "1", 0))

    def test_scoped_switch_favours_other_provider_and_confirms_delivery(self):
        handler = self.stack.proxy.RequestHandlerClass
        self.stack.store.save(dict(name="beta", slug="beta", provider="1", included_stream_ids=["42"]))
        dev = self.stack.devices.create("test", playlist="beta")
        route = self.stack.proxy_base + "/hls/42,999.m3u8?token=" + dev["password"]
        allowed = ["42", "43", "200000000044"]
        source, hits = self.origin(signal(frames=80))
        def manifest(url, **kw):
            return b"#EXTM3U\n#EXTINF:4,\nseg.ts\n", source
        with patch.object(handler.emulator, "stream_plan", side_effect=lambda *a, **k: (allowed.copy(), True)), \
                patch.object(handler, "_fetch_hls_manifest", side_effect=manifest), \
                patch.object(self.stack.api, "provider_of", side_effect=lambda sid: "2" if sid==allowed[2] else "1"):
            self.assertEqual(self.get(route)[0], 200)
            session = next(iter(self.stack.streams._sessions.values()))
            session.observe_hls("42", probe(signal((36, 90))), "", None)
            status, body, _ = self.get(route)
            self.assertEqual(status, 200)
            self.assertEqual((session.provider, session.served_sid, session.switches), ("2", allowed[2], 1))
            self.assertFalse(session.segment_at)
            path = next(x for x in body.decode().splitlines() if x.startswith("/hls/s/"))
            self.assertEqual(self.get(self.stack.proxy_base + path)[0], 200)
            for _ in range(100):
                if session.segment_at:
                    break
                time.sleep(.01)
            self.assertTrue(session.segment_at)
            self.assertEqual(hits, ["/seg.ts"])
            self.assertEqual(self.get(route)[0], 200)
            self.assertEqual((session.provider, session.served_sid, session.switches), ("2", allowed[2], 1))

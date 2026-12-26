"""Reconnexion réelle du lecteur et mise à l'écart d'une version signalée."""
from __future__ import annotations

import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

from app import server
from app.raccord import payload
from app.streams import LiveHub, StreamManager, TsFreezeDetector, VersionHealth
from app.video import VideoRepetition
from .helpers import StackTestCase
from .test_v420 import CutProvider, live, VIDEO, AUDIO


def signal(holes=(), losses=(), shift=(), base=90000, frames=320):
    """Garder le son pendant 14 images absentes. Réécrire les compteurs pour isoler l'horloge."""
    data = live(0, frames, base=base)
    delayed = live(0, frames, base=base + 81000) if shift else None
    result = bytearray()
    frame, count = -1, 0
    for i in range(0, len(data), 188):
        packet = bytearray(data[i:i + 188])
        pid = (packet[1] & 31) << 8 | packet[2]
        if pid == VIDEO:
            if packet[1] & 64:
                frame += 1
                first = i
            if any(start <= frame < start + 14 for start in holes):
                continue
            packet[3] = packet[3] & 240 | count % 16
            count += 1
            if frame in losses and i == first + 188:
                continue
        elif pid == AUDIO and frame in shift:
            packet = delayed[i:i + 188]
        result.extend(packet)
    return bytes(result)


def looped(period, frames=360):
    """Dates et compteurs croissants mais répétition des données encodées."""
    data = bytearray(live(0, frames))
    n = 0
    for i in range(0, len(data), 188):
        if (data[i + 1] & 31) << 8 | data[i + 2] == VIDEO and data[i + 1] & 64:
            pos = payload(data, i) + 14
            data[pos:i + 188] = bytes([n % period]) * (i + 188 - pos)
            n += 1
    return bytes(data)


class ContinuityTests(unittest.TestCase):
    def test_video_repetition_with_moving_timestamps(self):
        data = looped(50)
        for size in (1019, 65536, 188 * 91):
            self.assertEqual(self.detect(data, size).reason, "video-loop")
        for data in (looped(50, 100), looped(1), looped(5), live(0, 360)):
            self.assertFalse(self.detect(data).reason)

    def test_tiny_frames_at_normal_speed_do_not_indicate_a_slate(self):
        for rate, expected in ((25, ""), (2000, "video-slate")):
            video = VideoRepetition()
            for n in range(2600):
                video.size = 8300 if n % 25 == 0 else 23
                reason = video.complete(90000 + n * 3600, 10 + n / rate)
                if reason:
                    break
            self.assertEqual(reason, expected)

    def test_loop_exhaustion_never_expands_a_playlist(self):
        manager = StreamManager(lambda _: 3)
        session = manager.acquire(kind="live", item_id="1", client="tv")
        session.set_versions(["1", "3"])
        session.confirm_source("1")
        self.assertFalse(session.no_usable_backup("1", "video-loop", manager.health))
        manager.health.quarantine("3", seconds=7200, manual=True)
        self.assertTrue(session.no_usable_backup("1", "video-loop", manager.health))
        self.assertTrue(session.as_dict()["no_backup"])
        self.assertFalse(session.av_verified)
        self.assertEqual(session.versions, ["1", "3"])
        self.assertTrue(manager.health.is_manual("3"))
        with patch("app.streams.time.monotonic", return_value=time.monotonic() + 21):
            self.assertFalse(session.as_dict()["no_backup"])

    def test_manual_switch_interrupts_a_blocked_player_only_on_request(self):
        manager = StreamManager(lambda _: 3)
        session = manager.acquire(kind="live", item_id="1", client="tv")
        session.set_versions(["1", "2"])
        session.confirm_source("1")
        hub = LiveHub(manager)
        pump, viewer = hub.register("1", None, session, client="tv")
        self.addCleanup(pump.force_close)
        writer = Mock()
        viewer["wfile"] = writer
        viewer["q"].put(b"X" * pump.VIEWER_BUFFER_BYTES)
        waiting = threading.Event()
        def wait(_):
            waiting.set()
            threading.Event().wait(.01)
        with patch("app.streams.time.sleep", side_effect=wait):
            delivery = threading.Thread(target=pump._deliver, args=(b"abcd", b""), daemon=True)
            delivery.start()
            self.assertTrue(waiting.wait(2))
            try:
                writer._sock.shutdown.assert_not_called()
                self.assertFalse(manager.health.quarantined_seconds("1"))
                with patch("app.streams.time.monotonic", return_value=time.monotonic() + 8):
                    self.assertGreaterEqual(session.as_dict()["delivery_wait"], 8)
                self.assertTrue(manager.force_switch(session.id))
                writer._sock.shutdown.assert_called_once()
            finally:
                session.cancel()
                delivery.join(2)
        self.assertFalse(delivery.is_alive())
        self.assertEqual(session.as_dict()["delivery_wait"], 0)

    def test_video_then_sound_in_the_same_burst_does_not_repeat_recovery(self):
        manager = StreamManager(lambda _: 3)
        session = manager.acquire(kind="live", item_id="1", client="tv")
        session.set_versions(["1", "2"])
        session.confirm_source("1")
        session.confirm_source("2")
        session.journal = Mock()
        detector = TsFreezeDetector()

        def part(data, at):
            self.assertFalse(detector.feed(data, now=at))
            session.observe_media(detector)

        part(live(0, 60), 10)
        self.assertTrue(session.av_verified)
        for i in range(1, 6):
            # Aucun paquet perdu. La lecture HTTP s'arrête juste avant le premier son.
            burst = live(i * 60, (i + 1) * 60)
            part(burst[:188 * 9], 10 + i * 2.4)
            self.assertTrue(session.av_verified)
            part(burst[188 * 9:], 10 + i * 2.4 + .02)
        reports = [c for c in session.journal.event.call_args_list if c.args[2] == "av-progress"]
        self.assertEqual(len(reports), 1)
        self.assertEqual(session.switches, 1)
        for i in range(6):
            raw = live(360 + 25 * i, 385 + 25 * i)
            silent = b"".join(raw[n:n + 188] for n in range(0, len(raw), 188)
                              if (raw[n + 1] & 31) << 8 | raw[n + 2] != AUDIO)
            part(silent, 23 + i)
        self.assertFalse(session.av_verified)

    def detect(self, data, size=8192):
        detector = TsFreezeDetector()
        for i in range(0, len(data), size):
            if detector.feed(data[i:i + size], now=100 + i / 38540):
                break
        return detector

    def test_repeated_video_gaps_with_sound_across_http_reads(self):
        data = signal(holes=(90, 165, 240))
        for size in (1019, 65536, 188 * 91):
            with self.subTest(size=size):
                detector = self.detect(data, size)
                self.assertEqual(detector.reason, "video-gaps")
                self.assertEqual(detector.gap_ms, 600)

    def test_repeated_packet_loss_without_clock_gap(self):
        detector = self.detect(signal(losses=(90, 165, 240)))
        self.assertEqual(detector.reason, "video-gaps")
        self.assertIsNone(detector.gap_ms)

    def test_isolated_or_distant_events_and_wrap_are_safe(self):
        for data in (signal(holes=(90,)), signal(holes=(90, 280, 480), frames=550),
                     signal(losses=(80, 81, 82)), signal(base=(1 << 33) - 450000)):
            self.assertFalse(self.detect(data).reason)

    def test_sustained_drift_only_after_stable_sound(self):
        for shift in (range(550), range(200, 300)):
            self.assertFalse(self.detect(signal(shift=shift, frames=550)).reason)
        detector = self.detect(signal(shift=range(200, 550), frames=550))
        self.assertEqual(detector.reason, "audio-shift")
        self.assertEqual(detector.gap_ms, 900)

    def test_another_viewer_cannot_undo_manual_quarantine(self):
        health = VersionHealth()
        health.quarantine("3", seconds=7200, manual=True)
        health.record_success("3")
        health.record_failure("3", immediate=True)
        self.assertTrue(health.is_manual("3"))
        self.assertGreater(health.quarantined_seconds("3"), 7100)

    def test_isolated_gap_is_logged_without_switching(self):
        manager = StreamManager(lambda _: 3)
        session = manager.acquire(kind="live", item_id="1", client="tv")
        session.confirm_source("1")
        session.journal = Mock()
        data, detector = signal(holes=(90,)), TsFreezeDetector()
        for i in range(0, len(data), 8192):
            self.assertFalse(detector.feed(data[i:i + 8192], now=10 + i / 38540))
            session.observe_media(detector)
        events = [c for c in session.journal.event.call_args_list if c.args[2] == "video-gap"]
        self.assertEqual([e.kwargs["gap_ms"] for e in events], [600])
        self.assertEqual(session.switches, 0)

    def test_manual_return_cannot_cross_device_or_plan(self):
        manager = StreamManager(lambda _: 6)
        def watch(device, scope):
            session = manager.acquire(kind="live", item_id="1", client="home", device_id=device,
                                      device=device, playback_scope=scope)
            session.set_versions(["1", "2"])
            manager.follow_manual_switch(session)
            return session
        initial = watch("A", ("one",))
        initial.confirm_source("1")
        manager.force_switch(initial.id)
        for device, scope in [("B", ("one",)), ("A", ("two",))]:
            self.assertIsNone(watch(device, scope).reconnect_from)
        resumed = watch("A", ("one",))
        self.assertEqual(resumed.reconnect_from, ("1", "1"))
        resumed.confirm_source("1")
        self.assertEqual(resumed.switches, 0)


class TestSource(CutProvider):
    def do_GET(self):
        if not self.path.endswith(("/77.ts", "/78.ts")):
            return super().do_GET()
        sid = self.path.rsplit("/", 1)[-1].split(".")[0]
        type(self).opened.append(sid)
        data = signal(holes=(90, 165, 240)) if sid == "77" else looped(50)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass


class SwitchingTests(StackTestCase):
    overrides = dict(failover_stall_seconds=1.0, failover_mode="reconnect", max_connections=9)

    @classmethod
    def setUpClass(cls):
        cls.provider = ThreadingHTTPServer(("127.0.0.1", 0), TestSource)
        cls.provider_url = f"http://127.0.0.1:{cls.provider.server_address[1]}"
        threading.Thread(target=cls.provider.serve_forever, daemon=True).start()

    def setUp(self):
        TestSource.opened, TestSource.refuse, TestSource.started = [], 0, time.monotonic()
        super().setUp()

    def check_reconnect(self, req, prior, reason):
        with urlopen(req, timeout=6) as reader:
            self.assertTrue(reader.read1(65536))
            self.assertEqual(TestSource.opened[:2], [prior, "4"])
            session = next(iter(self.stack.streams._sessions.values()))
            deadline = time.monotonic() + 2
            while not session.av_verified and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(session.active_sid, "4")
            self.assertEqual(session.previous_source, prior)
            self.assertEqual(session.switches, 1)
            self.assertEqual(session.playback()["playback"]["version"], 2)
            self.assertEqual(session.reason, reason)
            self.assertTrue(session.av_verified)
            self.assertGreater(session.resumed_at, 0)

    def test_reconnect_after_repeated_video_gaps(self):
        req = Request(self.stack.proxy_base + '/stream/77.ts?alt=4', headers={'Range': 'bytes=188-'})
        with urlopen(req, timeout=6) as reader:
            self.assertTrue(reader.read())
        self.assertGreater(self.stack.streams.health.quarantined_seconds('77'), 0)
        self.check_reconnect(req, "77", "video-gaps")

    def test_loop_with_advancing_dates_promotes_the_authorized_backup(self):
        req = Request(self.stack.proxy_base + '/stream/78.ts?alt=4', headers={'Range': 'bytes=188-'})
        with urlopen(req, timeout=6) as reader:
            self.assertTrue(reader.read())
        self.assertGreater(self.stack.streams.health.quarantined_seconds('78'), 0)
        self.check_reconnect(req, "78", "video-loop")

    def test_shared_stream_switches_without_client_reconnect(self):
        stack = self.make_stack(**self.overrides, share_streams=True)
        with urlopen(stack.proxy_base + '/stream/77.ts?alt=4', timeout=6) as reader:
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                self.assertTrue(reader.read1(65536))
                session = next(iter(stack.streams._sessions.values()))
                if session.switches and session.av_verified:
                    break
            self.assertEqual(TestSource.opened[:2], ["77", "4"])
            self.assertEqual(session.reason, "video-gaps")
            self.assertEqual(session.previous_source, "77")
            self.assertEqual(session.served_sid, "4")
            self.assertEqual(session.switches, 1)
            self.assertTrue(session.av_verified)

    def test_long_partial_read_then_manual_switch(self):
        # Le lecteur reprend en Range non nul, chemin qui ne passe pas par le tampon partagé.
        req = Request(self.stack.proxy_base + '/stream/3.ts?alt=4', headers={'Range': 'bytes=188-'})
        original = time.monotonic
        advance = 0
        with patch.object(server, 'time', wraps=time) as clock:
            clock.monotonic.side_effect = lambda: original() + advance
            with urlopen(req, timeout=6) as reader:
                self.assertTrue(reader.read1(65536))
                manager = self.stack.streams
                session = next(iter(manager._sessions.values()))
                advance = 75
                code, answer = self.send(self.stack.web_base + f'/api/streams/{session.id}/switch', 'POST', {})
                self.assertEqual(code, 200)
                self.assertEqual(answer['bad_sid'], '3')
                self.assertTrue(session.closed.wait(4))
            self.assertTrue(manager.health.is_manual('3'))
            self.check_reconnect(req, "3", "manual")

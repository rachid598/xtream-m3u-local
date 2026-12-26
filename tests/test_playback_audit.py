"""Régressions de lecture. Flux et fournisseurs locaux synthétiques uniquement."""
import io
import json
import unittest
from contextlib import nullcontext
from unittest.mock import patch
from urllib.error import HTTPError

from app.raccord import LiveClock
from app.streams import LiveHub, StreamManager, TsFreezeDetector
from .helpers import StackTestCase
from .test_v420 import live, stamps, VIDEO, AUDIO


class Blocks:
    def __init__(self, blocks):
        self.blocks = iter(blocks)
        self.headers = {"Content-Length": "4096"}

    def read(self, n):
        return next(self.blocks, b"")

    def close(self):
        pass


class TransportTests(unittest.TestCase):
    def test_wait_for_progress_and_sound_after_a_change(self):
        pump, _ = self.make_pump()
        s = pump.session
        s.set_versions(["1", "2"], {"1": "Sport HD", "2": "Sport SD"})
        s.confirm_source("1")
        first = TsFreezeDetector()
        first.feed(live(0, 40))
        s.observe_media(first)
        self.assertTrue(s.av_verified)
        s.trying("2", "2")
        pending = s.as_dict()["playback"]
        self.assertEqual((pending["source"], pending["target"]), ("Sport HD", "Sport SD"))
        self.assertTrue(pending["pending"])
        self.assertFalse(pending["av_verified"])
        s.provider = "2"
        s.confirm_source("2")
        d = TsFreezeDetector()
        raw = live(0, 40)
        silent = b"".join(raw[i:i + 188] for i in range(0, len(raw), 188)
                          if (raw[i + 1] & 31) * 256 + raw[i + 2] != AUDIO)
        d.feed(silent)
        s.observe_media(d)
        self.assertFalse(s.av_verified)
        d.feed(live(41, 60))
        s.observe_media(d)
        p = s.as_dict()["playback"]
        self.assertTrue(p["av_verified"])
        self.assertGreater(p["resumed_at"], 0)
        self.assertEqual((p["previous_provider"], p["provider"]), ("1", "2"))
        self.assertEqual((p["previous"], p["source"]), ("Sport HD", "Sport SD"))
        self.assertFalse(p["pending"])
        s.trying("2", "2")
        s.confirm_source("2")
        self.assertFalse(s.av_verified)
        self.assertEqual(s.switches, 1)

    def test_still_video_with_audio_does_not_confirm_recovery(self):
        d = TsFreezeDetector()
        d.feed(live(0, 1) * 40)
        self.assertFalse(d.audio_video_progress)

    def test_checking_capacity_does_not_move_or_steal_a_seat(self):
        sm = StreamManager(lambda _: 1)
        a = sm.acquire(kind="live", item_id="1", client="a")
        self.assertTrue(sm.move(a, "2", check_only=True))
        self.assertEqual(a.provider, "1")
        b = sm.acquire(kind="live", item_id="2", client="b", provider="2")
        self.assertFalse(sm.move(a, "2", check_only=True))
        self.assertFalse(sm.move(a, "2"))
        self.assertFalse(b.cancelled.is_set())

    def make_pump(self, *blocks, recover=None):
        sm = StreamManager(lambda _: 3)
        hub = LiveHub(sm)
        session = sm.acquire(kind="live", item_id="1", client="tv")
        pump, entry = hub.register("1", Blocks(blocks), session, client="tv", recover=recover)
        self.addCleanup(pump.force_close)
        return pump, entry

    def test_fragmented_start(self):
        raw = live(0, 6)
        for size in (1, 37, 187, 188, 189, 375, 376, 1316):
            with self.subTest(size=size):
                pump, _ = self.make_pump()
                first = pump._consume_ts(raw[:size])[0]
                self.assertEqual(first + pump._consume_ts(raw[size:])[0], raw)
        pump, _ = self.make_pump()
        self.assertEqual(b"".join(pump._consume_ts(raw[i:i + 37])[0] for i in range(0, len(raw), 37)), raw)

    def test_short_opaque_data_still_passes(self):
        pump, entry = self.make_pump(b"GET")
        self.assertEqual(pump._read_upstream(), "ended")
        self.assertEqual(entry["q"].get_nowait(), b"GET")

    def test_read_smaller_than_one_packet_during_resume(self):
        original = live(0, 260)
        sent = live(0, 215)
        pump, entry = self.make_pump()
        pump._push_ring_locked(sent)
        # 1 500 paquets déjà lus, puis sept octets ne suffisant pas à en former un.
        at = 1500 * 188
        stream = Blocks([original[:at], original[at:at+7], original[at+7:]])
        self.assertTrue(pump._splice("1", stream, sent))
        joined = sent + entry["q"].get_nowait()
        for pid in (VIDEO, AUDIO):
            self.assertEqual(stamps(joined, pid), stamps(original, pid))

    def test_recoverable_live_is_not_limited_to_first_response(self):
        pump, _ = self.make_pump(recover=lambda *_: None)
        self.assertNotIn("Content-Length", pump.headers)

    def test_learned_wait_is_bounded_and_explicit_configuration_wins(self):
        clock = LiveClock()
        for w in (5, 8, 12, 18):
            clock.feed(b"", 100.0, w)
        self.assertEqual(clock.patience(6, 100.0), 20)
        self.assertEqual(clock.patience(35, 100.0), 35)

    def test_only_a_source_that_delivers_is_counted(self):
        pump, _ = self.make_pump()
        s = pump.session
        s.set_versions(["1", "2"])
        s.confirm_source("1")
        s.switch_attempts += 1
        s.provider = "2"
        s.active_sid = "2"
        self.assertEqual(s.switches, 0)
        self.assertEqual(s.as_dict()["playback"]["provider"], "1")
        s.confirm_source("2")
        s.confirm_source("2")
        self.assertEqual(s.switches, 1)
        self.assertEqual(s.as_dict()["playback"]["version"], 2)
        self.assertGreater(s.last_change, 0)
        pump.streams.release(s)
        entry = pump.streams.history()[0]
        self.assertEqual(entry["playback"], s.as_dict()["playback"])
        self.assertEqual(entry["provider"], "2")


class SourceTests(StackTestCase):
    def test_empty_200_tries_next_source_without_dropping_player(self):
        handler = self.stack.proxy.RequestHandlerClass
        with patch.object(handler, "open_upstream", side_effect=[Blocks([]), Blocks([b"secours"])]):
            status, body, _ = self.get(self.stack.proxy_base + "/stream/901.ts?alt=902")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"secours")
        latest = self.stack.streams.history()[0]
        self.assertEqual(latest["playback"]["version"], 2)
        self.assertEqual(latest["playback"]["attempts"], 1)
        self.assertEqual(latest["switches"], 0)

    def test_recent_on_home_omits_client_and_old_events(self):
        sm = self.stack.streams
        for age in (1000, 10):
            s = sm.acquire(kind="live", item_id="10", client="a")
            s.switch_attempts = 1
            sm.release(s)
            sm._history[-1]["started_at"] -= age
        recent = json.loads(self.get(self.stack.web_base + "/api/streams")[1])["recent"]
        self.assertEqual(len(recent), 1)
        self.assertNotIn("client", recent[0])
        self.assertEqual(recent[0]["playback"]["version"], 0)

    def test_tv_preview_includes_only_eligible_versions_on_request(self):
        url = self.stack.web_base + "/api/playlists/preview"
        p = {"name": "TV", "slug": "tv", "category_ids": ["1"], "dedupe": True,
             "failover": True, "failover_any_category": True, "preview_sources": True}
        status, data = self.send(url, "POST", p)
        self.assertEqual(status, 200)
        items = [it for group in data["groups"] for it in group["items"]]
        self.assertTrue(items)
        for row in items:
            self.assertEqual(len(row["sources"]), 1 + row.get("backups", 0))
            self.assertTrue(all(set(v) == {"provider", "name"} for v in row["sources"]))
        for changes in ({"failover": False}, {"preview_sources": False}):
            status, data = self.send(url, "POST", {**p, **changes})
            self.assertEqual(status, 200)
            self.assertFalse(any("sources" in it for g in data["groups"] for it in g["items"]))

    def test_no_data_no_switch(self):
        handler = self.stack.proxy.RequestHandlerClass
        def unavailable(*a, **kw):
            raise HTTPError("http://127.0.0.1", 404, "absent", {}, io.BytesIO())
        with patch.object(handler, "open_upstream", unavailable):
            self.assertEqual(self.get(self.stack.proxy_base + "/stream/901.ts?alt=902")[0], 502)
        record = self.stack.streams.history()[0]
        self.assertEqual((record["bytes"], record["switches"]), (0, 0))
        self.assertEqual(record["playback"]["version"], 0)
        self.assertEqual(record["playback"]["attempts"], 2)

    def test_player_reconnect_is_not_a_confirmed_switch(self):
        handler = self.stack.proxy.RequestHandlerClass
        with patch.object(handler, "open_upstream", lambda *a, **kw: Blocks([b"abc"])):
            self.assertEqual(self.get(self.stack.proxy_base + "/stream/901.ts?alt=902")[1], b"abc")
            before = self.stack.streams.history()[0]
            self.assertEqual(before["switches"], 0)
            self.assertTrue(before["playback"]["reconnect"])
            self.assertEqual(self.get(self.stack.proxy_base + "/stream/901.ts?alt=902")[1], b"abc")
        self.assertEqual(self.stack.streams.history()[0]["playback"]["version"], 2)

    def test_hls_reloading_the_same_manifest_is_not_another_switch(self):
        for _ in range(2):
            self.assertEqual(self.get(self.stack.proxy_base + "/hls/999,42.m3u8")[0], 200)
        s = self.stack.streams.list()[0]
        self.assertEqual(s["playback"]["version"], 2)
        self.assertFalse(s["playback"]["av_verified"])
        self.assertEqual(s["switches"], 1)

    def test_hls_variant_only_moves_on_valid_manifest_and_free_connection(self):
        manager = self.stack.streams
        handler = self.stack.proxy.RequestHandlerClass
        session = manager.acquire(kind="hls", item_id="1", client="tv", provider="1", virtual=True)
        session.set_versions(["1", "2"])
        session.confirm_source("1")
        session._hls_active_sid = "1"
        session._hls_fallback_ids = ["1", "2"]
        session._hls_primary_id = "1"
        local = "http://127.0.0.1/manifest.m3u8"
        key = handler.hls.register(local, "p", session)
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\npart.ts\n"
        with patch.object(self.stack.api, "provider_of", side_effect=str):
            for body, free, expected in ((b"absent", True, "1"), (playlist, False, "1"), (playlist, True, "2")):
                session._hls_force_switch = "1"
                slot = nullcontext() if free else patch.object(manager, "move", return_value=False)
                with patch.object(handler, "_fetch_hls_manifest", side_effect=[(body, local), (playlist, local)]), \
                     slot:
                    status, _, _ = self.get(self.stack.proxy_base + "/hls/v/" + key + ".m3u8")
                self.assertEqual(status, 200)
                self.assertEqual((session.provider, session.served_sid), (expected, expected))
        self.assertEqual(session.switches, 1)

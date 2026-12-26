"""Épreuves de la chaîne de diagnostic. Uniquement des serveurs de test en boucle locale."""
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError

from app.hls import HlsFreezeTracker, HlsRegistry
from app.server import Config, UpstreamError, XtreamAPI
from app.streams import StreamManager
from app.telemetry import Journal, Monitor
from .helpers import StackTestCase


class MeterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = XtreamAPI(Config("http://127.0.0.1:1", "unused", "unused", data_dir=tmp.name))
        self.manager = StreamManager(lambda _: 3)
        self.journal = Journal(tmp.name)
        self.addCleanup(self.journal.close)
        self.monitor = Monitor(self.api, self.manager, self.journal)

    def test_account_single_flight_and_one_minute(self):
        calls = []
        def account(*_):
            calls.append(1)
            time.sleep(.02)
            return {"user_info": {"active_cons": len(calls), "max_connections": "3"}}
        with patch.object(self.api, "_fetch", side_effect=account):
            before = time.monotonic()
            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(lambda _: self.api.account()["active_connections"], range(20)))
            self.assertEqual(results, ["1"] * 20)
            self.assertAlmostEqual(self.api._account_expires - before, 60, delta=1)
            self.api._account_expires = 0
            self.assertEqual(self.api.account()["active_connections"], "2")
            self.assertEqual(len(calls), 2)

    def test_simultaneous_measurement_and_stale_refusal(self):
        s = self.manager.acquire(kind="hls", item_id="1", client="private", virtual=True)
        s.add_viewer(client="other")
        self.manager.acquire(kind="live", item_id="2", provider="2", client="private")
        with patch.object(self.api, "_fetch", side_effect=[
                {"user_info": {"active_cons": "3", "max_connections": "3"}},
                UpstreamError("internal detail", status=403)]) as fetch:
            self.monitor.measure(1, self.api)
            first = self.monitor.snapshot()["1"]
            self.assertEqual((first["used"], first["local"], first["gap"]), (3, 1, 2))
            self.api._account_expires = 0
            self.monitor.measure(1, self.api)
            last = self.monitor.snapshot()["1"]
            self.assertTrue(last["stale"])
            self.assertIsNone(last["gap"])
            self.assertEqual(last["checked_at"], first["checked_at"])
            self.assertEqual(last["status"], 403)
            self.assertEqual(self.api.account()["max_connections"], "3")
            self.assertEqual(fetch.call_count, 2)
        self.journal.pending.join()
        rows = self.journal.read(1)["samples"]
        self.assertEqual([r["stale"] for r in rows], [1, 0])
        self.assertNotIn("gap", rows[0])

    def test_missing_counter_never_claims_zero(self):
        with patch.object(self.api, "_fetch", return_value={"user_info": {"status": "Active"}}) as fetch:
            self.monitor.tick()
            self.monitor.workers[1].join(3)
            self.monitor.tick()
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(self.monitor.snapshot()["1"]["stale"])

    def test_journal_persistence_and_separation(self):
        self.journal.event("5", "server", "start", mode="live", session=1, source="123",
                           label="secret", password="secret", url="https://invalid/", target="192.0.2.1")
        self.journal.event("1", "upstream", "refused", status=403)
        self.journal.event("5", "upstream", "secret")
        self.journal.close()
        other = Journal(self.journal.path.parent)
        try:
            other.event("1", "server", "stop")
            other.pending.join()
            data = other.read("5", detail=True)
            self.assertTrue(data["available"])
            self.assertEqual([v["source"] for v in data["events"]], [123])
            for token in ("192.0", "secret", "https:", "password", "refused"):
                self.assertNotIn(token, json.dumps(data))
        finally:
            other.close()

    def test_bad_storage_does_not_stop_video(self):
        bad = Journal(self.journal.path.parent / "missing" / "directory")
        bad.writer.join(2)
        try:
            self.manager.journal = bad
            s = self.manager.acquire(kind="live", item_id="101", client="local")
            s.confirm_source("101")
            self.assertFalse(bad.read(1)["available"])
            self.assertEqual(s.served_sid, "101")
        finally:
            bad.close()

    def test_signed_manifest_stuck_but_pause_alone_does_not_switch(self):
        s = self.manager.acquire(kind="hls", item_id="42", virtual=True, client="local")
        s.confirm_source("42")
        s.segment_sent("42", now=100)
        t = HlsFreezeTracker()
        def playlist(n, token):
            return f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{n}\n#EXTINF:6,\npart.ts?sig={token}\n"
        self.assertFalse(t.check(s, "42", playlist(7, "a"), now=100))
        self.assertFalse(t.check(s, "42", playlist(8, "b"), now=130))
        self.assertTrue(s.segment_waiting)
        self.assertFalse(s.switches)
        self.assertTrue(t.check(s, "42", playlist(8, "c"), now=160))
        s.confirm_source("43")
        s.segment_sent("42", now=161)
        self.assertFalse(s.segment_at)
        s.segment_sent("43", now=162)
        self.assertTrue(s.segment_at)
        self.assertFalse(s.av_verified)

    def test_hls_opaque_handles_bound_to_source(self):
        registry = HlsRegistry()
        a = registry.register("http://invalid/part", "s", None, "1")
        b = registry.register("http://invalid/part", "s", None, "2")
        self.assertNotEqual(a, b)
        self.assertEqual(registry.resolve(a, "s", with_source=True)[2], "1")


class PlaybackTests(StackTestCase):
    def setUp(self):
        super().setUp()
        self.journal = Journal(self.tmp.name)
        self.stack.streams.journal = self.journal

    def tearDown(self):
        self.journal.close()
        super().tearDown()

    def test_403_recovery_proof_and_export(self):
        handler = self.stack.proxy.RequestHandlerClass
        body = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:4\n#EXTINF:5,\npart.ts?token=hidden\n"
        with patch.object(handler, "_fetch_hls_manifest", side_effect=[
                HTTPError("http://invalid/", 403, "denied", {}, None), (body, "http://invalid/list")]):
            status, data, _ = self.get(self.stack.proxy_base + "/hls/43,42.m3u8")
        self.assertEqual(status, 200)
        with patch.object(handler.hls.pool, "fetch", return_value=(200, "", {}, b"a" * 1024)):
            self.assertEqual(self.get(self.stack.proxy_base + data.decode().splitlines()[-1])[0], 200)
        playback = self.stack.streams.list()[0]["playback"]
        self.assertTrue(playback["segment_at"])
        self.assertFalse(playback["av_verified"])
        self.journal.pending.join()
        url = self.stack.web_base + "/api/lecture?profile="
        self.assertEqual(self.get(url + "all")[0], 400)
        status, raw, headers = self.get(url + "1&detail=1")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(b"hidden", raw)
        events = json.loads(raw)["events"]
        self.assertEqual([e["status"] for e in events if e["kind"] == "refused"], [403])
        self.assertIn("switch", [e["kind"] for e in events])
        self.assertIn("segment", [e["kind"] for e in events])
        self.assertFalse(any(e["kind"] == "busy" for e in events))

    def test_expired_handles_never_download_off_the_books(self):
        handler = self.stack.proxy.RequestHandlerClass
        manager = self.stack.streams
        s = manager.acquire(kind="hls", item_id="42", virtual=True, client="local")
        old = handler.hls.register("http://invalid/part.ts", "s", s)
        s.last_activity -= 40
        self.assertEqual(manager.list(), [])
        with patch.object(handler.hls.pool, "fetch") as fetch:
            self.assertEqual(self.get(self.stack.proxy_base + "/hls/s/" + old + ".ts")[0], 410)
            fetch.assert_not_called()

    def test_probe_uses_normalized_account(self):
        with patch.object(self.stack.web.RequestHandlerClass, "test_provider",
                          return_value=(None, {"active_connections": "2", "max_connections": "3"})):
            status, body = self.send(self.stack.web_base + "/api/providers/probe", "POST",
                                     dict(url=self.stack.config.xtream_url, username="local", password="test"))
            self.assertEqual((status, body.get("active_cons")), (200, 2))

    def test_ts_preference_one_device_only_no_playlist_or_stream_change(self):
        store = self.stack.devices
        a, b = store.create("A"), store.create("B")
        old = store.export()
        emulator = self.stack.proxy.RequestHandlerClass.emulator
        def formats(d):
            return emulator.account(d, "localhost", "7777")["user_info"]["allowed_output_formats"]
        self.assertEqual(formats(a), ["m3u8", "ts"])
        url = self.stack.web_base + "/api/devices/" + a["id"]
        s = self.stack.streams.acquire(kind="hls", item_id="42", virtual=True, client="local", device_id=a["id"])
        status, updated = self.send(url, "PUT", {"preferred_format": "ts"})
        self.assertEqual(status, 200)
        self.assertFalse(s.cancelled.is_set())
        self.assertEqual(formats(updated), ["ts", "m3u8"])
        self.assertEqual(formats(b), ["m3u8", "ts"])
        self.assertEqual(store.validate_restore(store.export())["devices"][0]["preferred_format"], "ts")
        self.assertEqual(self.send(url, "PUT", {"preferred_format": "bad"})[0], 400)
        self.send(url, "PUT", {"preferred_format": ""})
        self.assertEqual(store.export(), old)

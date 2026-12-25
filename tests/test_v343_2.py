"""Tests v3.43.2 : zapping avec un fournisseur limité à une connexion, qui la libère avec du retard."""
from __future__ import annotations

import re
import socket
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from app import server

from .fake_xtream import PASSWORD, USERNAME, FakeXtream, reset_fake
from .helpers import Stack

PACKET = b"\x47\x41\x00\x10" + b"\x00" * 184


class OneSlotProvider(FakeXtream):
    """Une seule connexion à la fois, comptée encore ``lag`` secondes après sa fermeture."""

    lag = 0.0
    slow: dict = {}
    used = 0
    log: list = []
    lock = threading.Lock()

    @classmethod
    def free(cls):
        with cls.lock:
            cls.used -= 1

    def do_GET(self):
        cls = OneSlotProvider
        match = re.fullmatch(rf"/live/{USERNAME}/{PASSWORD}/(\d+)\.(ts|m3u8)", self.path)
        if not match:
            return super().do_GET()
        sid, ext = match.groups()
        with cls.lock:
            accepted = cls.used < 1
            if accepted and ext == "ts":
                cls.used += 1
            cls.log.append((sid, 200 if accepted else 458))
        if not accepted:
            return self.send_body(458, b"max connections", "text/plain")
        if ext == "m3u8":
            return self.send_body(200, b"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4.0,\nseg1.ts\n",
                                  "application/vnd.apple.mpegurl")
        try:
            end = time.monotonic() + cls.slow.get(sid, 0)
            while time.monotonic() < end:       # chaîne lente à répondre : s'arrête si on raccroche
                self.connection.settimeout(0.05)
                try:
                    if not self.connection.recv(1):
                        return
                except TimeoutError:
                    pass
            self.connection.settimeout(None)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            while True:
                self.wfile.write(PACKET * 50)
                time.sleep(0.01)
        except OSError:
            pass
        finally:
            threading.Timer(cls.lag, cls.free).start()


class ZappingOneSlotTests(unittest.TestCase):
    def setUp(self):
        reset_fake()
        OneSlotProvider.lag, OneSlotProvider.slow = 0.0, {}
        OneSlotProvider.used, OneSlotProvider.log = 0, []
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), OneSlotProvider)
        self.provider.daemon_threads = True
        threading.Thread(target=self.provider.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.stack = Stack(f"http://127.0.0.1:{self.provider.server_address[1]}", self.tmp.name)
        self.assertIsNotNone(self.stack.api.account())      # limite « auto » = 1 connexion
        self.socks: list[socket.socket] = []

    def tearDown(self):
        for sock in self.socks:
            sock.close()
        self.stack.streams.close_all()
        self.stack.close()
        self.provider.shutdown()
        self.provider.server_close()
        self.tmp.cleanup()

    def open(self, path: str) -> socket.socket:
        sock = socket.create_connection(self.stack.proxy.server_address, timeout=12)
        self.socks.append(sock)
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        return sock

    @staticmethod
    def status(sock: socket.socket) -> tuple[int, bytes]:
        """Statut HTTP, après réception d'un début de contenu."""
        data = b""
        while b"\r\n\r\n" not in data or len(data.split(b"\r\n\r\n", 1)[1]) < 16:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        return int(data[9:12] or 0), data.split(b"\r\n\r\n", 1)[-1]

    def busy(self) -> dict:
        return self.stack.proxy.RequestHandlerClass.provider_busy

    def zap(self, first: str, second: str) -> tuple[int, float]:
        tv = self.open(first)
        self.assertEqual(self.status(tv)[0], 200)
        time.sleep(0.2)
        tv.close()
        start = time.monotonic()
        code, _ = self.status(self.open(second))
        return code, time.monotonic() - start

    def test_zap_waits_for_late_release_instead_of_blocking_the_account(self):
        OneSlotProvider.lag = 0.8
        code, elapsed = self.zap("/stream/50.ts", "/stream/51.ts")
        self.assertEqual(code, 200)
        self.assertLess(elapsed, 4)
        self.assertIn(("51", 458), OneSlotProvider.log)     # le fournisseur a bien refusé au début
        self.assertEqual(self.busy(), {})

    def test_zap_with_backup_versions(self):
        OneSlotProvider.lag = 0.8
        code, elapsed = self.zap("/stream/50.ts?alt=42", "/stream/51.ts?alt=42")
        self.assertEqual(code, 200)
        self.assertLess(elapsed, 4)
        self.assertEqual(OneSlotProvider.log[-1], ("51", 200))   # pas de bascule inutile sur le secours
        self.assertEqual(self.busy(), {})

    def test_zap_from_ts_to_hls(self):
        OneSlotProvider.lag = 0.8
        code, elapsed = self.zap("/stream/50.ts", "/hls/51.m3u8")
        self.assertEqual(code, 200)
        self.assertLess(elapsed, 4)
        self.assertIn(("51", 458), OneSlotProvider.log)
        self.assertEqual(self.busy(), {})

    def zap_away_from_slow_channel(self, suffix: str):
        OneSlotProvider.slow = {"50": 8}
        errors: list = []
        self.stack.proxy.handle_error = lambda *args: errors.append(args)
        slow = self.open("/stream/50.ts" + suffix)
        time.sleep(0.5)
        slow.close()
        start = time.monotonic()
        code, _ = self.status(self.open("/stream/51.ts" + suffix))
        self.assertEqual(code, 200)
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(errors, [])
        self.assertEqual(self.busy(), {})

    def test_zap_away_from_a_slow_channel_cancels_its_opening(self):
        self.zap_away_from_slow_channel("")

    def test_zap_away_from_a_slow_channel_with_backups(self):
        self.zap_away_from_slow_channel("?alt=42")

    def test_zap_when_the_player_stops_reading_without_closing(self):
        self.assertEqual(self.status(self.open("/stream/50.ts"))[0], 200)
        # Laisse les tampons réseau se remplir : l'écriture vers la TV finit par se bloquer.
        time.sleep(8)
        start = time.monotonic()
        code, _ = self.status(self.open("/stream/51.ts"))
        self.assertEqual(code, 200)
        self.assertLess(time.monotonic() - start, 2)

    def test_account_really_used_elsewhere_is_still_refused_at_once(self):
        OneSlotProvider.used = 1                             # autre application, hors de notre serveur
        start = time.monotonic()
        code, body = self.status(self.open("/stream/51.ts"))
        self.assertEqual(code, 503)
        self.assertIn("Abonnement occupé", body.decode())
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(OneSlotProvider.log, [("51", 458)])
        self.assertIn("1", self.busy())

    def test_retries_stop_when_the_slot_never_comes_back(self):
        OneSlotProvider.lag = 30
        opener = server.Handler.open_upstream
        with mock.patch.object(opener, "__kwdefaults__", {**opener.__kwdefaults__, "budget": 1.5}):
            code, elapsed = self.zap("/stream/50.ts", "/stream/51.ts")
        self.assertEqual(code, 503)
        self.assertLess(elapsed, 3)
        self.assertLessEqual(len(OneSlotProvider.log), 6)    # pas de rafale chez le fournisseur
        self.assertIn("1", self.busy())


class InterruptedRegistrationTests(unittest.TestCase):
    def test_session_cancelled_before_registration_is_not_a_crash(self):
        import io

        from app.streams import LiveHub, StreamManager

        class Upstream:
            status, headers, closed = 200, {"Content-Type": "video/mp2t"}, False

            def read1(self, _size):
                return b""

            def close(self):
                self.closed = True

        streams = StreamManager(lambda _provider: 1)
        hub = LiveHub(streams)
        session = streams.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1")
        session.cancel()
        upstream = Upstream()
        pump, entry = hub.register("10", upstream, session, client="1.1.1.1")
        self.assertIsNone(entry)
        self.assertEqual(pump.stream_to(io.BytesIO(), entry), ("cancelled", False))
        self.assertTrue(upstream.closed)
        self.assertEqual(hub._pumps, {})


if __name__ == "__main__":
    unittest.main()

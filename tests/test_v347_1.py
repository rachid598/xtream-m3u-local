"""Tests v3.47.1 : aucun morceau du flux perdu quand la TV lit lentement, pas de flux recollé en mode « reconnect »."""
from __future__ import annotations

import http.server
import threading
import time
import unittest

from app.streams import LiveChannelPump, LiveHub, StreamManager, ViewerQueue

from .helpers import StackTestCase

BLOCK = 30


def packets(start: int) -> bytes:
    """Paquets TS numérotés (numéro sur 4 octets après l'en-tête)."""
    return b"".join(b"\x47\x01\x00\x10" + n.to_bytes(4, "big") + bytes(180) for n in range(start, start + BLOCK))


def numbers(data: bytes) -> list[int]:
    return [int.from_bytes(data[i + 4:i + 8], "big") for i in range(0, len(data), 188)]


class Provider:
    """Fournisseur qui envoie ``total`` paquets aussi vite qu'on les lit, par petits blocs."""
    status, headers = 200, {}

    def __init__(self, total: int):
        self.total, self.sent, self.closed = total, 0, False

    def read(self, _n: int = 0) -> bytes:
        if self.closed or self.sent >= self.total:
            return b""
        block = packets(self.sent)
        self.sent += BLOCK
        return block

    def close(self):
        self.closed = True


class Screen:
    """TV qui s'arrête de lire ``pause`` secondes à son premier bloc (ou attend ``gate``)."""

    def __init__(self, pause: float = 0, gate: threading.Event | None = None):
        self.data, self.pause, self.gate = bytearray(), pause, gate

    def write(self, chunk: bytes):
        if not self.data and self.pause:
            time.sleep(self.pause)
        if self.gate is not None:
            self.gate.wait(10)
        self.data += chunk


class SlowScreenTests(unittest.TestCase):
    def open(self, provider: Provider, **options):
        streams = StreamManager(lambda p: 1)
        hub = LiveHub(streams)
        session = streams.acquire(kind="live", item_id="1", client="a")
        pump, entry = hub.register("1", provider, session, client="a", **options)
        self.addCleanup(pump.force_close)
        return hub, pump, entry

    def test_a_slow_screen_receives_every_packet(self):
        total = 60_000                                      # 11 Mo, plus que le tampon
        provider = Provider(total)
        _, pump, entry = self.open(provider, freeze_seconds=0.2)
        screen = Screen(pause=0.6)                          # la pause ne doit pas non plus passer pour un gel
        outcome, _ = pump.stream_to(screen, entry)
        self.assertEqual(outcome, "ended")
        self.assertEqual(numbers(bytes(screen.data)), list(range(total)))

    def test_provider_is_read_at_the_pace_of_a_lone_screen(self):
        provider, gate = Provider(10_000_000), threading.Event()
        _, pump, entry = self.open(provider)
        thread = threading.Thread(target=pump.stream_to, args=(Screen(gate=gate), entry), daemon=True)
        thread.start()
        time.sleep(0.5)
        self.assertLess(provider.sent * 188, LiveChannelPump.VIEWER_BUFFER_BYTES + 1_000_000)
        pump.session.cancel()                               # zapping pendant l'attente : libéré tout de suite
        gate.set()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(provider.closed)

    def test_a_late_shared_screen_is_dropped_without_a_hole_for_the_other(self):
        total = 120_000                                     # 22 Mo, plus que le tampon partagé
        provider, gate = Provider(total), threading.Event()
        hub, pump, entry = self.open(provider)
        _, late = hub.try_join("1", client="b")
        slow, fast = Screen(gate=gate), Screen()
        ends: dict[str, str] = {}
        thread = threading.Thread(target=lambda: ends.update(late=pump.stream_to(slow, late)[0]), daemon=True)
        thread.start()
        ends["fast"] = pump.stream_to(fast, entry)[0]
        gate.set()
        thread.join(5)
        self.assertEqual(ends, {"fast": "ended", "late": "client"})
        self.assertEqual(numbers(bytes(fast.data)), list(range(total)))
        got = numbers(bytes(slow.data))
        self.assertEqual(got, list(range(got[0], got[0] + len(got))) if got else [])

    def test_queue_counts_bytes_and_always_accepts_the_end(self):
        q = ViewerQueue(maxsize=10)
        q.put_nowait(b"x" * 10)
        self.assertTrue(q.full())
        q.end()
        self.assertEqual(len(q.get_nowait()), 10)
        self.assertIsNone(q.get_nowait())
        self.assertTrue(q.empty())


class ProviderCutTests(StackTestCase):
    def test_connection_is_closed_and_the_player_reconnects(self):
        calls = []

        class Cut(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append(1)
                self.send_response(200)
                self.end_headers()
                self.wfile.write((b"\x47" + (b"A" if len(calls) == 1 else b"B") * 187) * 1700)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cut)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for share in (True, False):
            with self.subTest(share_streams=share):
                calls.clear()
                stack = self.make_stack(share_streams=share)
                stack.api.direct_stream = lambda sid, ext="ts": f"http://127.0.0.1:{server.server_address[1]}/live.ts"
                first = self.get(stack.proxy_base + "/stream/42.ts")
                self.assertEqual((first[0], len(calls)), (200, 1))
                self.assertNotIn(b"B" * 100, first[1])
                second = self.get(stack.proxy_base + "/stream/42.ts")    # le lecteur se reconnecte aussitôt
                self.assertEqual(second[0], 200)
                self.assertIn(b"B" * 100, second[1])

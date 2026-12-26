"""Tests v4.2.0 : reprise sans déconnecter la TV, silences normaux, zapping pendant une mise à jour."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.request import urlopen

from app import server
from app.httputil import loads_gently, tune_stream_socket
from app.raccord import Incompatible, LiveClock, Raccord, Tables, Tail, diff, stamp
from app.streams import TsFreezeDetector

from .helpers import StackTestCase
from .test_v341 import _encode_pts, _pat_pkt, _pmt_pkt

FRAME, KEY_EVERY = 3600, 10                    # 25 images/s, image complète toutes les 0,4 s
VIDEO, AUDIO = 0x100, 0x101


def _packet(pid: int, counters: dict, body: bytes, *, start: bool, pcr: int | None = None) -> bytes:
    counters[pid] = (counters.get(pid, 15) + 1) & 15
    field = b""
    if pcr is not None:
        field = bytes([0x10]) + (pcr >> 1).to_bytes(4, "big") + bytes([(pcr & 1) << 7 | 0x7E, 0])
    room = 184 - len(body) - (1 + len(field) if field else 0)
    if room or field:
        field = field or b""
        pad = 184 - len(body) - 1
        field = bytes([pad]) + (((field or b"\x00") + b"\xff" * 184)[:pad] if pad else b"")
    return bytes([0x47, (0x40 if start else 0) | pid >> 8, pid & 0xFF, (0x30 if field else 0x10) | counters[pid]]) + field + body


def live(first: int, last: int, *, base: int = 90_000, size: bytes = b"\x64\x00\x1f\xac") -> bytes:
    """Images ``first`` à ``last`` d'une chaîne H.264 + AAC : même instant, mêmes octets, comme un vrai direct."""
    out, counters = [], {VIDEO: first * 7 - 1 & 15, AUDIO: first - 1 & 15}
    for n in range(first, last):
        pts = (base + n * FRAME) % (1 << 33)
        if n % KEY_EVERY == 0 or n == first:
            out += [_pat_pkt(), _pmt_pkt()]
        nal = b"\x00\x00\x01\x67" + size + b"\x00\x00\x01\x65" if n % KEY_EVERY == 0 else b"\x00\x00\x01\x41"
        head = b"\x00\x00\x01\xe0\x00\x00\x80\x80\x05" + _encode_pts(pts) + nal + n.to_bytes(4, "big")
        rest = head[176:] + b"".join(bytes([part]) * 184 for part in range(6))
        out.append(_packet(VIDEO, counters, head[:176], start=True, pcr=(pts - 9000) % (1 << 33)))
        out += [_packet(VIDEO, counters, rest[at:at + 184], start=False) for at in range(0, 6 * 184, 184)]
        sound = b"\x00\x00\x01\xc0\x00\x00\x80\x80\x05" + _encode_pts(pts) + b"\xff\xf1\x50\x80" + n.to_bytes(4, "big")
        out.append(_packet(AUDIO, counters, sound, start=True))
    return b"".join(out)


def stamps(data: bytes, pid: int) -> list[int]:
    return [stamp(data, o) for o in range(0, len(data) - 187, 188)
            if (data[o + 1] & 0x1F) << 8 | data[o + 2] == pid and data[o + 1] & 0x40]


def breaks(data: bytes) -> int:
    """Ruptures des compteurs de paquets : ce qu'un lecteur prend pour des données perdues."""
    seen, found = {}, 0
    for o in range(0, len(data) - 187, 188):
        pid = (data[o + 1] & 0x1F) << 8 | data[o + 2]
        if pid not in (VIDEO, AUDIO):
            continue
        counter = data[o + 3] & 15
        found += pid in seen and (seen[pid] + 1) & 15 != counter
        seen[pid] = counter
    return found


class RaccordTests(unittest.TestCase):
    def splice(self, sent: bytes, following: bytes, *, same: bool, block: int = 188 * 7) -> bytes:
        raccord = Raccord(Tail(Tables.find(sent), sent), same_source=same)
        out = b"".join(raccord.feed(following[i:i + block]) for i in range(0, len(following), block))
        self.assertTrue(raccord.joined)
        return sent + out

    def check(self, data: bytes, frames: int) -> None:
        for pid in (VIDEO, AUDIO):
            values = stamps(data, pid)
            self.assertEqual({diff(b, a) for a, b in zip(values, values[1:])}, {FRAME}, "ni trou, ni retour en arrière")
        self.assertEqual(len(stamps(data, VIDEO)), frames)
        self.assertEqual(breaks(data), 0)

    def test_same_channel_resumes_at_the_exact_packet(self):
        whole = live(0, 100)
        for cut in range(0, 9):                        # coupé n'importe où dans une image
            sent = whole[:188 * (400 + cut)]
            data = self.splice(sent, live(20, 100), same=True)
            self.check(data, 100)

    def test_missing_part_is_joined_on_a_full_picture(self):
        self.check(self.splice(live(0, 50), live(63, 120), same=True), 50 + 50)      # reprise à l'image complète 70

    def test_backup_with_another_clock(self):
        self.check(self.splice(live(0, 50), live(3, 60, base=7_000_000_000), same=False), 50 + 50)

    def test_backup_is_judged_only_once_fully_received(self):
        """Paquet par paquet : l'image arrive avant le son, ou coupée au milieu de sa description."""
        big = b"\x64\x00\x1f\xac" + bytes(range(1, 180)) * 2          # description à cheval sur plusieurs paquets
        for size in (b"\x64\x00\x1f\xac", big):
            for block in (188, 188 * 2, 188 * 64):                     # le secours commence par une image complète
                self.check(self.splice(live(0, 50, size=size), live(10, 60, base=7_000_000_000, size=size),
                                       same=False, block=block), 100)
        sent = live(0, 50, size=big)
        raccord = Raccord(Tail(Tables.find(sent), sent), same_source=False)
        other = live(10, 60, size=big[:-1] + b"\x07")
        with self.assertRaises(Incompatible):
            for at in range(0, len(other), 188):
                self.assertEqual(raccord.feed(other[at:at + 188]), b"")

    def test_clock_wrap(self):
        base = (1 << 33) - 20 * FRAME
        self.check(self.splice(live(0, 15, base=base), live(5, 60, base=base), same=True), 60)

    def test_other_size_or_tracks_is_refused(self):
        with self.assertRaises(Incompatible):
            self.splice(live(0, 50), live(0, 60, size=b"\x4d\x00\x28\xac"), same=False)
        other = live(0, 60).replace(_pmt_pkt(), _pmt_pkt(streams=[(0x24, VIDEO), (0x0F, AUDIO)]))
        with self.assertRaises(Incompatible):
            self.splice(live(0, 50), other, same=False)


class PatienceTests(unittest.TestCase):
    def test_silence_is_judged_by_what_the_tv_can_still_play(self):
        clock = LiveClock()
        self.assertEqual(clock.patience(4, 0), 4)
        clock.feed(live(0, 125), 100.0, 0.0)               # 10 s de vidéo en deux blocs, le premier compte aussi
        self.assertAlmostEqual(clock.lead(100.0), 5, delta=0.1)
        clock.feed(live(125, 250), 100.1, 0.0)
        self.assertAlmostEqual(clock.lead(100.1), 10, delta=0.3)
        self.assertGreater(clock.patience(4, 100.1), 8)
        self.assertEqual(clock.patience(4, 109.9), 4)       # réserve épuisée : une vraie panne est vue vite

    def test_usual_gap_is_learned(self):
        clock = LiveClock()
        clock.feed(live(0, 5), 100.0, 0.0)
        clock.feed(live(5, 10), 108.0, 8.0)
        self.assertGreaterEqual(clock.patience(4, 108.0), 12)

    def test_sound_watch_ignores_the_silence_between_two_bursts(self):
        detector, now, n = TsFreezeDetector(freeze_seconds=10, low_bitrate_seconds=60, sample_interval=0.0), 100.0, 0
        for _ in range(6):                                  # 12 s de vidéo d'un coup, puis 12 s de silence
            data = live(n, n + 300)
            for at in range(0, len(data), 188 * 50):
                self.assertEqual(detector.feed(data[at:at + 188 * 50], now=now), "")
                now += 0.002
            n, now = n + 300, now + 12


class CutProvider(BaseHTTPRequestHandler):
    """Direct qui coupe, se tait ou refuse. L'heure du direct avance même quand personne ne regarde."""
    opened: list[str] = []
    refuse = 0
    started = 0.0

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path.startswith("/live/"):
            self.send_response(302)
            self.send_header("Location", "/video/" + self.path.rsplit("/", 1)[-1])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        cls, sid = type(self), self.path.rsplit("/", 1)[-1].split(".")[0]
        cls.opened.append(sid)
        if cls.refuse > 0 and sid == "5":
            cls.refuse -= 1
            self.send_error(458)
            return
        if sid == "6" and cls.opened.count("6") > 1:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        first = sent = int((time.monotonic() - cls.started) * 25) + 25
        options = {"7": {"base": 5_000_000_000}, "8": {"size": b"\x4d\x00\x28\xac"}}.get(sid, {})
        begin = time.monotonic()
        try:
            while time.monotonic() - begin < 8:
                age = time.monotonic() - begin
                if sid in ("1", "6", "9") and age > 1.2:   # le fournisseur raccroche
                    return
                if sid == "2" and int(age / 1.5) % 2:      # rien pendant 1,5 s sur 3, rattrapé d'un coup ensuite
                    time.sleep(0.02)
                    continue
                due = first + int((age + 3) * 25)
                if due > sent:
                    self.wfile.write(live(sent, due, **options))
                    sent = due
                time.sleep(0.02)
        except OSError:
            pass


class EndToEndTests(StackTestCase):
    @classmethod
    def setUpClass(cls):
        cls.provider = ThreadingHTTPServer(("127.0.0.1", 0), CutProvider)
        cls.provider.daemon_threads = True
        cls.provider_url = f"http://127.0.0.1:{cls.provider.server_address[1]}"
        threading.Thread(target=cls.provider.serve_forever, daemon=True).start()

    def setUp(self):
        CutProvider.opened, CutProvider.refuse, CutProvider.started = [], 0, time.monotonic()
        self.tmp = tempfile.TemporaryDirectory()
        self.stack = self.make_stack(failover_stall_seconds=1.0, failover_mode="reconnect", max_connections=9)

    def watch(self, path: str, seconds: float) -> tuple[bytes, bool]:
        """``(reçu, la TV a été déconnectée)``"""
        data, begin = b"", time.monotonic()
        with urlopen(self.stack.proxy_base + path, timeout=10) as tv:
            while time.monotonic() - begin < seconds:
                block = tv.read1(65536)
                if not block:
                    return data, True
                data += block
        return data[:len(data) // 188 * 188], False

    def check(self, data: bytes) -> None:
        for pid in (VIDEO, AUDIO):
            values = stamps(data, pid)
            self.assertEqual({diff(b, a) for a, b in zip(values, values[1:])}, {FRAME})
        self.assertEqual(breaks(data), 0)

    def test_provider_cut_is_invisible_without_backup(self):
        data, cut = self.watch("/stream/1.ts", 3.5)
        self.assertFalse(cut)
        self.assertGreaterEqual(CutProvider.opened.count("1"), 3)
        self.check(data)
        time.sleep(0.4)
        self.assertGreaterEqual(self.stack.streams.history()[0]["resumes"], 2)
        self.assertGreater(self.stack.streams.history()[0]["open_ms"], 0)

    def test_bursts_never_trigger_the_failover(self):
        data, cut = self.watch("/stream/2.ts?alt=3", 6.5)
        self.assertFalse(cut)
        self.assertEqual(CutProvider.opened, ["2"])
        self.check(data)

    def test_dead_version_continues_on_the_backup(self):
        data, cut = self.watch("/stream/6.ts?alt=7", 4)
        self.assertFalse(cut)
        self.assertEqual(CutProvider.opened[-1], "7")
        self.check(data)
        self.assertEqual(self.stack.proxy.RequestHandlerClass.failover_memory["6"]["sid"], "7")

    def test_other_format_makes_the_tv_reconnect_on_the_backup(self):
        data, cut = self.watch("/stream/6.ts?alt=8", 6)
        self.assertTrue(cut)
        self.check(data)
        _, cut = self.watch("/stream/6.ts?alt=8", 1)
        self.assertEqual((cut, CutProvider.opened[-1]), (False, "8"))

    def test_late_release_does_not_change_the_version(self):
        """Refus répétés juste après un zapping : la chaîne demandée, pas une autre version (« 302 » d'urllib)."""
        CutProvider.refuse = 5
        self.stack.streams.note_freed("1")
        data, cut = self.watch("/stream/5.ts?alt=3", 6)
        self.assertFalse(cut)
        self.assertEqual(set(CutProvider.opened), {"5"})
        self.assertTrue(data)

    def test_own_connection_still_busy_is_a_short_pause(self):
        CutProvider.refuse = 99
        with mock.patch.object(self.stack.streams, "freed_ago", return_value=9.0):   # fermée il y a 9 s
            status, _, headers = self.get(self.stack.proxy_base + "/stream/5.ts")
        self.assertEqual(status, 503)
        self.assertEqual(int(headers["Retry-After"]), server.OWN_BUSY_PAUSE)


class CatalogRefreshTests(StackTestCase):
    def test_zapping_does_not_wait_for_a_new_catalogue(self):
        emulator, api = self.stack.proxy.RequestHandlerClass.emulator, self.stack.api
        api.catalog()
        device = {"id": "tv", "username": "tv", "playlist": ""}
        sid = api.kind_state("live").items[0]["stream_id"]
        self.assertTrue(emulator.allows(device, "live", sid))
        gate = threading.Event()
        from app import xtream_emu
        real = xtream_emu.select_items

        def slow(*args):
            gate.wait(5)
            return real(*args)

        with mock.patch.object(xtream_emu, "select_items", slow):
            api.catalog(refresh=True)
            begin = time.monotonic()
            self.assertTrue(emulator.allows(device, "live", sid))
            self.assertEqual(emulator.stream_plan(device, sid)[0], [sid])
            self.assertLess(time.monotonic() - begin, 1)
            gate.set()
        self.assertFalse(emulator.allows(device, "live", "999999"))

    def test_big_lists_are_read_like_json(self):
        rows = [{"stream_id": i, "name": f"Chaîne \"{i}\" é, [x]", "ids": [i, None, 1.5], "vide": {}} for i in range(20_000)]
        for text in (json.dumps(rows), json.dumps(rows, ensure_ascii=False, indent=1), "[" + " " * 1_100_000 + "]",
                     json.dumps(rows[:3])):
            self.assertEqual(loads_gently(text.encode()), json.loads(text))
        for bad in (json.dumps(rows)[:-1], json.dumps(rows) + "x", json.dumps(rows)[:-1] + ",]"):
            with self.assertRaises(ValueError):
                loads_gently(bad.encode())


class SocketTests(unittest.TestCase):
    def test_buffers_are_left_to_the_system(self):
        with socket.socket() as sock, socket.socket() as untouched:
            tune_stream_socket(sock)
            for option in (socket.SO_RCVBUF, socket.SO_SNDBUF):
                self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, option),
                                 untouched.getsockopt(socket.SOL_SOCKET, option))


if __name__ == "__main__":
    unittest.main()

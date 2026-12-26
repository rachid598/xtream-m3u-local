"""Direct complet, coupures brèves du son et comptage lors d'une reconnexion."""
import time
import unittest
from types import SimpleNamespace
from urllib.request import Request, urlopen

from app.audio import AudioContinuity
from app.server import Handler
from app.streams import StreamManager, TsFreezeDetector
from . import test_v420 as fixture
from .helpers import StackTestCase
from .test_v420 import AUDIO, live


def broken_audio(losses, *, renumber=False, reset=False):
    out = bytearray()
    data = live(0, 250)
    n = cc = 0
    boundary = False
    for off in range(0, len(data), 188):
        packet = bytearray(data[off:off + 188])
        if (packet[1] & 31) * 256 + packet[2] == AUDIO:
            n += 1
            if n in losses:
                boundary = True
                continue
            if reset and boundary:
                packet[5] |= 0x80
            boundary = False
            if renumber:
                packet[3] = packet[3] & 240 | cc % 16
                cc += 1
        out.extend(packet)
    return bytes(out)


class AudioTests(unittest.TestCase):
    def detect(self, data, size=17371):
        d = TsFreezeDetector()
        for i in range(0, len(data), size):
            if d.feed(data[i:i + size], now=10 + i / 60000):
                break
        return d

    def test_periodic_loss_with_video_and_read_boundaries(self):
        for size in (1019, 65536, 188 * 93):
            d = self.detect(broken_audio({51, 101, 151}), size)
            self.assertEqual(d.reason, 'audio-gaps')
            self.assertFalse(d.audio_video_progress)

    def test_audio_timestamps_detect_missing_groups_despite_renumbering(self):
        d = self.detect(broken_audio({a + n for a in (51, 101, 151) for n in range(4)}, renumber=True))
        self.assertEqual(d.reason, 'audio-gaps')
        self.assertEqual(d.audio.gap_ms, 160)

    def test_normal_bursts_clock_wrap_single_loss_and_discontinuity(self):
        for raw in (live(0, 250, base=(1 << 33) - 36_000), broken_audio({42}),
                    broken_audio({51, 101, 151}, reset=True)):
            self.assertEqual(self.detect(raw).reason, '')

    def test_no_inference_for_unknown_or_multiple_tracks(self):
        d = TsFreezeDetector()
        d.feed(live(0, 25), now=1)
        d.audio_pids.add(AUDIO + 1)
        self.assertFalse(d.feed(broken_audio({51, 101, 151}), now=2))
        self.assertIsNone(d.audio.pid)
        a = AudioContinuity()
        self.assertFalse(a.feed(b'\x47' * 65536, None))
        self.assertFalse(a.tail)

    def test_no_stale_success_during_audio_failure(self):
        s = StreamManager(lambda _: 3).acquire(kind='live', item_id='1', client='tv')
        s.confirm_source('1')
        s.observe_media(self.detect(live(0, 80)))
        self.assertTrue(s.av_verified)
        s.observe_media(self.detect(broken_audio({51, 101, 151})))
        self.assertFalse(s.av_verified)

    def test_count_after_data_only_and_only_for_valid_new_source(self):
        for source, expected in [('1', 0), ('2', 1)]:
            s = StreamManager(lambda _: 3).acquire(kind='live', item_id='1', client='tv')
            s.set_versions(['1', '2'])
            s.reconnect_from = ('1', '1')
            s.trying(source, '1')
            self.assertEqual(s.switches, 0)
            s.confirm_source(source)
            s.confirm_source(source)
            self.assertEqual(s.switches, expected)
            self.assertFalse(s.av_verified)

    def test_only_unconditional_full_live_is_buffered(self):
        for headers, partial in [({}, False), ({'Range':'bytes=0-'}, False), ({'Range':'BYTES=0-'}, False),
                                 ({'Range':'bytes=3-'}, True), ({'Range':'bytes=0-23'}, True),
                                 ({'Range':'bytes=0-', 'If-Range':'previous'}, True)]:
            self.assertEqual(Handler._partial_live(SimpleNamespace(headers=headers)), partial)


class FullRangeTests(StackTestCase):
    def test_range_zero_absorbs_bursts(self):
        # Même serveur synthétique que la 4.2, avec une pause de 1,5 s et une réserve de 3 s.
        provider = fixture.ThreadingHTTPServer(('127.0.0.1', 0), fixture.CutProvider)
        provider.daemon_threads = True
        fixture.threading.Thread(target=provider.serve_forever, daemon=True).start()
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        fixture.CutProvider.opened, fixture.CutProvider.started = [], time.monotonic()
        self.provider_url = 'http://127.0.0.1:' + str(provider.server_port)
        stack = self.make_stack(failover_stall_seconds=1.0, failover_mode='reconnect', share_streams=True)
        req = Request(stack.proxy_base + '/stream/2.ts?alt=3', headers={'Range': 'bytes=0-'})
        start = time.monotonic()
        with urlopen(req, timeout=7) as tv:
            while time.monotonic() - start < 3.6:
                self.assertTrue(tv.read1(65536))
        self.assertEqual([x for x in fixture.CutProvider.opened if x.isdigit()], ['2'])

    def test_reconnect_attributes_change_to_next_session(self):
        stack = self.make_stack(failover_stall_seconds=1.0, failover_mode='reconnect')
        url = stack.proxy_base + '/stream/60.ts?alt=61'
        self.assertEqual(self.get(url)[1], b'A' * 4096)
        self.assertTrue(self.get(url)[1].startswith(b'B'))
        self.assertEqual(stack.streams.history()[0]['switches'], 1)
        self.assertEqual(stack.streams.history()[0]['playback']['version'], 2)

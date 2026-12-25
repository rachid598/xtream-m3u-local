"""Tests v3.47.2 : la bascule automatique surveille aussi le son (absent, ou décalé de l'image)."""
from __future__ import annotations

import unittest

from app.streams import TsFreezeDetector

from .test_v341 import _audio_pkt, _encode_pts, _pat_pkt, _pmt_pkt, _ts_pkt, _video_pes_pkt


def sound(pts: int, stream_id: int = 0xC0) -> bytes:
    head = bytes([0, 0, 1, stream_id, 0, 0, 0x80, 0x80, 5])
    return _ts_pkt(0x0101, head + _encode_pts(pts), pusi=True)


class SoundWatchTests(unittest.TestCase):
    def play(self, audio, *, seconds: float = 40, pmt: bytes = b"", sample: float = 0.0) -> tuple[str, float]:
        """Joue ``seconds`` s par blocs de 0,5 s ; ``audio(t)`` donne les paquets son. Retourne (raison, instant)."""
        det = TsFreezeDetector(freeze_seconds=20, low_bitrate_seconds=22, sample_interval=sample)
        for step in range(int(seconds * 2)):
            t = step / 2
            chunk = (_pat_pkt() + (pmt or _pmt_pkt()) + _video_pes_pkt(pts=int((100 + t) * 90000)) + _ts_pkt(0x0100) * 200 + audio(t))
            if det.feed(chunk, now=1000 + t):
                return det.reason, t
        return "", seconds

    def test_healthy_sound_never_switches(self):
        self.assertEqual(self.play(lambda t: sound(int((100 + t) * 90000)))[0], "")
        self.assertEqual(self.play(lambda t: sound(int((98.5 + t) * 90000)), sample=0.35)[0], "")  # écart normal
        self.assertEqual(self.play(lambda t: _audio_pkt())[0], "")                                   # sans horloge lisible

    def test_sound_that_disappears_switches_after_ten_seconds(self):
        # Un flux sain n'est lu qu'en partie : le dernier son vu peut dater de 2 s (d'où 8 à 10 s de silence réel).
        for sample in (0.0, 0.35):
            reason, at = self.play(lambda t: sound(int((100 + t) * 90000)) if t < 8 else b"", sample=sample)
            self.assertEqual(reason, "no-audio")
            self.assertLess(at, 19)
            self.assertGreaterEqual(at, 16)

    def test_short_silence_and_silent_channels_are_left_alone(self):
        self.assertEqual(self.play(lambda t: b"" if 8 < t < 15 else sound(int((100 + t) * 90000)))[0], "")
        self.assertEqual(self.play(lambda t: b"")[0], "")            # jamais eu de son : rien de cassé
        self.assertEqual(self.play(lambda t: b"", pmt=_pmt_pkt(streams=[(0x1B, 0x0100)]))[0], "")

    def test_sound_far_from_the_picture_switches(self):
        reason, at = self.play(lambda t: sound(int((100 + t - (8 if t > 5 else 0)) * 90000)))
        self.assertEqual(reason, "audio-shift")
        self.assertLess(at, 17)
        self.assertEqual(self.play(lambda t: sound(int((100 + t - (8 if 5 < t < 12 else 0)) * 90000)))[0], "")  # coupure pub

    def test_clock_wrap_is_not_a_shift(self):
        det = TsFreezeDetector(freeze_seconds=20, low_bitrate_seconds=22, sample_interval=0.0)
        start = (1 << 33) - 90000 * 10
        for step in range(80):
            pts = start + step * 45000
            chunk = _pat_pkt() + _pmt_pkt() + _video_pes_pkt(pts=pts) + _ts_pkt(0x0100) * 200 + sound(pts - 90000)
            self.assertEqual(det.feed(chunk, now=1000 + step / 2), "")

    def test_ac3_is_known_from_the_programme_table_and_subtitles_are_not_sound(self):
        ac3 = _pmt_pkt(streams=[(0x1B, 0x0100), (0x81, 0x0101)])
        self.assertEqual(self.play(lambda t: sound(int((100 + t) * 90000), 0xBD) if t < 8 else b"", pmt=ac3)[0], "no-audio")
        subtitles = _pmt_pkt(streams=[(0x1B, 0x0100), (0x06, 0x0101)])
        self.assertEqual(self.play(lambda t: sound(int((100 + t) * 90000), 0xBD) if t < 8 else b"", pmt=subtitles)[0], "")

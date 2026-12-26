"""Continuité du direct MPEG-TS, avant sous-échantillonnage et sans décodage."""
from __future__ import annotations

from collections import deque
from statistics import median

from .raccord import PACKET, SECOND, diff, stamp


class VideoContinuity:
    """Les ruptures se mesurent sur l'horloge du programme, pas au rythme des lectures HTTP."""

    def __init__(self):
        self.tracks = None
        self.tail = b""
        self.observation = None
        self._reset()

    def _reset(self):
        self.cc = self.video = self.audio = None
        self.loss = False
        self.frames = 0
        self.holes = deque(maxlen=3)
        self.samples = deque(maxlen=12)
        self.baseline = None
        self.drift_at = None
        self.gap_ms = 0

    def _picture(self, value):
        previous, self.video = self.video, value
        lost, self.loss = self.loss, False
        if previous is None:
            return ""
        step = diff(value, previous)
        # DTS si présent. Le PTS peut reculer de quelques images en présence d'images B.
        if step < -SECOND or step > 5 * SECOND:
            self._reset()
            return ""
        if 0 < step < SECOND // 8:
            self.frames = min(self.frames + 1, 25)
        if self.frames < 20 or not (lost or step >= SECOND * 3 // 5):
            return ""
        if self.holes and diff(value, self.holes[-1]) < SECOND // 2:
            return ""
        self.holes.append(value)
        self.gap_ms = max(0, step // 90) if step >= SECOND * 3 // 5 else 0
        self.observation = ("video-gap", self.gap_ms) if self.gap_ms else ("video-loss", None)
        if len(self.holes) == 3 and diff(value, self.holes[0]) <= 12 * SECOND:
            return "video-gaps"
        return ""

    def _sound(self, value):
        # Mesurer au passage des PES audio pour éviter les effets du découpage HTTP.
        # L'écart absolu dépend du multiplexage. Apprendre un écart stable par source.
        if self.video is None or self.frames < 20:
            return ""
        if self.audio is not None and 0 <= diff(value, self.audio) < SECOND // 3:
            return ""
        if self.audio is not None and abs(diff(value, self.audio)) > 2 * SECOND:
            self.drift_at = None
        self.audio = value
        offset = diff(value, self.video)
        if self.baseline is None:
            self.samples.append(offset)
            if len(self.samples) == 12 and max(self.samples) - min(self.samples) < SECOND // 2:
                self.baseline = median(self.samples)
            return ""
        delta = offset - self.baseline
        if abs(delta) < SECOND * 3 // 4:
            self.drift_at = None
        elif self.drift_at is None or self.drift_at[1] != (delta > 0):
            self.drift_at = (value, delta > 0)
        elif diff(value, self.drift_at[0]) >= 10 * SECOND:
            self.gap_ms = int(abs(delta) / 90)
            return "audio-shift"
        return ""

    def feed(self, chunk, video, audio):
        self.observation = None
        if self.tracks != (video, audio):
            self._reset()
            self.tracks = video, audio
            self.tail = b""
        if video is None:
            return ""
        data = self.tail + chunk
        pos = 0
        end = len(data) - PACKET
        while pos <= end:
            if data[pos] != 0x47:
                self._reset()
                pos = data.find(b"\x47", pos + 1)
                if pos < 0:
                    self.tail = b""
                    return ""
                continue
            i = pos
            pos += PACKET
            pid = (data[i + 1] & 31) << 8 | data[i + 2]
            if pid != video and pid != audio:
                continue
            flags = data[i + 3]
            if flags & 0xC0 or (flags & 0x20 and data[i + 4] and data[i + 5] & 0x80):
                self._reset()
                continue
            if not flags & 0x10:
                continue
            if pid == video:
                cc = flags & 15
                if self.cc is not None and cc != self.cc and cc != (self.cc + 1) & 15:
                    self.loss = True
                self.cc = cc
                if data[i + 1] & 0x80:
                    self.loss = True
                    continue
            if data[i + 1] & 0x40:
                value = stamp(data, i)
                if value is not None:
                    reason = self._picture(value) if pid == video else self._sound(value)
                    if reason:
                        self.tail = b""
                        return reason
        self.tail = data[pos:]
        return ""

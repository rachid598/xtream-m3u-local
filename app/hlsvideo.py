"""Observer le MPEG-TS en clair sans décodeur ni conservation des segments HLS."""
from __future__ import annotations

from collections import deque

from .raccord import PACKET, SECOND, Tables, diff, stamp
from .video import VideoRepetition


class SegmentVideo:
    """Un analyseur par réponse. Des téléchargements parallèles ne partagent jamais un compteur TS."""

    def __init__(self):
        self.video = None
        self.buffer = b""
        self.disabled = self.loop = False
        self.first = self.last = None
        self.normal = 0
        self.gaps = deque(maxlen=32)
        self.repetition = VideoRepetition()

    def feed(self, chunk, now):
        if self.disabled or self.loop:
            return
        data = self.buffer + chunk
        if self.video is None:
            if len(data) < 3 * PACKET:
                self.buffer = data
                return
            if not all(data[i] == 0x47 for i in (0, PACKET, 2 * PACKET)):
                self.disabled = True
                return
            tables = Tables.find(data[:128 * 1024])
            if not tables or not tables.of("video"):
                if len(data) >= 128 * 1024:
                    self.disabled = True
                else:
                    self.buffer = data
                return
            self.video = tables.of("video")[0][0]
        end = len(data) // PACKET * PACKET
        self.buffer = data[end:]
        for i in range(0, end, PACKET):
            if data[i] != 0x47:
                self.disabled = True
                return
            if ((data[i + 1] & 31) << 8 | data[i + 2]) != self.video:
                continue
            flags = data[i + 3]
            if flags & 0xC0 or data[i + 1] & 0x80:
                self.disabled = True
                return
            if flags & 0x20 and data[i + 4] and data[i + 5] & 0x80:
                self.first = self.last = None
                self.normal = 0
                self.gaps.clear()
                self.repetition = VideoRepetition()
            if not flags & 0x10:
                continue
            value = stamp(data, i) if data[i + 1] & 0x40 else None
            if value is not None:
                if self.last is None:
                    self.first = value
                else:
                    step = diff(value, self.last)
                    if step < -SECOND or step > 5 * SECOND:
                        self.disabled = True
                        return
                    if 0 < step < SECOND // 8:
                        self.normal += 1
                    elif step >= 480 * 90:
                        self.gaps.append((value, step // 90))
                self.last = value
            # Un téléchargement en rafale ne permet pas de conclure à une mire accélérée.
            if self.repetition.packet(data, i, value, now) == "video-loop":
                self.loop = True
                return


class GapHistory:
    """Deux trous en 20 s ou trois en 90 s, pour une seule lecture et une seule source."""

    def __init__(self):
        self.last = None
        self.holes = deque(maxlen=3)
        self.recent = deque(maxlen=24)

    def observe(self, probe, now):
        if probe.disabled or probe.normal < 16 or probe.first is None:
            return [], ""
        key = (probe.first, probe.last)
        if key in self.recent:
            return [], ""
        self.recent.append(key)
        # Aucune comparaison de la dernière image d'un segment avec la première du suivant.
        # Un retour en arrière, une discontinuité ou un saut de lecteur rompt la série.
        if self.last is not None and not 0 <= diff(probe.first, self.last) <= 5 * SECOND:
            self.holes.clear()
        self.last = probe.last
        events = []
        if probe.loop:
            return events, "video-loop"
        for value, ms in probe.gaps:
            if self.holes and diff(value, self.holes[-1][0]) < SECOND // 2:
                continue
            self.holes.append((value, now))
            events.append(ms)
            for count, window in ((2, 20), (3, 90)):
                if len(self.holes) >= count:
                    first, started = self.holes[-count]
                    if diff(value, first) <= window * SECOND and now - started <= window:
                        self.holes.clear()
                        return events, "video-gaps"
        return events, ""

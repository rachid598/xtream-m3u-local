"""Continuité du son d'un direct TS, sans décoder ni conserver le programme."""
from __future__ import annotations

from collections import deque

from .raccord import PACKET, SECOND, diff, stamp


class AudioContinuity:
    """Vérifie une piste audio identifiée. Les arrivées en rafales ne modifient pas les dates du média.

    Ne jamais déduire une coupure d'une amplitude faible (un silence peut être voulu),
    d'une seule perte, ni d'une piste secondaire que la TV n'écoute peut-être pas.
    """

    def __init__(self):
        self.pid = None
        self.tail = b""
        self._reset()

    def _reset(self):
        self.previous = None
        self.cc = None
        self.packet_loss = False
        self.cadence = deque(maxlen=16)
        self.gaps = deque(maxlen=3)
        self.gap_ms = 0

    def _advance(self, pts: int) -> bool:
        prev, self.previous = self.previous, pts
        loss, self.packet_loss = self.packet_loss, False
        if prev is None:
            return False
        step = diff(pts, prev)
        if step == 0:
            return False
        if step < 0 or step > 2 * SECOND:
            self._reset()  # changement d'horloge
            return False
        # Un PES peut contenir plusieurs trames. Apprendre sa cadence propre.
        # Ne comparer des dates seules que si cette cadence est très régulière.
        normal = self.cadence[0] if self.cadence else step
        regular = (len(self.cadence) >= 10 and max(self.cadence) - min(self.cadence) < SECOND // 200)
        missing = step - normal
        hole = regular and normal <= SECOND // 4 and missing >= max(SECOND // 10, normal * 2)
        if not (loss or hole):
            self.cadence.append(step)
            return False
        # Plusieurs paquets perdus dans la même rafale ne font qu'un incident.
        if self.gaps and diff(pts, self.gaps[-1]) < SECOND // 2:
            return False
        self.gaps.append(pts)
        self.gap_ms = max(0, missing // 90) if regular else 0
        return len(self.gaps) == 3 and diff(pts, self.gaps[0]) <= 12 * SECOND

    def feed(self, chunk: bytes, pid: int | None) -> bool:
        if self.pid != pid:
            self._reset()
            self.pid, self.tail = pid, b""
        if pid is None:
            return False
        buf = self.tail + chunk
        off = 0
        while off + PACKET <= len(buf):
            if buf[off] != 0x47:
                # Une lecture HTTP peut commencer au milieu d'un paquet.
                self._reset()
                off = buf.find(b"\x47", off + 1)
                if off == -1:
                    self.tail = b""
                    return False
                continue
            pos = off
            off += PACKET
            if (buf[pos + 1] & 31) << 8 | buf[pos + 2] != pid:
                continue
            flags = buf[pos + 3]
            if flags & 0xC0 or (flags & 0x20 and buf[pos + 4] and buf[pos + 5] & 0x80):
                self._reset()  # piste brouillée ou discontinuité explicitement annoncée
                continue
            if not flags & 0x10:
                continue
            cc = flags & 15
            if self.cc is not None and cc not in (self.cc, (self.cc + 1) & 15):
                self.packet_loss = True
            self.cc = cc
            if buf[pos + 1] & 0x80:
                self.packet_loss = True
                continue
            if buf[pos + 1] & 0x40:
                pts = stamp(buf, pos)
                if pts is not None and self._advance(pts):
                    self.tail = b""
                    return True
        self.tail = buf[off:]
        return False

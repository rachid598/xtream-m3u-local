"""Raccord d'un direct MPEG-TS après une coupure du fournisseur, sans déconnecter la TV.

Recoller deux flux bout à bout décale ou coupe le son : leurs horloges, leurs numéros de pistes et leurs tables
diffèrent. Ici, le nouveau flux est repris à l'image et au son qui suivent exactement les derniers envoyés :

* même horloge (même version rouverte) : ce que la TV a déjà reçu est sauté, la suite est envoyée telle quelle ;
* autre horloge (version de secours, encodeur relancé) : reprise sur une image complète, horodatages décalés pour
  continuer ceux de la TV, tables et numéros de pistes d'origine conservés ;
* pistes différentes (H.264 contre HEVC, AAC contre AC-3…) : ``Incompatible``. La TV doit alors se reconnecter.
"""
from __future__ import annotations

PACKET = 188
WRAP = 1 << 33                  # horodatages sur 33 bits, à 90 kHz
SECOND = 90000
FRAME = 3600                    # une image à 25 i/s
SAME_CLOCK = 90 * SECOND        # au-delà, ce n'est plus la même horloge
SMALL_GAP = SECOND // 5

VIDEO_TYPES = frozenset({0x01, 0x02, 0x10, 0x1B, 0x24, 0x42, 0xEA})
AUDIO_TYPES = frozenset({0x03, 0x04, 0x0F, 0x11, 0x81, 0x84, 0x87})   # MP2, AAC, AC-3, E-AC-3
AUDIO_TAGS = frozenset({0x6A, 0x7A, 0x7B, 0x7C})   # données privées (type 0x06) : AC-3, E-AC-3, DTS, AAC


class Incompatible(Exception):
    """Les pistes du nouveau flux ne peuvent pas continuer celles de la TV."""


def diff(a: int, b: int) -> int:
    """``a - b`` sur l'horloge circulaire de 33 bits."""
    d = (a - b) % WRAP
    return d - WRAP if d >= WRAP // 2 else d


def payload(data: bytes, off: int) -> int:
    """Début des données utiles d'un paquet (``off + 188`` s'il n'en a pas)."""
    afc = (data[off + 3] >> 4) & 3
    if not afc & 1:
        return off + PACKET
    return min(off + PACKET, off + 5 + data[off + 4]) if afc & 2 else off + 4


def _stamp(data: bytes, pos: int) -> int:
    return (((data[pos] & 0x0E) << 29) | (data[pos + 1] << 22) | ((data[pos + 2] & 0xFE) << 14)
            | (data[pos + 3] << 7) | (data[pos + 4] >> 1))


def _write_stamp(data: bytearray, pos: int, value: int) -> None:
    data[pos] = (data[pos] & 0xF1) | ((value >> 29) & 0x0E)
    data[pos + 1] = (value >> 22) & 0xFF
    data[pos + 2] = ((value >> 14) & 0xFE) | 1
    data[pos + 3] = (value >> 7) & 0xFF
    data[pos + 4] = ((value << 1) & 0xFE) | 1


def _stamps(data: bytes, off: int) -> tuple[int, int]:
    """Positions du PTS et du DTS d'un paquet qui commence une image ou un son (0 : absent)."""
    if not data[off + 1] & 0x40:
        return 0, 0
    pos = payload(data, off)
    if pos + 14 > off + PACKET or data[pos] or data[pos + 1] or data[pos + 2] != 1 or data[pos + 6] & 0xC0 != 0x80:
        return 0, 0
    flags = data[pos + 7] >> 6
    if not flags & 2:
        return 0, 0
    return pos + 9, pos + 14 if flags == 3 and pos + 19 <= off + PACKET else 0


def stamp(data: bytes, off: int) -> int | None:
    """Instant de décodage (DTS, sinon PTS) d'un paquet qui commence une image ou un son."""
    pts, dts = _stamps(data, off)
    return _stamp(data, dts or pts) if pts else None


def pcr(data: bytes, off: int) -> int | None:
    """Horloge du programme (90 kHz) portée par ce paquet."""
    if data[off + 3] & 0x20 and data[off + 4] >= 7 and data[off + 5] & 0x10:
        return ((data[off + 6] << 25) | (data[off + 7] << 17) | (data[off + 8] << 9)
                | (data[off + 9] << 1) | (data[off + 10] >> 7))
    return None


def last_pcr(data: bytes) -> int | None:
    """Dernière horloge d'un bloc aligné."""
    for off in range(len(data) - PACKET, -1, -PACKET):
        if data[off + 3] & 0x20:
            value = pcr(data, off)
            if value is not None:
                return value
    return None


def first_pcr(data: bytes) -> int | None:
    return next((value for off in range(0, len(data) - PACKET + 1, PACKET) if (value := pcr(data, off)) is not None), None)


def is_key(data: bytes, off: int, stream_type: int) -> bool:
    """Ce paquet commence-t-il une image complète (décodable sans les précédentes) ?"""
    if not data[off + 1] & 0x40:
        return False
    if data[off + 3] & 0x20 and data[off + 4] and data[off + 5] & 0x40:
        return True                                         # l'encodeur l'annonce
    pos, end = payload(data, off), off + PACKET
    if pos + 9 >= end:
        return False
    pos += 9 + data[pos + 8]
    while True:
        pos = data.find(b"\x00\x00\x01", pos, end)
        if pos < 0 or pos + 3 >= end:
            return False
        code = data[pos + 3]
        if stream_type == 0x1B and code & 0x1F in (5, 7):
            return True
        if stream_type == 0x24 and 16 <= (code >> 1) & 0x3F <= 34 and (code >> 1) & 0x3F not in (22, 23) \
                and ((code >> 1) & 0x3F <= 21 or (code >> 1) & 0x3F >= 32):
            return True
        if stream_type in (1, 2) and code == 0xB3:
            return True
        pos += 3


class Tables:
    """Pistes d'un programme, lues dans ses paquets PAT et PMT."""

    def __init__(self, pat: bytes, pmt: bytes):
        self.pat, self.pmt = pat, pmt
        self.pmt_pid = ((pmt[1] & 0x1F) << 8) | pmt[2]
        self.tracks: list[tuple[int, str, int]] = []         # (piste, "video"/"audio"/"", type)
        pos = payload(pmt, 0)
        pos += 1 + pmt[pos] if pos < PACKET else 0
        if not pmt[1] & 0x40 or pos + 12 > PACKET or pmt[pos] != 2:
            raise ValueError("PMT illisible")
        end = pos + 3 + (((pmt[pos + 1] & 0x0F) << 8) | pmt[pos + 2]) - 4
        if end > PACKET:
            raise ValueError("PMT sur plusieurs paquets")
        self.pcr_pid = ((pmt[pos + 8] & 0x1F) << 8) | pmt[pos + 9]
        pos += 12 + (((pmt[pos + 10] & 0x0F) << 8) | pmt[pos + 11])
        while pos + 5 <= end:
            kind, pid = pmt[pos], ((pmt[pos + 1] & 0x1F) << 8) | pmt[pos + 2]
            size = ((pmt[pos + 3] & 0x0F) << 8) | pmt[pos + 4]
            info, tags, at = pmt[pos + 5:min(end, pos + 5 + size)], set(), 0
            while at + 2 <= len(info):
                tags.add(info[at])
                at += 2 + info[at + 1]
            audio = kind in AUDIO_TYPES or (kind == 6 and tags & AUDIO_TAGS)
            # Le type 0x06 couvre plusieurs codecs : c'est la balise qui les distingue.
            self.tracks.append((pid, "video" if kind in VIDEO_TYPES else "audio" if audio else "",
                                kind if kind != 6 else 0x600 + min(tags & AUDIO_TAGS, default=0)))
            pos += 5 + size

    def of(self, kind: str) -> list[tuple[int, int]]:
        return [(pid, code) for pid, k, code in self.tracks if k == kind]

    @classmethod
    def find(cls, data: bytes) -> "Tables | None":
        """Tables complètes trouvées dans un bloc aligné."""
        pat, target = b"", -1
        for off in range(0, len(data) - PACKET + 1, PACKET):
            pid = ((data[off + 1] & 0x1F) << 8) | data[off + 2]
            if pid == 0 and data[off + 1] & 0x40 and not pat:
                pos = payload(data, off)
                pos += 1 + data[pos] if pos < off + PACKET else 0
                end = min(off + PACKET, pos + 3 + (((data[pos + 1] & 0x0F) << 8) | data[pos + 2])) - 4 if pos + 3 < off + PACKET else 0
                pos += 8
                while pos + 4 <= end:
                    if data[pos] or data[pos + 1]:
                        pat, target = data[off:off + PACKET], ((data[pos + 2] & 0x1F) << 8) | data[pos + 3]
                        break
                    pos += 4
            elif pid == target and data[off + 1] & 0x40:
                try:
                    return cls(pat, data[off:off + PACKET])
                except (ValueError, IndexError):
                    return None
        return None


class Tail:
    """Où en est la TV : tables et derniers instants envoyés de chaque piste."""

    def __init__(self, tables: Tables, sent: bytes, formats: dict[int, bytes | None] | None = None):
        self.tables = tables
        self.last: dict[int, int] = {}
        self.sent: dict[int, int] = {}          # paquets déjà envoyés de cette dernière image (ou de ce dernier son)
        self.steps: dict[int, int] = {}         # durée habituelle d'un envoi de la piste
        self.counters: dict[int, int] = {}
        pids = {pid for pid, kind, _ in tables.tracks if kind}
        for off in range(0, len(sent) - PACKET + 1, PACKET):
            pid = ((sent[off + 1] & 0x1F) << 8) | sent[off + 2]
            self.counters[pid] = sent[off + 3] & 0x0F
            if pid not in pids or not sent[off + 3] & 0x10:
                continue
            value = stamp(sent, off) if sent[off + 1] & 0x40 else None
            if value is not None and (pid not in self.last or diff(value, self.last[pid]) > 0):
                if pid in self.last:
                    self.steps[pid] = diff(value, self.last[pid])
                self.last[pid], self.sent[pid] = value, 0
            if pid in self.sent:
                self.sent[pid] += 1
        self.formats = formats if formats is not None else read_formats(tables, sent)


def fingerprint(data: bytes, pid: int, code: int) -> bytes | None:
    """Ce qu'un décodeur ne relit pas en route : définition de l'image, fréquence et canaux du son."""
    for off in range(0, len(data) - PACKET + 1, PACKET):
        if ((data[off + 1] & 0x1F) << 8) | data[off + 2] != pid or not data[off + 1] & 0x40:
            continue
        pos = payload(data, off)
        if pos + 9 >= off + PACKET or data[pos] or data[pos + 1] or data[pos + 2] != 1:
            continue
        pos += 9 + data[pos + 8]
        body = bytes(data[pos:off + PACKET]) if pos < off + PACKET else b""
        if code in AUDIO_TYPES or code >= 0x600:
            if code == 0x0F and len(body) > 3 and body[0] == 0xFF:
                return bytes((body[2] & 0xFD, body[3] & 0xC0))
            if code in (3, 4) and len(body) > 3 and body[0] == 0xFF:
                return bytes((body[1] & 0xFE, body[2] & 0x0C, body[3] & 0xC0))
            return b""                                      # AC-3 et autres : le type de piste suffit
        if not is_key(data, off, code):
            continue
        for more in range(off + PACKET, min(off + 80 * PACKET, len(data) - PACKET + 1), PACKET):
            if len(body) > 700:
                break
            if ((data[more + 1] & 0x1F) << 8) | data[more + 2] == pid:
                body += bytes(data[payload(data, more):more + PACKET])
        at = 0
        while (at := body.find(b"\x00\x00\x01", at)) >= 0 and at + 4 < len(body):
            nal = body[at + 3]
            if code in (1, 2) and nal == 0xB3:
                return body[at + 4:at + 8]
            if (code == 0x1B and nal & 0x1F == 7) or (code == 0x24 and (nal >> 1) & 0x3F == 33):
                end = body.find(b"\x00\x00\x01", at + 3)
                if end < 0 and len(body) <= 700:
                    break                                   # pas encore reçu en entier : ne pas juger sur un morceau
                return body[at + 3:end if end > 0 else at + 60].rstrip(b"\x00")
            at += 3
    return None


def read_formats(tables: Tables, data: bytes) -> dict[int, bytes | None]:
    return {pid: fingerprint(data, pid, code) for pid, kind, code in tables.tracks if kind}


class LiveClock:
    """Ce qu'il reste à jouer à la TV : durée de vidéo reçue, moins le temps passé.

    Beaucoup de fournisseurs envoient le direct par paquets de plusieurs secondes : le silence entre deux paquets
    est normal. Un flux n'est en panne que si la TV n'a plus rien à jouer.
    """

    MARGIN = 1.0                # reprendre un peu avant la fin de la réserve
    MAX_PATIENCE = 20.0

    def __init__(self) -> None:
        self._pcr: int | None = None
        self._start = 0.0
        self._media = 0.0
        self._waits: list[float] = []
        self.starved = 0.0      # secondes pendant lesquelles la TV a manqué d'images

    @property
    def known(self) -> bool:
        return self._media > 0

    def feed(self, aligned: bytes, now: float, waited: float) -> None:
        """``waited`` : temps passé à attendre ce bloc chez le fournisseur."""
        if waited > 1:
            self._waits = (self._waits + [waited])[-5:]
        value = last_pcr(aligned) if aligned else None
        if value is None:
            return
        if not self._start:
            self._start = now
        if self._pcr is None:                    # tout premier bloc : lui aussi contient de la vidéo à jouer
            self._pcr = first_pcr(aligned)
        if self._pcr is not None:
            step = diff(value, self._pcr)
            if 0 < step < 30 * SECOND:
                self._media += step / SECOND
        self._pcr = value
        lead = self._media - (now - self._start)
        if lead < 0:
            self.starved -= lead
            self._start = now - self._media

    def lead(self, now: float) -> float:
        return max(0.0, self._media - (now - self._start)) if self.known else 0.0

    def patience(self, stall: float, now: float) -> float:
        """Silence toléré à partir de maintenant avant de considérer le flux comme coupé."""
        usual = max(self._waits, default=0.0) * 1.5 + 1 if self._waits else 0.0
        return max(stall, min(max(usual, self.lead(now) - self.MARGIN), self.MAX_PATIENCE))


class Raccord:
    """Transforme les blocs alignés du nouveau flux pour qu'ils suivent ``tail``. Un exemplaire par reprise."""

    MAX_WAIT_BYTES = 24 * 1024 * 1024
    FORMAT_BYTES = 2 * 1024 * 1024 // PACKET * PACKET
    KEEP_BYTES = 4 * 1024 * 1024 // PACKET * PACKET        # le son peut être rangé jusqu'à ~2 s à côté de l'image

    def __init__(self, tail: Tail, *, same_source: bool, offset: int = 0):
        self.tail, self.same_source = tail, same_source
        self.offset = offset % WRAP                         # décalage déjà appliqué à cette même source
        self.joined = False
        self._held = bytearray()
        self._new: Tables | None = None
        self._pids: dict[int, int] = {}                     # piste du nouveau flux -> piste connue de la TV
        self._waiting: dict[int, list] = {}                 # sons pas encore repris : [dernier instant, paquets à passer]
        self._skip: int | None = None                       # même image retrouvée : paquets déjà envoyés à passer
        self._pos = 0
        self._start: int | None = None                      # point de reprise trouvé, format pas encore vérifié
        self._first: int | None = None
        self._same = False
        self._jump = False
        self._seen = 0

    def _match(self) -> None:
        """Associe les pistes des deux flux, ou lève ``Incompatible``."""
        old, new = self.tail.tables, self._new
        for kind in ("video", "audio"):
            before, after = old.of(kind), new.of(kind)
            if [c for _, c in before] != [c for _, c in after[:len(before)]]:
                raise Incompatible(f"pistes {kind} différentes")
            self._pids.update({n: o for (o, _), (n, _) in zip(before, after)})
        if not old.of("video"):
            raise Incompatible("pas d'image")
        others = {(pid, code) for pid, kind, code in old.tracks if not kind}
        for pid, kind, code in new.tracks:                  # sous-titres, télétexte : gardés s'ils sont au même endroit
            if not kind and (pid, code) in others and pid not in self._pids:
                self._pids[pid] = pid
        if new.pcr_pid not in self._pids and old.pcr_pid not in self._pids.values():
            self._pids[new.pcr_pid] = old.pcr_pid
        if self._pids.get(new.pcr_pid) != old.pcr_pid:
            raise Incompatible("horloge sur une autre piste")

    def _check_format(self, data: bytes) -> bool:
        """``False`` s'il faut encore recevoir un peu de vidéo ou de son pour se prononcer."""
        for pid, code in self._new.of("video") + self._new.of("audio"):
            if pid not in self._pids:
                continue
            before, after = self.tail.formats.get(self._pids[pid]), fingerprint(data, pid, code)
            if None in (before, after) and self.same_source:
                continue
            if after is None and before is not None and len(data) < self._start + self.FORMAT_BYTES:
                return False
            if before is None or before != after:
                raise Incompatible("image ou son dans un autre format")
        return True

    def _find_start(self) -> int | None:
        """Position de l'image par laquelle reprendre, ou ``None`` s'il faut encore attendre."""
        data = self._held
        video, code = self._new.of("video")[0]
        end = self.tail.last.get(self._pids[video])
        if end is None:
            raise Incompatible("dernière image inconnue")
        while self._pos + PACKET <= len(data):
            off = self._pos
            self._pos += PACKET
            if ((data[off + 1] & 0x1F) << 8) | data[off + 2] != video:
                continue
            value = stamp(data, off) if data[off + 1] & 0x40 else None
            if value is None:
                if self._skip is not None and data[off + 3] & 0x10:
                    self._skip -= 1
                    if self._skip < 0:
                        return off                          # suite exacte de l'image entamée
                continue
            if self._first is None:
                self._first = value
                self._same = self.same_source and abs(diff(value + self.offset, end)) < SAME_CLOCK
            if self._same and not self._jump:
                ahead = diff(value + self.offset, end)
                if ahead <= 0:                              # déjà vu par la TV
                    if ahead == 0:
                        self._skip = self.tail.sent[self._pids[video]] - 1
                    continue
                if ahead <= SMALL_GAP:
                    return off
                self._jump = True                           # il manque un morceau : attendre une image complète
            if is_key(data, off, code):
                self.offset = (end + FRAME - value) % WRAP  # enchaîner sans vide
                return off
        if len(data) > 2 * self.KEEP_BYTES:
            drop = len(data) - self.KEEP_BYTES
            drop -= drop % PACKET
            del data[:drop]
            self._pos -= drop
        return None

    def feed(self, chunk: bytes) -> bytes:
        """Paquets à envoyer à la TV pour ce bloc (vide tant que le point de reprise n'est pas trouvé)."""
        if self.joined:
            return self._rewrite(chunk)
        self._seen += len(chunk)
        self._held += chunk
        if self._new is None:
            self._new = Tables.find(bytes(self._held))
            if self._new is None:
                if len(self._held) > self.KEEP_BYTES:
                    raise Incompatible("tables introuvables")
                return b""
            self._match()
        if self._start is None:
            self._start = self._find_start()
        start = self._start
        if start is None:
            if self._seen > self.MAX_WAIT_BYTES:
                raise Incompatible("aucune image complète")
            return b""
        held = bytes(self._held)
        if not self._check_format(held):
            return b""
        self._held = bytearray()
        self.joined = True
        self._waiting = {pid: [self.tail.last[self._pids[pid]], None] for pid, _ in self._new.of("audio")
                         if self._pids.get(pid) in self.tail.last}
        # Sons plus récents que la TV rangés avant l'image de reprise : gardés, le reste a déjà été joué.
        sounds = {pid for pid, _ in self._new.of("audio") if pid in self._pids}
        early = b"".join(held[off:off + PACKET] for off in range(0, start, PACKET)
                         if ((held[off + 1] & 0x1F) << 8) | held[off + 2] in sounds)
        return self._rewrite(early + held[start:])

    def _rewrite(self, chunk: bytes) -> bytes:
        out, offset, counters, pids, waiting = [], self.offset, self.tail.counters, self._pids, self._waiting
        old, new_pmt = self.tail.tables, self._new.pmt_pid
        for off in range(0, len(chunk) - PACKET + 1, PACKET):
            pid = ((chunk[off + 1] & 0x1F) << 8) | chunk[off + 2]
            target = pids.get(pid)
            if target is not None:
                if waiting and pid in waiting:
                    if not self._resumes(chunk, off, waiting[pid], target):
                        continue
                    del waiting[pid]
                packet = bytearray(chunk[off:off + PACKET])
                if offset and (packet[1] & 0x40 or packet[3] & 0x20):
                    self._shift(packet, offset)
                packet[1] = (packet[1] & 0xE0) | (target >> 8)
                packet[2] = target & 0xFF
            elif pid == 0 or pid == new_pmt:
                if pid and chunk[off + 4:off + PACKET] != self._new.pmt[4:]:
                    raise Incompatible("pistes changées par la chaîne")
                packet, target = (bytearray(old.pmt), old.pmt_pid) if pid else (bytearray(old.pat), 0)
            else:
                continue
            counter = counters.get(target, 15)
            if packet[3] & 0x10:
                counter = counters[target] = (counter + 1) & 15
            packet[3] = (packet[3] & 0xF0) | counter
            out.append(packet)
        return b"".join(out)

    def _resumes(self, chunk: bytes, off: int, state: list, target: int) -> bool:
        """Ce paquet de son est-il le premier que la TV n'a pas encore reçu ?"""
        when = stamp(chunk, off) if chunk[off + 1] & 0x40 else None
        if when is not None:
            ahead = diff(when + self.offset, state[0])
            state[1] = self.tail.sent[target] - 1 if ahead == 0 and self._same and not self._jump else None
            exact = self._same and not self._jump
            return ahead > 0 and (exact or ahead >= min(self.tail.steps.get(target, 0), SECOND // 2) - SECOND // 50)
        if state[1] is None or not chunk[off + 3] & 0x10:
            return False
        state[1] -= 1
        return state[1] < 0

    @staticmethod
    def _shift(packet: bytearray, offset: int) -> None:
        value = pcr(packet, 0)
        if value is not None:
            value = (value + offset) % WRAP
            packet[6:10] = (value >> 1).to_bytes(4, "big")
            packet[10] = (packet[10] & 0x7F) | ((value & 1) << 7)
        for pos in _stamps(packet, 0):
            if pos:
                _write_stamp(packet, pos, (_stamp(packet, pos) + offset) % WRAP)

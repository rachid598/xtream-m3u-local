"""Observation passive des directs. Jamais de requête réseau ni de fichier multimédia."""
from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from statistics import median

from .raccord import Tables, stamp, diff, SECOND, PACKET

FFMPEG = shutil.which("ffmpeg")
# Priorité au relais. Au plus deux décodeurs, une seule file bornée par lecture.
SLOTS = threading.BoundedSemaphore(2)
NUMBER = rb"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
DURATION = re.compile(rb"(freeze|silence)_duration:\s*" + NUMBER)
START = re.compile(rb"(freeze|silence)_start:\s*" + NUMBER)
FRAME = re.compile(rb"^\[Parsed_(a?)showinfo_\d+ [^]]+\]\s+n:\s*\d+ .*?\bpts_time:\s*" + NUMBER)


class Combined:
    """Intersections sur le temps du programme, même pour des fragments décodés en rafale.

    FFmpeg annonce le début d'un plan fixe avec deux secondes de retard.
    Conserver donc les silences déjà terminés. Un saut de temps efface les preuves.
    """

    def __init__(self):
        self.clocks = [None, None]
        self.windows = [deque(maxlen=20), deque(maxlen=64)]
        self.first = self.reported = None

    def begin(self, track, start):
        clock = self.clocks[track]
        if clock is None or start < clock - 3 or start > clock + 1:
            return
        self.windows[track].append([start, None])

    def finish(self, track, duration):
        spans = self.windows[track]
        if spans and spans[-1][1] is None:
            spans[-1][1] = spans[-1][0] + duration

    def advance(self, track, pts):
        last = self.clocks[track]
        if last is not None and not -.1 <= pts - last <= 1:
            self.__init__()
        self.clocks[track] = pts
        if None in self.clocks or not all(self.windows):
            return
        now = min(self.clocks)
        # Le second début peut n'être connu qu'après 2 s de confirmation.
        if self.first and now - self.first[2] > 33:
            self.first = None
        for spans in self.windows:
            while spans and spans[0][1] is not None and spans[0][1] < now - 3:
                spans.popleft()
        for vs, ve in self.windows[0]:
            for aus, aue in self.windows[1]:
                start = max(vs, aus)
                end = min(now, ve if ve is not None else now, aue if aue is not None else now)
                overlap = round(1000 * (end - start))
                if overlap < 1000 or (self.reported and (vs <= self.reported[0] or aus <= self.reported[1])):
                    continue
                reason = None
                if overlap >= 5000:
                    reason = "av-freeze"
                elif not self.first or start - self.first[2] > 30:
                    self.first = (vs, aus, start)
                elif vs > self.first[0] and aus > self.first[1]:
                    reason = "av-repeat"
                if reason:
                    self.reported = (vs, aus)
                    self.first = None
                    return reason, overlap


class Drift:
    """Comparer des médianes de temps média, jamais le délai entre deux arrivées HTTP."""

    def __init__(self):
        self.samples = deque(maxlen=32)
        self.reference = None
        self.last = self.since = None
        self.delta = None
        self.warning = False

    def add(self, video, audio):
        if self.last is not None:
            if video < self.last - 1 or video > self.last + 5:
                self.__init__()  # horloge réinitialisée
            elif video < self.last + .24:
                return
        self.last = video
        self.samples.append(round(1000 * (audio - video)))
        if len(self.samples) < 24:
            return
        current = int(median(self.samples))
        if self.reference is None:
            if median(abs(x - current) for x in self.samples) > 180:
                return
            self.reference = current
        previous = self.delta
        self.delta = current - self.reference
        if abs(self.delta) < 250:
            self.since = None
            self.warning = False
        elif self.since is None or (previous or 0) * self.delta < 0:
            self.since = video
            self.warning = False
        elif video - self.since >= 10:
            self.warning = True


class Transport:
    """Lire les dates du multiplex avant tout réordonnancement par le décodeur."""

    def __init__(self):
        self.tail = b""
        self.tracks = None
        self.video = None
        self.clock = Drift()

    def feed(self, chunk):
        data = self.tail + chunk
        if not self.tracks:
            if len(data) < 3 * PACKET:
                self.tail = data
                return
            tables = Tables.find(data[:128 * 1024])
            if not tables or not tables.of("video") or not tables.of("audio"):
                self.tail = data if len(data) < 128 * 1024 else b""
                return
            self.tracks = tables.of("video")[0][0], tables.of("audio")[0][0]
        video, audio = self.tracks
        end = len(data) // PACKET * PACKET
        self.tail = data[end:]
        for i in range(0, end, PACKET):
            if data[i] != 71:
                self.__init__()
                return
            if not data[i+1] & 64:
                continue
            pid = ((data[i+1] & 31) << 8) | data[i+2]
            if pid != audio and pid != video:
                continue
            flags = data[i+3]
            if flags & 192 or data[i+1] & 128 or (flags & 32 and data[i+4] and data[i+5] & 128):
                self.video = None
                self.clock = Drift()
                continue
            value = stamp(data, i)
            if value is None:
                continue
            if pid == video:
                self.video = value
            elif self.video is not None:
                v = self.video / SECOND
                self.clock.add(v, v + diff(value, self.video) / SECOND)


class Signal:
    """Une instance par source. Les alertes visuelles seules ne changent pas le programme."""

    def __init__(self, trace):
        self.trace = trace
        self.transport = Transport()
        self.combined = Combined()
        self.incidents = 0
        self._alert = None
        self.frames = self.sounds = self.freezes = self.silences = self.errors = 0
        self.fixed = self.quiet = self.verified = False
        self.longest = self.max_silence = self.skipped = 0
        self.events = deque(maxlen=120)
        self.event_number = 0
        self.stop = threading.Event()
        self.input = queue.Queue(maxsize=384)
        self.worker = None
        self.state = "attente" if FFMPEG else "indisponible"
        self.last_data = 0
        self.last_frame = self.last_audio = float("-inf")
        self._lock = threading.Lock()
        self._recent = deque(maxlen=8)
        self._active = None

    def snapshot(self):
        return dict(state=self.state, frames=self.frames, audio=self.sounds,
                    stills=self.freezes, silences=self.silences, errors=self.errors, combined=self.incidents,
                    fixed=self.fixed, quiet=self.quiet, drift_ms=self.transport.clock.delta,
                    drift=self.transport.clock.warning, longest_ms=self.longest,
                    max_silence_ms=self.max_silence, skipped=self.skipped,
                    av=self.verified and time.monotonic() - min(self.last_frame, self.last_audio) < 18,
                    last=int(self.last_data))

    def event(self, kind, ms=None):
        with self._lock:
            self.event_number += 1
            self.events.append((self.event_number, int(time.time()), kind, ms))
        self.trace(kind, ms)

    def recent(self):
        with self._lock:
            return list(self.events)

    def take_alert(self):
        if self._alert is None:
            return
        with self._lock:
            alert, self._alert = self._alert, None
        if alert and not self.stop.is_set() and time.monotonic() - alert[1] <= 20:
            return alert[0]

    def parse(self, line):
        frame = FRAME.match(line)
        if frame:
            audio = bool(frame[1])
            if not audio:
                self.frames += 1
                self.last_frame = time.monotonic()
            else:
                self.sounds += 1
                self.last_audio = time.monotonic()
            if not self.verified and self.frames >= 4 and self.sounds >= 4:
                self.verified = True
                self.event("decoded")
            incident = self.combined.advance(int(audio), float(frame[2]))
            if incident and self.verified:
                kind, ms = incident
                self.incidents += 1
                self.event(kind, ms)
                with self._lock:
                    self._alert = (kind, time.monotonic())
            return
        start = START.search(line)
        if start:
            self.combined.begin(int(start[1] == b"silence"), float(start[2]))
        if b"freeze_start:" in line and not self.fixed:
            self.fixed = True
            self.freezes += 1
            self.event("still")
        if b"silence_start:" in line and not self.quiet:
            self.quiet = True
            self.silences += 1
            self.event("silence")
        m = DURATION.search(line)
        if m:
            self.combined.finish(int(m[1] == b"silence"), float(m[2]))
            ms = round(float(m[2]) * 1000)
            if m[1] == b"freeze":
                self.fixed = False
                self.longest = max(self.longest, ms)
                self.event("motion", ms)
            else:
                self.quiet = False
                self.max_silence = max(self.max_silence, ms)
                self.event("sound", ms)
        if b"corrupt" in line.lower() or b"error while decoding" in line.lower():
            self.errors += 1

    def lines(self, pipe):
        for line in pipe:
            if self.stop.is_set():
                # Continuer de vider le tube jusqu'à la fermeture.
                continue
            self.parse(line)

    def begin(self, segment):
        """Une seconde TV ou une requête en parallèle ne doit pas entrelacer deux flux."""
        with self._lock:
            if self._active is not None or segment in self._recent:
                return False
            self._active = segment
            return True

    def finish(self, segment, ok):
        with self._lock:
            if self._active == segment:
                self._active = None
                if ok:
                    self._recent.append(segment)

    def feed(self, chunk):
        if not FFMPEG or not chunk or self.stop.is_set():
            return
        if self.worker is None:
            if len(chunk) < 377 or chunk[0] != 71 or chunk[188] != 71 or chunk[376] != 71:
                return
            if not SLOTS.acquire(blocking=False):
                self.state = "occupé"
                return
            self.worker = threading.Thread(target=self._run, daemon=True, name="analyse-av")
            try:
                self.worker.start()
            except RuntimeError:
                SLOTS.release()
                self.state = "indisponible"
                self.stop.set()
                return
        self.last_data = time.time()
        try:
            for i in range(0, len(chunk), 65536):
                self.input.put_nowait(chunk[i:i + 65536])
        except queue.Full:
            # Aucun blocage ni faux diagnostic sur un décodeur distancé.
            self.skipped += 1
            self.state = "saturé"
            self.close()

    def close(self):
        self.stop.set()

    def _run(self):
        proc = reader = None
        try:
            args = [FFMPEG, "-hide_banner", "-nostats", "-nostdin", "-loglevel", "info",
                    "-protocol_whitelist", "pipe", "-threads", "1", "-filter_threads", "1",
                    "-f", "mpegts", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0?",
                    "-vf", "scale=160:90:flags=fast_bilinear,format=gray,freezedetect=n=-45dB:d=2,showinfo=checksum=0",
                    "-af", "silencedetect=n=-48dB:d=0.30,ashowinfo", "-fps_mode", "passthrough",
                    "-threads:v", "1", "-f", "null", "-"]
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if hasattr(os, "setpriority"):
                try:
                    os.setpriority(os.PRIO_PROCESS, proc.pid, 10)
                except OSError:
                    pass
            # Un seul tube ordonné pour les horodatages et les événements des filtres.
            reader = threading.Thread(target=self.lines, args=(proc.stderr,), daemon=True, name="mesures-av")
            reader.start()
            self.state = "actif"
            while not self.stop.is_set():
                try:
                    block = self.input.get(timeout=.5)
                except queue.Empty:
                    if proc.poll() is not None or not reader.is_alive():
                        self.state = "indisponible"
                        break
                    if self.last_data and time.time() - self.last_data > 60:
                        self.state = "inactif"
                        break
                    continue
                old = self.transport.clock.warning
                self.transport.feed(block)
                clock = self.transport.clock
                if old != clock.warning:
                    self.event("drift" if clock.warning else "drift-end", abs(clock.delta or 0))
                proc.stdin.write(block)
        except (OSError, RuntimeError):
            self.state = "indisponible"
        finally:
            self.stop.set()
            try:
                if proc:
                    try:
                        proc.stdin.close()
                        proc.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        proc.kill()
                        proc.wait()
                    if reader and reader.is_alive():
                        reader.join(1)
                    proc.stderr.close()
                while not self.input.empty():
                    self.input.get_nowait()
            finally:
                SLOTS.release()

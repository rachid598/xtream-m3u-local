"""Diagnostic local des lectures. Aucun accès aux flux, aucun nom, URL ou texte d'exception."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time

from . import __version__
from .httputil import runtime_metrics

LOG = logging.getLogger(__name__)
RETENTION = 7 * 86400
MAX_EVENTS = 100_000
MAX_SAMPLES = 100_000
# Seules ces clés numériques sont admissibles, même lorsqu'un appelant se trompe.
FIELDS = frozenset("session source previous target viewers status ms bytes age gap_ms send_ms "
                   "switches retries open_ms seconds version sequence target_ms cached attempt "
                   "used local capacity gap checked_at stale threads fds ram_mb uptime_seconds cpu_pct".split())
KINDS = frozenset("account start stop replaced expired limit cooldown denied manifest variant segment "
                  "segment-cache segment-gap segment-return hls-stuck seg-fail seg-loop client-closed "
                  "open refused network invalid retry switch attempt received av-progress "
                  "lag stalled ended failed busy no-video no-audio audio-shift audio-gaps video-gaps "
                  "video-gap video-loss video-loop video-slate no-backup pts null low-bitrate "
                  "slow manual full cancelled reconnect internal unavailable "
                  "still motion silence sound drift drift-end decoded av-freeze av-repeat av-hold".split())
LAYERS = {"server", "account", "upstream", "downstream", "playback"}
MODES = {"hls", "live", "movie", "series", "timeshift"}


def number(value):
    """Les identifiants de sources du catalogue sont des entiers, les liens sont rejetés."""
    if type(value) is int and 0 <= value < 10**18:
        return value
    if isinstance(value, str) and 0 < len(value) <= 18 and value.isascii() and value.isdecimal():
        return int(value)
    return None


class Journal:
    """File bornée sur le chemin vidéo. Un seul écrivain, jamais de SQL sur les threads TV."""

    def __init__(self, directory):
        self.path = Path(directory).absolute() / "lecture.sqlite3"
        self.boot = time.time_ns() // 1_000_000
        self.pending = queue.Queue(maxsize=4096)
        self.dropped = 0
        self.available = False
        self.done = threading.Event()
        self.writer = threading.Thread(target=self._write, daemon=True, name="journal-lecture")
        self.writer.start()

    def event(self, provider, layer, kind, mode="", **fields):
        provider = number(provider)
        if not provider or layer not in LAYERS or kind not in KINDS:
            return
        row = dict(at=time.time_ns() // 1_000_000, boot=self.boot, provider=provider, layer=layer, kind=kind)
        if mode in MODES:
            row["mode"] = mode
        for key in FIELDS.intersection(fields):
            value = number(fields[key])
            if value is not None:
                row[key] = value
        try:
            self.pending.put_nowait(row)
        except queue.Full:
            self.dropped += 1

    def close(self):
        self.done.set()
        self.writer.join(timeout=3)

    def _write(self):
        try:
            db = sqlite3.connect(self.path, timeout=1)
            try:
                if os.name == "posix":
                    self.path.chmod(0o600)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute("CREATE TABLE IF NOT EXISTS trace (id INTEGER PRIMARY KEY, at INTEGER, "
                           "provider INTEGER, sample INTEGER, data TEXT)")
                db.execute("CREATE INDEX IF NOT EXISTS scope ON trace(provider, sample, id)")
                db.execute("CREATE INDEX IF NOT EXISTS retention ON trace(sample, id)")
                next_trim = 0
                self.available = True
                while not self.done.is_set() or not self.pending.empty():
                    batch = []
                    try:
                        batch.append(self.pending.get(timeout=.4))
                        self.done.wait(.35)
                        while len(batch) < 512:
                            batch.append(self.pending.get_nowait())
                    except queue.Empty:
                        pass
                    trim = time.monotonic() >= next_trim
                    if not batch and not trim:
                        continue
                    try:
                        with db:
                            db.executemany("INSERT INTO trace(at,provider,sample,data) VALUES(?,?,?,?)", [
                                (r["at"], r["provider"], int(r["kind"] == "account"), json.dumps(r, separators=(",", ":")))
                                for r in batch])
                            if trim:
                                db.execute("DELETE FROM trace WHERE at < ?", (int((time.time() - RETENTION) * 1000),))
                                for sample, cap in ((0, MAX_EVENTS), (1, MAX_SAMPLES)):
                                    db.execute("DELETE FROM trace WHERE sample=? AND id <= (SELECT id FROM trace "
                                               "WHERE sample=? ORDER BY id DESC LIMIT 1 OFFSET ?)", (sample, sample, cap))
                                next_trim = time.monotonic() + 60
                        self.available = True
                    except sqlite3.Error:
                        if self.available:
                            LOG.warning("Écriture du journal de lecture indisponible")
                        self.available = False
                        self.dropped += len(batch)
                        self.done.wait(1)
                    finally:
                        for _ in batch:
                            self.pending.task_done()
            finally:
                db.close()
        except (OSError, sqlite3.Error):
            self.available = False
            LOG.warning("Journal de lecture indisponible, la diffusion continue")

    def read(self, provider, *, detail=False):
        result = dict(version=__version__, available=self.available, dropped=self.dropped,
                      samples=[], events=[], truncated=False)
        if not self.available or not number(provider):
            return result
        try:
            db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.5)
            try:
                for key, sample, limit in (("samples", 1, 10080 if detail else 1440),
                                           ("events", 0, 10000 if detail else 500)):
                    rows = db.execute("SELECT data FROM trace WHERE provider=? AND sample=? AND at>=? "
                                      "ORDER BY id DESC LIMIT ?", (int(provider), sample,
                                      int((time.time() - RETENTION) * 1000), limit + 1)).fetchall()
                    result[key] = [json.loads(row[0]) for row in rows[:limit]]
                    result["truncated"] |= len(rows) > limit
            finally:
                db.close()
        except (sqlite3.Error, OSError, ValueError):
            result["available"] = False
        return result


class Monitor:
    """Une mesure par compte et par minute. La page et le préchargement partagent le même cache."""

    def __init__(self, api, streams, journal):
        self.api = api
        self.streams = streams
        self.journal = journal
        self.stop = threading.Event()
        self.workers = {}
        self.next_launch = 0.0
        self.due = {}
        self.last = {}
        self.lock = threading.Lock()
        self.clock = time.monotonic(), time.process_time()
        self.metrics = {}
        self.thread = threading.Thread(target=self._run, daemon=True, name="occupation")

    def _run(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                LOG.warning("Mesure d’occupation différée")
            self.stop.wait(1)

    def tick(self):
        current = getattr(self.api, "current", self.api)
        now = time.monotonic()
        if not self.metrics or now - self.clock[0] >= 60:
            cpu = time.process_time()
            self.metrics = {k: int(v) for k, v in runtime_metrics().items()}
            self.metrics["cpu_pct"] = int(100 * (cpu - self.clock[1]) / max(.1, now - self.clock[0]))
            self.clock = now, cpu
        clients = dict(zip(getattr(current, "indices", [1]), getattr(current, "apis", [current])))
        self.due = {i: t for i, t in self.due.items() if i in clients}
        with self.lock:
            self.last = {i: pair for i, pair in self.last.items() if clients.get(i) is pair[0]}
        for index, api in sorted(clients.items(), key=lambda item: self.due.get(item[0], 0)):
            previous = self.workers.get(index)
            if previous and previous.is_alive():
                continue
            latest = self.last.get(index, (None, {}))[1]
            if now < api._account_expires and latest.get("attempt") == api.account_sample.get("attempt"):
                continue
            # Ne jamais envoyer une rafale à des panneaux qui peuvent partager
            # la même infrastructure. Copier un résultat déjà en cache reste immédiat.
            if now >= api._account_expires:
                if now < self.next_launch:
                    continue
                self.next_launch = now + min(4.0, 50.0 / max(1, len(clients)))
            self.due[index] = now + 60
            worker = threading.Thread(target=self.measure, args=(index, api), daemon=True, name=f"compte-{index}")
            self.workers[index] = worker
            worker.start()

    def measure(self, index, api):
        refresh = getattr(api, "refresh_if_due", None)
        if refresh:
            api.background_refresh = True
        account = (refresh or api.account)() or {}
        sample = dict(api.account_sample)
        if self.stop.is_set() or not sample:
            return
        local = sum(s["provider"] == str(index) and not (s["kind"] == "hls" and s["idle"] > 20)
                    for s in self.streams.list())
        used = number(account.get("active_connections"))
        stale = sample["stale"] or used is None
        sample.update(used=used, capacity=number(account.get("max_connections")), local=local,
                      gap=None if stale else max(0, used - local), stale=int(stale))
        current = getattr(self.api, "current", self.api)
        clients = dict(zip(getattr(current, "indices", [1]), getattr(current, "apis", [current])))
        if clients.get(index) is not api:
            return  # compte remplacé à chaud pendant l'appel
        with self.lock:
            self.last[index] = (api, sample)
        self.journal.event(index, "account", "account", **sample, **self.metrics)

    def snapshot(self):
        with self.lock:
            return {str(i): dict(sample) for i, (_, sample) in self.last.items()}

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)
        self.journal.close()

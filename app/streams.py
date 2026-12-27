"""Lectures en cours et limite de connexions simultanées chez le fournisseur.

Un abonnement Xtream autorise souvent une seule connexion. Sans gestion, quand on zappe ou
qu'une deuxième TV démarre, l'ancien flux occupe encore la connexion et le fournisseur
répond « 509 / limite atteinte ». Le gestionnaire :

- compte les lectures par fournisseur (direct TS, films, épisodes, replay, sessions HLS) ;
- quand la limite est atteinte, coupe le flux du **même appareil** s'il en a un (zapping), sinon
  le plus ancien d'un autre appareil (``STREAM_TAKEOVER=true``) ou refuse proprement (``false``) ;
- empêche pendant 30 s l'appareil coupé de reprendre **le même** flux (sinon son lecteur
  réessaie tout seul et les deux TV se coupent mutuellement en boucle) ;
- respecte la **priorité des appareils** : une TV « basse » ne coupe jamais une TV « haute » ;
- expose la liste des lectures à l'interface Web (avec bouton « Arrêter ») et un **historique**.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import queue
import socket
import tempfile
import threading
import time
from collections import deque
from http.client import HTTPException
from pathlib import Path
from typing import Callable

from .audio import AudioContinuity
from .signalwatch import Signal
from .video import VideoContinuity
from .raccord import Incompatible, LiveClock, Raccord, Tables, Tail, is_key, read_formats

WATCH = "veille-locale"
LOG = logging.getLogger("xtream-m3u-local.streams")
COOLDOWN_SECONDS = 30
HLS_IDLE_SECONDS = 30
HISTORY_SIZE = 1000
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}


def _without_seat(sessions: list[set[str]], pool: int) -> int:
    """Nombre de lectures sans connexion possible : une par personne, ``pool`` pour tous les autres (``""``).

    Chaque lecture est décrite par ses spectateurs ; une lecture partagée peut occuper la place de n'importe lequel."""
    held: dict[str, list[int]] = {}

    def place(i: int, seen: set[str]) -> bool:
        for who in sorted(sessions[i], reverse=True):   # sa propre place d'abord, le secours ensuite
            if who in seen:
                continue
            seen.add(who)
            taken = held.setdefault(who, [])
            if len(taken) < (1 if who else pool):
                taken.append(i)
                return True
            for pos, other in enumerate(taken):
                if place(other, seen):
                    taken[pos] = i
                    return True
        return False

    return sum(not place(i, set()) for i in range(len(sessions)))


class LimitReached(Exception):
    """Limite atteinte sans lecture que l'on puisse couper (reprise désactivée, appareil prioritaire, quota d'appareil ou réservé).

    ``args[0]`` = limite ; ``holder`` = lecture qui garde la connexion (si un appareil prioritaire la tient) ;
    ``reserved_profile`` = espace protégé par une réservation de connexions, si applicable ;
    ``device_limit`` = vrai si la limite propre à cet appareil (``max_connections``) est atteinte ;
    ``person`` = personne dont la connexion attribuée est déjà utilisée.
    """

    def __init__(self, limit: int, holder: "StreamSession | None" = None, *, reserved_profile: str = "",
                 device_limit: bool = False, person: str = ""):
        super().__init__(limit)
        self.holder = holder
        self.reserved_profile = str(reserved_profile or "")
        self.device_limit = bool(device_limit)
        self.person = person


class EvictedRecently(Exception):
    """Cet appareil vient d'être coupé pour ce flux : il ne peut pas le reprendre tout de suite."""


class StreamSession:
    _ids = itertools.count(1)
    _vids = itertools.count(1)

    def __init__(self, *, kind: str, item_id: str, client: str, provider: str, label: str, virtual: bool,
                 device: str = "", priority: str = "normal", device_id: str = "", consumer_profile: str = ""):
        self.id = next(self._ids)
        self.journal = None
        self.last_segment = 0.0
        self.segment_waiting = False
        self.segment_at = 0
        self._media_lock = threading.Lock()
        self.analysis_enabled = False
        self.signal = None
        self.combined_choice = None
        self.combined_target = ""
        self.combined_until = 0.0
        self._progress = None
        self._hls_gaps = None
        self._hls_force_switch = ""
        self._progress_at = 0.0
        self.delivery_since = 0.0
        self.unusable_until = 0.0
        self.device_id = device_id      # identifiant de l'appareil (fiche « Appareils » : en cours de lecture)
        self.kind = kind
        self.item_id = item_id
        self.client = client
        self.provider = str(provider)
        self.consumer_profile = str(consumer_profile or provider)
        self.label = label
        self.virtual = virtual          # HLS : pas de connexion persistante, actif tant que des requêtes arrivent
        self.device = device            # nom de l'appareil (vue Appareils), vide si inconnu
        self.priority = priority if priority in PRIORITY_RANK else "normal"
        self.switches = 0               # bascules automatiques vers une autre version
        self.channel = label            # nom de la chaîne demandée (``label`` peut indiquer la version lue)
        self.active_sid = str(item_id)  # identifiant exact de la version actuellement lue
        self.slot_provider = ""         # abonnement dont une connexion est (ou vient d'être) occupée par cette lecture
        self.resumes = 0                # coupures du fournisseur rattrapées sans que la TV soit déconnectée
        self.refused = 0                # refus « abonnement occupé » avant d'obtenir la chaîne
        self.asked_at = 0.0             # demande de la TV, pour mesurer le zapping
        self.open_ms = 0                # temps entre la demande de la TV et les premières images
        self.has_backups = False        # vrai si d'autres versions de secours existent pour cette chaîne
        # Le fournisseur essayé peut changer avant la première donnée. Ne pas le confondre
        # avec le dernier qui a réellement fourni un bloc TS ou une liste de lecture HLS.
        self.versions = [self.item_id]
        self.playback_scope: tuple | None = None  # playlist, chaîne demandée et versions autorisées
        self.source_names: dict[str, str] = {}
        self.previous_source = ""
        self.previous_provider = ""
        self.pending_sid = ""
        self.pending_provider = ""
        self.av_verified = False
        self.resumed_at = 0
        self.served_sid = ""
        self.served_provider = ""
        self.switch_attempts = 0
        self.last_change = 0
        self.reason = ""
        self.reconnect_needed = False
        self.reconnect_from: tuple[str, str] | None = None
        self.started = time.time()
        self._started_mono = time.monotonic()
        self.last_activity = self._started_mono
        self.bytes = 0
        self._rate_samples: deque[tuple[float, int]] = deque()  # fenêtre glissante ~10 s pour le débit temps réel
        self.cancelled = threading.Event()
        self.closed = threading.Event()
        self._closer: Callable[[], None] | None = None
        self._vlock = threading.Lock()
        self._viewers: dict[int, dict] = {}

    @property
    def key(self) -> tuple[str, str, str, str]:
        # Adresse + appareil : deux TV derrière la même adresse (box, reverse proxy) restent distinctes.
        return (self.client, self.device, self.kind, self.item_id)

    def uses_profile(self, profile: str) -> bool:
        """Indique si la lecture (ou l'un de ses écrans partagés) appartient à l'espace ``profile``."""
        target = str(profile or "")
        if not target:
            return False
        with self._vlock:
            if self._viewers:
                return any(str(v.get("consumer_profile") or self.provider) == target for v in self._viewers.values())
        return (self.consumer_profile or self.provider) == target

    def people(self, owners: dict[str, str]) -> set[str]:
        """Personnes qui regardent cette lecture (``""`` = appareil attribué à personne)."""
        with self._vlock:
            ids = {str(v.get("device_id") or "") for v in self._viewers.values()} or {str(self.device_id or "")}
        return {owners.get(i, "") for i in ids}

    def exclusive_to_device(self, device_id: str) -> bool:
        """Vrai si la session appartient uniquement à ``device_id`` (jamais partagée avec un autre appareil)."""
        target = str(device_id or "")
        if not target:
            return False
        with self._vlock:
            if self._viewers:
                dids = {str(v.get("device_id") or "") for v in self._viewers.values()}
                return dids == {target}
        return str(self.device_id or "") == target

    def add_viewer(self, *, client: str, device: str = "", priority: str = "normal", device_id: str = "",
                   consumer_profile: str = "") -> int:
        vid = next(self._vids)
        prio = priority if priority in PRIORITY_RANK else "normal"
        cprof = str(consumer_profile or self.consumer_profile or self.provider)
        with self._vlock:
            self._viewers[vid] = {"client": client, "device": device, "priority": prio,
                                  "device_id": device_id, "consumer_profile": cprof}
            self._sync_viewers()
        return vid

    def remove_viewer(self, vid: int) -> int:
        with self._vlock:
            self._viewers.pop(vid, None)
            if self._viewers:
                self._sync_viewers()
            return len(self._viewers)

    def _sync_viewers(self) -> None:
        viewers = list(self._viewers.values())
        if not viewers:
            return
        self.client = viewers[0]["client"]
        self.consumer_profile = str(viewers[0].get("consumer_profile") or self.provider)
        if len(viewers) == 1:
            self.device = viewers[0]["device"]
        else:
            labels = list(dict.fromkeys(v["device"] or v["client"] for v in viewers))
            self.device = " + ".join(labels)
        best = min(viewers, key=lambda v: PRIORITY_RANK.get(v["priority"], 1))
        self.priority = best["priority"]
        self.device_id = next((v["device_id"] for v in viewers if v["device_id"]), "")

    def attach(self, closer: Callable[[], None]) -> None:
        """Fonction qui ferme la connexion fournisseur (appelée en cas de coupure)."""
        self._closer = closer
        if self.cancelled.is_set():
            self._close_upstream()

    def _close_upstream(self) -> None:
        closer, self._closer = self._closer, None
        if closer:
            try:
                closer()
            except Exception:  # fermeture « au mieux » depuis un autre thread
                pass

    def cancel(self) -> None:
        self.cancelled.set()
        if self.signal:
            self.signal.close()
        self._close_upstream()
        if self.virtual:
            self.closed.set()

    def touch(self, nbytes: int = 0) -> None:
        now = time.monotonic()
        self.bytes += nbytes
        self.last_activity = now
        if nbytes > 0:
            with self._vlock:
                if self._rate_samples and now - self._rate_samples[-1][0] < 0.5:
                    ts, total = self._rate_samples[-1]
                    self._rate_samples[-1] = (ts, total + nbytes)
                else:
                    self._rate_samples.append((now, nbytes))
                cutoff = now - 10.0
                while len(self._rate_samples) > 1 and self._rate_samples[0][0] < cutoff:
                    self._rate_samples.popleft()

    def bitrate_bps(self) -> int:
        """Débit instantané approximatif en octets/seconde (fenêtre glissante des ~10 dernières secondes)."""
        now = time.monotonic()
        with self._vlock:
            cutoff = now - 10.0
            while self._rate_samples and self._rate_samples[0][0] < cutoff:
                self._rate_samples.popleft()
            if not self._rate_samples:
                return 0
            total = sum(b for _, b in self._rate_samples)
            span = max(1.0, min(10.0, now - max(self._started_mono, cutoff)))
            return int(total / span)

    def trace(self, layer, kind, *, provider=None, source=None, **fields):
        if self.journal is not None:
            self.journal.event(provider or self.provider, layer, kind, mode=self.kind, session=self.id,
                               source=source or self.active_sid, **fields)

    def manifest_progress(self, sid, target, *, now=None):
        """Le lecteur recharge la liste sans demander de vidéo. Une pause seule ne justifie pas une bascule."""
        now = time.monotonic() if now is None else now
        with self._media_lock:
            if sid != self.served_sid or not self.last_segment:
                return
            gap = now - self.last_segment
            if gap >= max(25, target * 3.5) and not self.segment_waiting:
                self.segment_waiting = True
                self.trace("playback", "segment-gap", source=sid, gap_ms=int(gap * 1000))

    def stagnant(self, sid, token, target, now=None):
        """Le lecteur a reçu un fragment et redemande une liste qui n'avance plus.

        Mesure propre à cette lecture. Une pause, une rafale de clients ou une
        seule liste tardive ne diminuent pas le délai de sécurité général.
        """
        now = time.monotonic() if now is None else now
        with self._media_lock:
            if sid != self.served_sid or self.cancelled.is_set():
                return False
            prev = self._progress
            if not prev or prev[0] != token or now - prev[2] > max(12, 1.5 * target):
                self._progress = (token, now, now, 0)
                return False
            _, since, checked, repeats = prev
            if now - checked < min(1.0, target / 4):
                return False
            repeats = repeats + 1 if self.last_segment else 0
            self._progress = (token, since, now, repeats)
            return repeats >= 3 and now - max(since, self.last_segment) >= max(8, target * 1.75)

    def segment_sent(self, sid, *, now=None):
        now = time.monotonic() if now is None else now
        with self._media_lock:
            if sid != self.served_sid:
                return
            if self.segment_waiting:
                self.trace("playback", "segment-return", source=sid, gap_ms=int((now - self.last_segment) * 1000))
            self.last_segment = now
            if self._progress:
                self._progress = (*self._progress[:3], 0)
            self.segment_at = int(time.time())
            self.segment_waiting = False

    def check_combined(self, sid, choose=None):
        """Le décodeur ne décide jamais des droits. Le relais choisit au moment de la demande."""
        signal = self.signal
        choose = choose or self.combined_choice
        if not signal or not choose or not sid or sid != self.served_sid:
            return False
        reason = signal.take_alert()
        if not reason:
            return False
        now = time.monotonic()
        with self._media_lock:
            if (self.signal is not signal or self._hls_force_switch or self.pending_sid
                    or self.cancelled.is_set() or self.closed.is_set()):
                return False
            if now < self.combined_until:
                self.trace("playback", "av-hold", source=sid)
                return False
            self.combined_until = now + 60
        # L'accès aux appareils et aux quotas prend d'autres verrous.
        try:
            target = choose(self, sid)
        except (OSError, RuntimeError, ValueError, KeyError):
            target = ""
        with self._media_lock:
            if (self.signal is not signal or self.cancelled.is_set() or self.closed.is_set()
                    or self.pending_sid or self._hls_force_switch):
                return False
            self.reason = reason
            self.av_verified = False
            if not target or target == sid or target not in self.versions:
                self.trace("playback", "no-backup", source=sid)
                self.unusable_until = now + 20
                return False
            self.combined_target = target
            if self.kind == "hls":
                self._hls_force_switch = sid
            return True

    def observe_hls(self, sid, probe, reason, health):
        """Les téléchargements parallèles ne partagent que le bilan des fragments de la source active."""
        from .hlsvideo import GapHistory
        with self._media_lock:
            if (self.served_sid != sid or self.cancelled.is_set() or self.closed.is_set()
                    or self._hls_force_switch == sid):
                return
            if probe is not None:
                if self._hls_gaps is None:
                    self._hls_gaps = GapHistory()
                gaps, video_reason = self._hls_gaps.observe(probe, time.monotonic())
                for gap in gaps:
                    self.trace("upstream", "video-gap", source=sid, gap_ms=gap)
                reason = reason or video_reason
            if not reason:
                return
            self.trace("upstream", reason, source=sid)
            self.reason = reason
            backups = getattr(self, "_hls_fallback_ids", ())
            if not any(other != sid and (not health or not health.quarantined_seconds(other))
                       for other in backups):
                if self.unusable_until <= time.monotonic():
                    self.trace("playback", "no-backup", source=sid)
                self.unusable_until = time.monotonic() + 20
                return
            self._hls_force_switch = sid

    def set_versions(self, ids: list[str], names: dict[str, str] | None = None) -> None:
        self.versions = list(dict.fromkeys(ids))
        self.has_backups = len(self.versions) > 1
        if names:
            self.source_names = names

    def trying(self, sid: str, provider: str) -> None:
        """Conserver la dernière source reçue pendant l'ouverture d'un secours."""
        self.trace("playback", "attempt", source=sid, provider=provider, previous=self.served_sid)
        self.pending_sid, self.pending_provider = sid, provider
        self.av_verified = False

    def observe_media(self, detector) -> None:
        if detector.video.observation and not detector.reason:
            event, gap = detector.video.observation
            self.trace("upstream", event, source=self.served_sid, gap_ms=gap)
        if detector.reason or detector.media_stale or (self.unusable_until and time.monotonic() < self.unusable_until):
            self.av_verified = False
            return
        if not self.av_verified and detector.audio_video_progress:
            self.av_verified = True
            self.trace("playback", "av-progress", source=self.served_sid, switches=self.switches)
            if self.resumes or self.switches:
                self.resumed_at = int(time.time())

    def no_usable_backup(self, sid, reason, health):
        """Ne pas provoquer de reconnexions en boucle si toutes les autres versions sont écartées."""
        if reason not in ("video-loop", "video-slate") or not health:
            return False
        if any(other != sid and not health.quarantined_seconds(other) for other in self.versions):
            return False
        now = time.monotonic()
        if self.unusable_until <= now:
            self.trace("playback", "no-backup", source=sid)
            if not health.quarantined_seconds(sid):
                health.record_failure(sid, immediate=True)
        self.unusable_until = now + 20
        self.av_verified = False
        return True

    def confirm_source(self, sid: str) -> None:
        """Premières données de cette version. Une ouverture seule ne compte pas."""
        self.pending_sid = self.pending_provider = ""
        if self.served_sid == sid:
            return
        self.previous_source = self.served_sid
        self.unusable_until = 0.0
        self.previous_provider = self.served_provider
        if not self.served_sid and self.reconnect_from:
            prior, account = self.reconnect_from
            self.reconnect_from = None
            if sid != prior and prior in self.versions:
                self.previous_source, self.previous_provider = prior, account
        self.av_verified = False
        self.resumed_at = 0
        if self.previous_source or (self.kind == "hls" and self.switch_attempts):
            self.switches += 1
            self.last_change = int(time.time())
            if self.switches == 5:
                from . import alerts
                alerts.notify("unstable", f"unstable:{self.item_id}",
                              f"⚠️ Chaîne instable : « {self.channel} » a changé 5 fois de source "
                              f"(abonnement {self.provider}).", cooldown=6 * 3600)
        with self._media_lock:
            if self.signal:
                self.signal.close()
            if self.analysis_enabled and self.kind in ("hls", "live"):
                def report(event, ms):
                    if not self.cancelled.is_set() and self.served_sid == sid:
                        self.trace("playback", event, source=sid, gap_ms=ms)
                self.signal = Signal(report)
            self._hls_gaps = None
            self._progress = None
            self._hls_force_switch = ""
            self.combined_target = ""
            self.served_sid = sid
            self.served_provider = self.provider
            self.last_segment = 0.0
            self.segment_at = 0
            self.segment_waiting = False
        self.trace("playback", "switch" if self.switches else "received", source=sid,
                   previous=self.previous_source, switches=self.switches,
                   version=self.versions.index(sid) + 1 if sid in self.versions else 0)

    def playback(self) -> dict:
        """Aucune adresse ni code de lecture. Les anciens historiques ne possèdent pas ce champ."""
        if self.kind not in ("live", "hls"):
            return {}
        versions, sid = self.versions, self.served_sid
        def name(key):
            value = self.source_names.get(key) or ""
            return "" if "://" in value or "password=" in value.lower() else value[:160]

        return {"playback": {"version": versions.index(sid) + 1 if sid in versions else 0,
                             "analysis": self.signal.snapshot() if self.signal else None,
                             "watch": self.client == WATCH,
                             "total": len(versions), "provider": self.served_provider,
                             "source": name(sid), "previous": name(self.previous_source),
                             "previous_provider": self.previous_provider,
                             "pending": bool(self.pending_sid), "target": name(self.pending_sid),
                             "target_provider": self.pending_provider,
                             "segment_at": self.segment_at, "segment_waiting": self.segment_waiting,
                             "av_verified": self.av_verified, "resumed_at": self.resumed_at,
                             "attempts": self.switch_attempts, "changed_at": self.last_change,
                             "reason": self.reason, "reconnect": self.reconnect_needed}}

    def as_dict(self) -> dict:
        waiting = self.delivery_since
        with self._vlock:
            viewers = list(self._viewers.values())
        viewer_count = max(1, len(viewers))
        devices = list(dict.fromkeys(v["device"] for v in viewers if v["device"])) if viewers else (
            [self.device] if self.device else [])
        device_ids = list(dict.fromkeys(v["device_id"] for v in viewers if v["device_id"])) if viewers else (
            [self.device_id] if self.device_id else [])
        return {
            "id": self.id, "kind": self.kind, "item_id": self.item_id, "label": self.label,
            "consumer_profiles": sorted({str(v.get("consumer_profile") or self.consumer_profile)
                                         for v in viewers} or {self.consumer_profile}),
            "client": self.client, "provider": self.provider, "consumer_profile": self.consumer_profile,
            "started_at": int(self.started),
            "seconds": int(time.time() - self.started), "bytes": self.bytes,
            "bitrate_bps": self.bitrate_bps(),
            "device": self.device, "priority": self.priority, "switches": self.switches,
            "device_id": self.device_id, "channel": self.channel,
            "resumes": self.resumes, "refused": self.refused, "open_ms": self.open_ms,
            "active_sid": self.active_sid, "has_backups": bool(self.has_backups),
            **self.playback(),
            "viewers": viewer_count, "devices": devices, "device_ids": device_ids,
            "delivery_wait": max(0, int(time.monotonic() - waiting)) if waiting else 0,
            "no_backup": self.unusable_until > time.monotonic(),
            "idle": int(time.monotonic() - self.last_activity) if self.virtual or self.kind == "live" else 0,
        }


class VersionHealth:
    """Mémoire courte de stabilité des versions de secours (quarantaine temporaire 30 min – 2 h max).

    Évite de subir 10 coupures de suite sur une source temporairement instable, tout en garantissant
    que la meilleure qualité (HD/FHD) repasse automatiquement en tête dès la fin de la quarantaine.
    """
    WINDOW = 15 * 60            # fenêtre d'observation des échecs rapprochés
    MIN_FAILS = 2               # 2 échecs dans la fenêtre → mise en quarantaine courte
    BASE_QUARANTINE = 30 * 60   # 30 min la première fois
    MAX_QUARANTINE = 2 * 3600   # 2 h maximum (jamais bloqué définitivement)

    SAVE_INTERVAL = 60.0        # au plus une écriture disque par minute (sauf reset / arrêt)

    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = Path(path) if path else None
        self._last_saved = 0.0
        self._fails: dict[str, list[float]] = {}
        self._until: dict[str, float] = {}
        self._level: dict[str, int] = {}
        self._manual: set[str] = set()
        self._metrics: dict[str, dict[str, float]] = {}  # sid -> {"ttfb_ms": float, "bitrate_bps": float, "samples": int}
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
        except (OSError, ValueError, TypeError):
            return
        now_wall = time.time()
        now_mono = time.monotonic()
        with self._lock:
            for sid, item in (data.get("quarantine") or {}).items():
                if not isinstance(item, dict):
                    continue
                rem = float(item.get("until_ts") or 0) - now_wall
                if 5.0 < rem <= self.MAX_QUARANTINE * 3 + 60:
                    s_key = str(sid)
                    self._until[s_key] = now_mono + rem
                    self._level[s_key] = max(0, min(3, int(item.get("level") or 1)))
                    if item.get("manual"):
                        self._manual.add(s_key)
            for sid, m in list((data.get("metrics") or {}).items())[:2000]:
                if not isinstance(m, dict):
                    continue
                ttfb = float(m.get("ttfb_ms") or 0)
                bps = float(m.get("bitrate_bps") or 0)
                samples = int(m.get("samples") or 0)
                if ttfb > 0 or bps > 0:
                    self._metrics[str(sid)] = {
                        "ttfb_ms": max(0.0, min(60_000.0, ttfb)),
                        "bitrate_bps": max(0.0, bps),
                        "samples": max(0, samples),
                    }

    def save(self, *, force: bool = False) -> None:
        """Persiste les quarantaines encore valides et métriques TTFB sur disque (sans aucun secret)."""
        if self._path is None:
            return
        now_mono = time.monotonic()
        if not force and now_mono - self._last_saved < self.SAVE_INTERVAL:
            return
        now_wall = time.time()
        with self._lock:
            if not force and now_mono - self._last_saved < self.SAVE_INTERVAL:
                return
            self._last_saved = now_mono
            quarantine = {
                sid: {
                    "until_ts": round(now_wall + (until - now_mono), 1),
                    "level": self._level.get(sid, 1),
                    **({"manual": True} if sid in self._manual else {}),
                }
                for sid, until in self._until.items()
                if until > now_mono + 5.0
            }
            metrics = {
                sid: {
                    "ttfb_ms": round(e["ttfb_ms"], 1),
                    "bitrate_bps": int(round(e["bitrate_bps"])),
                    "samples": int(e["samples"]),
                }
                for sid, e in list(self._metrics.items())[:2000]
                if e.get("ttfb_ms", 0) > 0 or e.get("bitrate_bps", 0) > 0
            }
        payload = {"saved_at": int(now_wall), "quarantine": quarantine, "metrics": metrics}
        tmp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def quarantine(self, stream_id: str, *, seconds: int = MAX_QUARANTINE,
                   manual: bool = False, now: float | None = None) -> int:
        """Met immédiatement une source en quarantaine (p. ex. flux figé ou signalement manuel)."""
        sid = str(stream_id)
        now = time.monotonic() if now is None else now
        dur = max(60, min(self.MAX_QUARANTINE * 3, int(seconds)))
        with self._lock:
            self._until[sid] = max(self._until.get(sid, 0.0), now + dur)
            self._level[sid] = max(1, min(3, self._level.get(sid, 0) + 1))
            if manual:
                self._manual.add(sid)
        self.save(force=manual)
        return dur

    def record_failure(self, stream_id: str, *, now: float | None = None,
                       immediate: bool = False) -> int:
        sid = str(stream_id)
        now = time.monotonic() if now is None else now
        quarantined = 0
        with self._lock:
            recent = [t for t in self._fails.get(sid, ()) if now - t <= self.WINDOW]
            recent.append(now)
            self._fails[sid] = recent[-8:]
            if immediate or len(recent) >= self.MIN_FAILS:
                lvl = min(2, self._level.get(sid, 0))
                duration = min(self.MAX_QUARANTINE, self.BASE_QUARANTINE * (2 ** lvl))
                self._until[sid] = max(self._until.get(sid, 0.0), now + duration)
                self._level[sid] = lvl + 1
                quarantined = int(duration)
        if quarantined:
            self.save()
        return quarantined

    def record_success(self, stream_id: str) -> None:
        sid = str(stream_id)
        changed = False
        with self._lock:
            # Une seconde TV peut toujours recevoir des octets après un signalement.
            # Respecter sa durée, même si sa fermeture arrive après celle du premier écran.
            if sid in self._manual and self._until.get(sid, 0.0) > time.monotonic():
                return
            was_manual = sid in self._manual
            self._manual.discard(sid)
            changed = any((self._until.pop(sid, None), self._fails.pop(sid, None),
                           self._level.pop(sid, None), was_manual))
        if changed:
            self.save()

    def record_metrics(self, stream_id: str, *, ttfb_ms: float | None = None,
                       bitrate_bps: float | None = None) -> None:
        """Mémorise la vitesse de démarrage (TTFB en ms) et le débit moyen (EMA) d'une source."""
        sid = str(stream_id)
        with self._lock:
            entry = self._metrics.get(sid)
            if entry is None:
                if len(self._metrics) >= 2000:
                    for old_k in list(self._metrics.keys())[:400]:
                        self._metrics.pop(old_k, None)
                entry = {"ttfb_ms": 0.0, "bitrate_bps": 0.0, "samples": 0}
                self._metrics[sid] = entry
            alpha = 0.35
            if ttfb_ms is not None and ttfb_ms > 0:
                val = min(60_000.0, float(ttfb_ms))
                entry["ttfb_ms"] = val if entry["ttfb_ms"] <= 0 else (1 - alpha) * entry["ttfb_ms"] + alpha * val
                entry["samples"] = int(entry["samples"]) + 1
            if bitrate_bps is not None and bitrate_bps > 0:
                val = float(bitrate_bps)
                entry["bitrate_bps"] = val if entry["bitrate_bps"] <= 0 else (1 - alpha) * entry["bitrate_bps"] + alpha * val
        self.save()

    def metrics(self, stream_id: str) -> dict | None:
        with self._lock:
            entry = self._metrics.get(str(stream_id))
            return {
                "ttfb_ms": int(round(entry["ttfb_ms"])),
                "bitrate_bps": int(round(entry["bitrate_bps"])),
                "samples": int(entry["samples"]),
            } if entry else None

    def metrics_snapshot(self) -> dict[str, dict]:
        with self._lock:
            return {
                sid: {
                    "ttfb_ms": int(round(e["ttfb_ms"])),
                    "bitrate_bps": int(round(e["bitrate_bps"])),
                    "samples": int(e["samples"]),
                }
                for sid, e in self._metrics.items()
                if e.get("ttfb_ms", 0) > 0 or e.get("bitrate_bps", 0) > 0
            }

    def quarantined_seconds(self, stream_id: str, *, now: float | None = None) -> int:
        sid = str(stream_id)
        now = time.monotonic() if now is None else now
        with self._lock:
            until = self._until.get(sid, 0.0)
            if until <= now:
                self._until.pop(sid, None)
                self._manual.discard(sid)
                return 0
            return int(until - now)

    def is_manual(self, stream_id: str, *, now: float | None = None) -> bool:
        return self.quarantined_seconds(stream_id, now=now) > 0 and str(stream_id) in self._manual

    def reorder_quarantined(self, candidates: list[str], *, now: float | None = None,
                            manual_only: bool = False) -> list[str]:
        """Écarte en fin de liste les sources en quarantaine tout en gardant l'ordre exact des autres."""
        if len(candidates) <= 1:
            return list(candidates)
        now = time.monotonic() if now is None else now
        healthy, cooled = [], []
        for sid in candidates:
            q = self.quarantined_seconds(sid, now=now)
            if q > 0 and (not manual_only or str(sid) in self._manual):
                cooled.append(sid)
            else:
                healthy.append(sid)
        return healthy + cooled

    def reorder(self, candidates: list[str], *, now: float | None = None,
                quality_scores: dict[str, float] | None = None) -> list[str]:
        """Place les versions saines avant celles en quarantaine tout en gardant l'ordre de qualité.

        Quand ``quality_scores`` est fourni et que deux sources saines ont le même palier de qualité,
        privilégie celle dont le démarrage (TTFB) observé est nettement plus rapide.
        """
        if len(candidates) <= 1:
            return list(candidates)
        now = time.monotonic() if now is None else now
        healthy, cooled = [], []
        for idx, sid in enumerate(candidates):
            if self.quarantined_seconds(sid, now=now) > 0:
                cooled.append(sid)
            else:
                healthy.append((idx, sid))
        if quality_scores and len(healthy) > 1:
            with self._lock:
                ttfbs = {sid: self._metrics.get(str(sid), {}).get("ttfb_ms", 0.0) for _, sid in healthy}
            # On ne réordonne au sein d'un même palier que si au moins deux versions ont des mesures TTFB.
            # Regrouper par palier de qualité contigu pour préserver la priorité de qualité choisie.
            ranked: list[str] = []
            i = 0
            while i < len(healthy):
                tier = quality_scores.get(healthy[i][1])
                j = i + 1
                while j < len(healthy) and quality_scores.get(healthy[j][1]) == tier:
                    j += 1
                group = healthy[i:j]
                measured = [ttfbs[s] for _, s in group if ttfbs[s] > 0]
                if len(group) > 1 and len(measured) >= 2:
                    # Les non-mesurées restent à leur position médiane (1500 ms par défaut) pour ne pas être pénalisées.
                    med = sorted(measured)[len(measured) // 2]
                    # On privilégie une source nettement plus rapide (tranches de 250 ms pour éviter les oscillations).
                    group.sort(key=lambda pair: (int((ttfbs[pair[1]] or med) // 250), pair[0]))
                ranked.extend(s for _, s in group)
                i = j
            return ranked + cooled
        return [s for _, s in healthy] + cooled

    def reset(self, stream_id: str | None = None) -> None:
        with self._lock:
            if stream_id:
                sid = str(stream_id)
                self._fails.pop(sid, None)
                self._until.pop(sid, None)
                self._level.pop(sid, None)
                self._manual.discard(sid)
                self._metrics.pop(sid, None)
            else:
                self._fails.clear()
                self._until.clear()
                self._level.clear()
                self._manual.clear()
                self._metrics.clear()
        self.save(force=True)

    def snapshot(self, *, now: float | None = None) -> dict[str, int]:
        now = time.monotonic() if now is None else now
        with self._lock:
            out: dict[str, int] = {}
            for sid, until in list(self._until.items()):
                if until > now:
                    out[sid] = int(until - now)
                else:
                    self._until.pop(sid, None)
                    self._manual.discard(sid)
            return out


class StreamManager:
    def __init__(self, limit_for: Callable[[str], int], *, takeover: bool = True, history_path: str | None = None,
                 health_path: str | None = None,
                 reservation_for: Callable[[str], tuple[str, int] | None] | None = None,
                 seats_for: Callable[[str], list[dict]] | None = None):
        self.journal = None
        self.monitor = None
        self.watch = None
        self.analysis_enabled = False
        self._limit_for = limit_for
        self._seats_for = seats_for
        self._reservation_for = reservation_for
        self.takeover = takeover
        self.health = VersionHealth(health_path)
        self._lock = threading.Lock()
        self._sessions: dict[int, StreamSession] = {}
        self._manual_returns = {}
        self._cooldown: dict[tuple[str, str, str, str], float] = {}
        self._freed: dict[str, float] = {}   # {abonnement: dernière connexion fermée par nous}
        self._history_path = Path(history_path) if history_path else None
        self._history: deque[dict] = deque(maxlen=HISTORY_SIZE)
        self._history_lock = threading.Lock()
        if self._history_path is not None:
            try:
                data = json.loads(self._history_path.read_text(encoding="utf-8"))
                self._history.extend(r for r in data if isinstance(r, dict))
            except (OSError, ValueError, TypeError):
                pass

    # ---------------------------------------------------------- historique
    def _record(self, session: StreamSession) -> None:
        session.combined_choice = None
        if session.signal:
            session.signal.close()
        if session.kind == "segment":
            return
        session.trace("server", "stop", bytes=session.bytes, seconds=int(time.time() - session.started),
                      switches=session.switches, retries=session.refused, open_ms=session.open_ms)
        entry = {"started_at": int(session.started), "seconds": int(time.time() - session.started),
                 "kind": session.kind, "item_id": session.item_id, "label": session.channel or session.label,
                 "device": session.device, "device_id": str(session.device_id or ""), "client": session.client, "switches": session.switches,
                 "bytes": session.bytes, "provider": str(session.served_provider or session.provider),
                 **session.playback(),
                 "resumes": session.resumes, "refused": session.refused, "open_ms": session.open_ms,
                 "profile": str(session.consumer_profile or session.provider)}
        with self._history_lock:
            self._history.append(entry)
            self._save_history()

    def _save_history(self) -> None:
        """Écrit l'historique sur disque (appelé avec ``_history_lock`` tenu)."""
        if self._history_path is not None:
            try:
                self._history_path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".history-", suffix=".tmp", dir=str(self._history_path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(list(self._history), f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self._history_path)
            except OSError:
                LOG.warning("Historique des lectures non enregistré")

    def history(self) -> list[dict]:
        """Lectures terminées, de la plus récente à la plus ancienne."""
        with self._history_lock:
            return list(reversed(self._history))

    def clear_history(self, provider: str | None = None, *, device: str | None = None) -> None:
        """Vide l'historique (tout, ou filtré par abonnement et/ou personne/appareil)."""
        def _matches(entry: dict) -> bool:
            if provider and str(entry.get("provider") or "1") != provider:
                return False
            if device:
                dev = str(entry.get("device") or "").strip()
                key = dev if dev else (f"ip:{entry.get('client')}" if entry.get("client") else "unknown")
                if key != device:
                    return False
            return True

        with self._history_lock:
            if provider or device:
                kept = [e for e in self._history if not _matches(e)]
                self._history.clear()
                self._history.extend(kept)
                self._save_history()
                return
            self._history.clear()
            if self._history_path is not None:
                try:
                    self._history_path.unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------ interne
    def _expire(self) -> None:
        now = time.monotonic()
        for sid, s in list(self._sessions.items()):
            if s.virtual and now - s.last_activity > HLS_IDLE_SECONDS:
                s.closed.set()
                del self._sessions[sid]
                s.trace("server", "expired", age=int(now - s.last_activity))
                threading.Thread(target=self._record, args=(s,), daemon=True).start()
        for key, until in list(self._cooldown.items()):
            if until < now:
                del self._cooldown[key]

    def note_freed(self, provider: str) -> None:
        """Une connexion de cet abonnement vient d'être fermée : le fournisseur peut la compter encore un moment."""
        if provider:
            self._freed[str(provider)] = time.monotonic()

    def freed_ago(self, provider: str) -> float:
        """Secondes depuis la dernière connexion fermée par nous sur cet abonnement (infini si aucune)."""
        freed = self._freed.get(str(provider))
        return time.monotonic() - freed if freed is not None else float("inf")

    def limit(self, provider: str = "1") -> int:
        try:
            return max(0, int(self._limit_for(provider)))
        except Exception:
            return 0

    def reservation(self, provider: str = "1") -> tuple[str, int] | None:
        """Retourne ``(espace_bénéficiaire, connexions_garanties)`` si cet abonnement a une réservation."""
        fn = self._reservation_for
        if fn is None:
            from . import settings
            fn = settings.reservation_for
        try:
            res = fn(str(provider))
        except Exception:
            return None
        if not res:
            return None
        prof, count = str(res[0] or ""), int(res[1] or 0)
        return (prof, count) if prof and count > 0 else None

    def seats(self, provider: str = "1") -> tuple[dict[str, str], int] | None:
        """``({appareil: personne}, connexions de secours)`` si les connexions sont attribuées par personne.

        Sans effet si l'abonnement a moins de connexions que de personnes (partage habituel)."""
        fn = self._seats_for
        if fn is None:
            from . import settings
            fn = settings.seats_for
        try:
            people = fn(str(provider)) or []
        except Exception:
            return None
        limit = self.limit(provider)
        if not people or len(people) > limit:
            return None
        return {d: p["name"] for p in people for d in p["devices"]}, limit - len(people)

    @staticmethod
    def _seat_victims(active: list[StreamSession], owners: dict[str, str], pool: int,
                      new: list[set[str]]) -> list[StreamSession] | None:
        """Lectures dont l'arrêt fait de la place, les moins prioritaires puis les plus anciennes d'abord
        (``None`` = tout tient déjà). La seule lecture d'une personne n'y figure jamais, sauf si elle ouvre ``new``."""
        who = [s.people(owners) for s in active]
        missing = _without_seat(who + new, pool)
        if not missing:
            return None
        count: dict[str, int] = {}
        for people in who + new:
            for name in people:
                count[name] = count.get(name, 0) + 1
        useful = [s for i, s in enumerate(active)
                  if _without_seat(who[:i] + who[i + 1:] + new, pool) < missing
                  and all(count[name] > 1 for name in who[i] if name)]
        return sorted(useful, key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), s.started))

    def _make_seat(self, active: list[StreamSession], seats: tuple[dict[str, str], int], provider: str, *, client: str,
                   device: str, device_id: str, priority: str, evict: Callable[[StreamSession], None]) -> None:
        """Libère la place de cette lecture : une personne ne remplace que sa propre lecture, les autres appareils
        ne se partagent que le secours."""
        owners, pool = seats
        me = owners.get(str(device_id or ""), "")
        rank = PRIORITY_RANK.get(priority, 1)
        if not me and pool == 0:
            raise LimitReached(0, reserved_profile=provider)
        while (useful := self._seat_victims(active, owners, pool, [{me}])) is not None:
            mine = [s for s in useful if me in s.people(owners)]
            zapping = [s for s in mine if s.client == client and s.device == device]
            if zapping:
                evict(zapping[0])
                continue
            if me and not mine and useful:
                evict(useful[0])          # sa place est prise par une lecture en trop (réglage modifié à chaud)
                continue
            allowed = [s for s in mine if PRIORITY_RANK.get(s.priority, 1) >= rank] if self.takeover else []
            if not allowed:
                if me:
                    raise LimitReached(1, mine[0] if mine else None, person=me)
                raise LimitReached(pool, mine[0] if mine and self.takeover else None, reserved_profile=provider)
            alone = [s for s in allowed if s.people(owners) == {me}]
            evict((alone or allowed)[0])

    def enforce_seats(self, provider: str) -> int:
        """Nouvelle répartition par personne : arrête les lectures en trop."""
        provider = str(provider)
        seats = self.seats(provider)
        victims: list[StreamSession] = []
        with self._lock:
            self._expire()
            while seats:
                active = [s for s in self._sessions.values() if s.provider == provider]
                useful = self._seat_victims(active, *seats, [])
                if not useful:
                    break
                victim = min(useful, key=lambda s: (s.people(seats[0]) != {""}, useful.index(s)))
                del self._sessions[victim.id]
                self._cooldown[victim.key] = time.monotonic() + COOLDOWN_SECONDS
                victims.append(victim)
        for s in victims:
            s.cancel()
            if s.virtual:
                self._record(s)
        return len(victims)

    # ------------------------------------------------------------- public
    def acquire(self, *, kind: str, item_id: str, client: str, provider: str = "1", label: str = "",
                virtual: bool = False, device: str = "", priority: str = "normal", device_id: str = "",
                consumer_profile: str = "", max_connections: int = 0,
                playback_scope: tuple | None = None) -> StreamSession:
        """Réserve une connexion fournisseur pour une lecture ; coupe une autre lecture si nécessaire."""
        provider = str(provider)
        caller = str(consumer_profile or provider)
        dev_limit = max(0, int(max_connections or 0))
        evicted: list[StreamSession] = []
        with self._lock:
            self._expire()
            key = (client, device, kind, item_id)
            if client == WATCH:
                if not self.watch or not self.watch.allowed(device_id, playback_scope):
                    raise EvictedRecently()
                if any(s.client != WATCH or s.playback_scope != playback_scope for s in self._sessions.values()):
                    raise LimitReached(0)
            else:
                # La veille est exclusive et cède sa place avant tout calcul de quota.
                for probe in list(self._sessions.values()):
                    if probe.client == WATCH:
                        del self._sessions[probe.id]
                        probe.cancel()
                        self.watch.interrupt()
                        threading.Thread(target=self._record, args=(probe,), daemon=True).start()
            if key in self._cooldown:
                raise EvictedRecently()
            if virtual:
                for s in self._sessions.values():
                    if (s.virtual and s.key == key and not s.cancelled.is_set()
                            and s.playback_scope == playback_scope):
                        s.touch()
                        return s
            # Même appareil, même contenu (avance rapide, reconnexion) : on remplace l'ancienne connexion.
            for s in list(self._sessions.values()):
                if s.key == key:
                    s.cancel()
                    del self._sessions[s.id]
                    evicted.append(s)
            # Quota propre à l'appareil (ex. « 1 écran max ») : ne touche jamais aux autres appareils ni au secours.
            if dev_limit > 0 and device_id:
                dev_active = sorted(
                    (s for s in self._sessions.values() if s.exclusive_to_device(device_id)),
                    key=lambda s: s.started,
                )
                while len(dev_active) >= dev_limit:
                    same_ip = [s for s in dev_active if s.client == client]
                    if not same_ip and not self.takeover:
                        raise LimitReached(dev_limit, dev_active[0], device_limit=True)
                    victim = (same_ip or dev_active)[0]
                    dev_active.remove(victim)
                    victim.cancel()
                    del self._sessions[victim.id]
                    evicted.append(victim)
                    if victim.client != client:
                        self._cooldown[victim.key] = time.monotonic() + COOLDOWN_SECONDS
                    LOG.info("Limite de %d écran(s) pour « %s » : arrêt de « %s » (%s) pour « %s »",
                             dev_limit, device or device_id, victim.label or victim.item_id,
                             victim.client, label or item_id)
            limit = self.limit(provider)
            if limit:
                active = sorted((s for s in self._sessions.values() if s.provider == provider),
                                key=lambda s: s.started)
                rank = PRIORITY_RANK.get(priority, 1)
                res = self.reservation(provider)
                res_profile, res_count = (res[0], min(res[1], limit)) if res else ("", 0)

                def _evict(victim: StreamSession) -> None:
                    active.remove(victim)
                    victim.cancel()
                    del self._sessions[victim.id]
                    evicted.append(victim)
                    if (victim.client, victim.device) != (client, device):
                        # L'autre appareil va réessayer tout seul : on l'en empêche quelques secondes.
                        self._cooldown[victim.key] = time.monotonic() + COOLDOWN_SECONDS
                    LOG.info("Limite de %d connexion(s) : arrêt de « %s » (%s) pour « %s »",
                             limit, victim.label or victim.item_id, victim.client, label or item_id)

                seats = self.seats(provider)
                if seats:
                    self._make_seat(active, seats, provider, client=client, device=device, device_id=device_id,
                                    priority=priority, evict=_evict)
                elif res_count > 0:
                    shared_cap = max(0, limit - res_count)
                    is_owner = (caller == res_profile)
                    if not is_owner:
                        # Autre espace (secours / mélange) : plafonné à shared_cap, ne touche jamais aux
                        # connexions réservées de res_profile (peut seulement reprendre un emprunt excédentaire).
                        if shared_cap == 0:
                            owner_now = [s for s in active if s.uses_profile(res_profile)]
                            raise LimitReached(0, owner_now[0] if owner_now else None, reserved_profile=res_profile)
                        while True:
                            owner_now = [s for s in active if s.uses_profile(res_profile)]
                            other_now = [s for s in active if not s.uses_profile(res_profile)]
                            if len(other_now) < shared_cap and len(active) < limit:
                                break
                            same_client = [s for s in other_now if s.client == client and s.device == device]
                            if same_client:
                                _evict(same_client[0])
                                continue
                            if len(other_now) >= shared_cap:
                                if not self.takeover:
                                    raise LimitReached(shared_cap, reserved_profile=res_profile)
                                others = sorted((s for s in other_now if PRIORITY_RANK.get(s.priority, 1) >= rank),
                                                key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), s.started))
                                if not others:
                                    raise LimitReached(shared_cap, other_now[0], reserved_profile=res_profile)
                                _evict(others[0])
                                continue
                            # len(other_now) < shared_cap et len(active) >= limit ⇒ res_profile emprunte une
                            # connexion du pool de secours (Option B) : le secours la reprend en protégeant la 1ʳᵉ.
                            if not self.takeover:
                                raise LimitReached(limit, owner_now[0] if owner_now else None,
                                                   reserved_profile=res_profile)
                            borrowed = sorted(owner_now, key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), -s.started))
                            _evict(borrowed[0])
                    else:
                        # Espace bénéficiaire (Option B : res_count garanties, peut emprunter les places libres
                        # du secours, sans jamais couper une lecture du secours dans son quota).
                        while len(active) >= limit:
                            owner_now = [s for s in active if s.uses_profile(res_profile)]
                            other_now = [s for s in active if not s.uses_profile(res_profile)]
                            same_client = [s for s in owner_now if s.client == client and s.device == device]
                            if same_client:
                                _evict(same_client[0])
                                continue
                            if len(owner_now) < res_count and other_now:
                                # Sa connexion garantie est encore occupée par le secours (réglage modifié à chaud).
                                victims = sorted(other_now, key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), s.started))
                                _evict(victims[0])
                                continue
                            if not self.takeover:
                                raise LimitReached(limit)
                            others = sorted((s for s in owner_now if PRIORITY_RANK.get(s.priority, 1) >= rank),
                                            key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), s.started))
                            if not others:
                                raise LimitReached(limit, owner_now[0] if owner_now else active[0])
                            _evict(others[0])
                else:
                    while len(active) >= limit:
                        # Même appareil (même adresse et même appareil connu) : il change de chaîne, on remplace.
                        same_client = [s for s in active if s.client == client and s.device == device]
                        if not same_client and not self.takeover:
                            # Reprise désactivée : on ne coupe jamais un autre appareil.
                            raise LimitReached(limit)
                        # Un autre appareil n'est coupé que s'il n'est pas plus prioritaire (le moins prioritaire,
                        # puis le plus ancien) : la TV « haute » du salon n'est jamais coupée par la chambre.
                        others = sorted((s for s in active if PRIORITY_RANK.get(s.priority, 1) >= rank),
                                        key=lambda s: (-PRIORITY_RANK.get(s.priority, 1), s.started))
                        if not same_client and not others:
                            raise LimitReached(limit, active[0])
                        _evict((same_client or others)[0])
            session = StreamSession(kind=kind, item_id=item_id, client=client, provider=provider,
                                    label=label, virtual=virtual, device=device, priority=priority,
                                    device_id=device_id, consumer_profile=caller)
            session.playback_scope = playback_scope
            session.analysis_enabled = self.analysis_enabled
            session.journal = self.journal
            session.trace("server", "start")
            self._sessions[session.id] = session
        # Laisser le temps aux connexions coupées de se fermer avant d'en ouvrir une nouvelle.
        for victim in evicted:
            victim.trace("server", "replaced", target=session.item_id, bytes=victim.bytes,
                         seconds=int(time.monotonic() - victim._started_mono))
            victim.closed.wait(1.5)
            self.note_freed(victim.provider if victim.virtual else victim.slot_provider)
        return session

    def start_delay(self, window: float = 20) -> float:
        """Secondes de calme encore souhaitées après le démarrage d'une lecture (priorité à la vidéo :
        les appels de guide attendent pour ne pas faire refuser le flux par le fournisseur)."""
        with self._lock:
            starts = [s.started for s in self._sessions.values() if not s.virtual]
        if not starts:
            return 0.0
        return max(0.0, max(starts) + window - time.time())

    def move(self, session: StreamSession, provider: str, *, check_only: bool = False) -> bool:
        """Bascule vers une version d'un autre fournisseur : la place est prise chez lui, sans couper personne.

        Retourne ``False`` si ce fournisseur n'a plus de place (ou si la place est réservée à un autre espace)."""
        provider = str(provider)
        with self._lock:
            self._expire()
            limit = self.limit(provider)
            active = [s for s in self._sessions.values() if s.provider == provider and s is not session]
            if limit and len(active) >= limit:
                return False
            seats = self.seats(provider)
            if seats:
                people = [s.people(seats[0]) for s in active]
                if _without_seat(people + [session.people(seats[0])], seats[1]) > _without_seat(people, seats[1]):
                    return False
            res = None if seats else self.reservation(provider)
            if limit and res:
                res_profile, res_count = res[0], min(res[1], limit)
                if res_count > 0 and not session.uses_profile(res_profile):
                    shared_cap = max(0, limit - res_count)
                    other_used = sum(1 for s in active if not s.uses_profile(res_profile))
                    if other_used >= shared_cap:
                        return False
            if not check_only:
                session.provider = provider
            return True

    def release(self, session: StreamSession) -> None:
        with self._lock:
            if self._sessions.get(session.id) is session:
                del self._sessions[session.id]
        self.note_freed(session.slot_provider)
        session.closed.set()
        self._record(session)

    def try_join_hls(self, item_id: str, *, client: str, device: str = "", priority: str = "normal",
                     device_id: str = "", consumer_profile: str = "",
                     playback_scope: tuple | None = None) -> StreamSession | None:
        """Rejoint une session HLS virtuelle active pour la même chaîne (partage multi-écrans HLS)."""
        key_id = str(item_id)
        if self.in_cooldown(client, device, "hls", key_id):
            return None
        now = time.monotonic()
        with self._lock:
            self._expire()
            for session in self._sessions.values():
                if (session.virtual and session.kind == "hls" and session.item_id == key_id
                        and (client == WATCH) == (session.client == WATCH)
                        and session.playback_scope == playback_scope
                        and not session.cancelled.is_set() and now - session.last_activity < 20):
                    # Éviter de dupliquer le même écran déjà présent dans la session
                    with session._vlock:
                        already = any(v["client"] == client and v["device"] == device
                                      for v in session._viewers.values())
                    if not already:
                        session.add_viewer(client=client, device=device, priority=priority,
                                           device_id=device_id, consumer_profile=consumer_profile)
                    session.touch()
                    return session
        return None

    def watching(self):
        with self._lock:
            return next((s for s in self._sessions.values() if s.client == WATCH), None)

    def is_active(self, session: StreamSession) -> bool:
        return not session.cancelled.is_set()

    def stop(self, session_id: int, *, cooldown: bool = True) -> bool:
        """Arrête une lecture. ``cooldown=False`` (aperçu fermé) : la chaîne peut être relancée tout de suite."""
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                return False
            if cooldown:
                self._cooldown[session.key] = time.monotonic() + COOLDOWN_SECONDS
        session.cancel()
        if session.virtual:
            self._record(session)
        return True

    @staticmethod
    def _return_key(session):
        return (session.kind, session.client, session.device_id, session.device,
                session.versions[0], session.playback_scope)

    def follow_manual_switch(self, session: StreamSession) -> None:
        """Relier la TV qui se reconnecte à sa demande. Ne jamais modifier les sources éligibles."""
        with self._lock:
            previous = self._manual_returns.pop(self._return_key(session), None)
        if previous:
            until, sid, provider = previous
            if time.monotonic() < until and sid in session.versions:
                session.reconnect_from = sid, provider
                session.reason = "manual"

    def force_switch(self, session_id: int, *, duration: int = VersionHealth.MAX_QUARANTINE) -> dict | None:
        """Signale la source en cours comme figée : quarantaine manuelle + coupure sans délai de blocage.

        Le lecteur TV se reconnecte aussitôt (ou au prochain zapping) directement sur une version de secours.
        """
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                return None
            # Ne jamais bloquer le lecteur (cooldown) : on veut qu'il reprenne immédiatement sur le secours.
            self._cooldown.pop(session.key, None)
            bad_sid = str(session.active_sid or session.item_id)
            session.reason = "manual"
            if session.served_sid == bad_sid and session.has_backups:
                now = time.monotonic()
                self._manual_returns = {k: v for k, v in self._manual_returns.items() if v[0] > now}
                if len(self._manual_returns) >= 256:
                    self._manual_returns.pop(next(iter(self._manual_returns)))
                self._manual_returns[self._return_key(session)] = now + 45, bad_sid, session.served_provider
        session.trace("server", "manual")
        dur = self.health.quarantine(bad_sid, seconds=duration, manual=True)
        LOG.info("Bascule manuelle demandée : source %s mise en quarantaine (%d min) pour « %s »",
                 bad_sid, dur // 60, session.channel or session.label or session.item_id)
        session.cancel()
        if session.virtual:
            self._record(session)
        return {
            "id": session.id,
            "kind": session.kind,
            "item_id": session.item_id,
            "bad_sid": bad_sid,
            "channel": session.channel or session.label or session.item_id,
            "device": session.device,
            "client": session.client,
            "duration": dur,
            "has_backups": bool(session.has_backups),
        }

    def stop_device(self, device_id: str) -> int:
        """Coupe immédiatement toutes les lectures en cours d'un appareil (p. ex. mis en pause)."""
        if not device_id:
            return 0
        with self._lock:
            victims = [s for s in self._sessions.values() if s.device_id == device_id]
            for s in victims:
                self._sessions.pop(s.id, None)
        for s in victims:
            s.cancel()
            if s.virtual:
                self._record(s)
        return len(victims)

    def enforce_device_limit(self, device_id: str, max_connections: int) -> int:
        """Coupe les lectures excédentaires (les plus anciennes) si un appareil dépasse son nouveau quota."""
        cap = max(0, int(max_connections or 0))
        if not device_id or cap <= 0:
            return 0
        with self._lock:
            self._expire()
            active = sorted(
                (s for s in self._sessions.values() if s.exclusive_to_device(device_id)),
                key=lambda s: s.started,
            )
            excess = max(0, len(active) - cap)
            victims = active[:excess]
            for s in victims:
                self._sessions.pop(s.id, None)
                self._cooldown[s.key] = time.monotonic() + COOLDOWN_SECONDS
        for s in victims:
            s.cancel()
            if s.virtual:
                self._record(s)
        return len(victims)

    def list(self) -> list[dict]:
        with self._lock:
            self._expire()
            return [s.as_dict() for s in sorted(self._sessions.values(), key=lambda s: s.started)]

    def busy(self, idle_seconds: float = 8) -> int:
        """Lectures réellement actives (une session HLS sans requête depuis ``idle_seconds`` ne compte pas :
        aperçu fermé dans le navigateur, lecteur arrêté)."""
        with self._lock:
            self._expire()
            now = time.monotonic()
            return sum(1 for s in self._sessions.values() if not s.virtual or now - s.last_activity < idle_seconds)

    def count(self, provider: str | None = None) -> int:
        with self._lock:
            self._expire()
            return sum(1 for s in self._sessions.values() if provider is None or s.provider == provider)

    def in_cooldown(self, client: str, device: str, kind: str, item_id: str) -> bool:
        with self._lock:
            self._expire()
            return (client, device, kind, item_id) in self._cooldown

    def close_all(self) -> int:
        """Arrêt propre (SIGTERM) : coupe toutes les sessions fournisseur et persiste l'état de santé."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.cancel()
            if session.virtual:
                self._record(session)
        for session in sessions:
            if not session.virtual:
                session.closed.wait(1.0)
        self.health.save(force=True)
        return len(sessions)


def _shutdown_upstream(upstream) -> None:
    """Ferme immédiatement la socket fournisseur (SHUT_RDWR + close) pour débloquer instantanément un read() en cours."""
    if upstream is None:
        return
    sock = None
    fp = getattr(upstream, "fp", None)
    if fp is not None:
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None) if raw is not None else getattr(fp, "_sock", None)
    if sock is None:
        sock = getattr(upstream, "_sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
    try:
        upstream.close()
    except Exception:
        pass


def _ts_align(chunk: bytes) -> bytes:
    """Aligne un bloc sur une frontière de paquet MPEG-TS (0x47 tous les 188 octets) si détectée."""
    if len(chunk) >= 376:
        limit = min(188, len(chunk) - 188)
        for idx in range(limit):
            if chunk[idx] == 0x47 and chunk[idx + 188] == 0x47:
                return chunk[idx:]
    return b""


def _extract_pat_pmt(aligned: bytes) -> tuple[bytes, bytes, int]:
    """Extrait les paquets MPEG-TS PAT (PID 0) et PMT (PID annoncé par la PAT) d'un bloc aligné.

    Retourne ``(pat_packet_188, pmt_packet_188, pmt_pid)``.
    """
    pat = b""
    pmt = b""
    pmt_pid = -1
    n = len(aligned)
    # Première passe : repérer la PAT (PID 0x0000) pour connaître le PID de la PMT
    for off in range(0, n - 187, 188):
        if aligned[off] != 0x47:
            break
        pid = ((aligned[off + 1] & 0x1F) << 8) | aligned[off + 2]
        if pid == 0 and not pat:
            pat = aligned[off:off + 188]
            # Parse minimal de la table PAT (si payload_unit_start_indicator=1 et pas d'adaptation complexe)
            afc = (aligned[off + 3] >> 4) & 0x03
            if (aligned[off + 1] & 0x40) and afc in (1, 3):
                pos = off + 4
                if afc == 3:
                    pos += 1 + aligned[pos]
                if pos < off + 180:
                    pos += 1 + aligned[pos]  # pointer_field
                    if pos + 12 <= off + 188 and aligned[pos] == 0x00:
                        sec_len = ((aligned[pos + 1] & 0x0F) << 8) | aligned[pos + 2]
                        end = min(off + 188 - 4, pos + 3 + sec_len - 4)
                        p = pos + 8
                        while p + 4 <= end:
                            prog_num = (aligned[p] << 8) | aligned[p + 1]
                            cand_pid = ((aligned[p + 2] & 0x1F) << 8) | aligned[p + 3]
                            if prog_num != 0 and cand_pid > 0:
                                pmt_pid = cand_pid
                                break
                            p += 4
            break
    if pmt_pid > 0:
        for off in range(0, n - 187, 188):
            if aligned[off] != 0x47:
                break
            pid = ((aligned[off + 1] & 0x1F) << 8) | aligned[off + 2]
            if pid == pmt_pid:
                pmt = aligned[off:off + 188]
                break
    return pat, pmt, pmt_pid


_VIDEO_STREAM_TYPES = frozenset({0x01, 0x02, 0x10, 0x1B, 0x24, 0x42, 0xEA})
_AUDIO_STREAM_TYPES = frozenset({0x03, 0x04, 0x0F, 0x11, 0x81, 0x84, 0x87})  # MP2, AAC, AC-3, E-AC-3
_AUDIO_DESCRIPTORS = frozenset({0x6A, 0x7A, 0x7B, 0x7C})   # données privées (type 0x06) : AC-3, E-AC-3, DTS, AAC
_PTS_WRAP = 1 << 33


def _pes_pts(data: bytes, pos: int) -> int:
    """Horodatage (90 kHz) d'un en-tête PES commençant à ``pos`` ; 0 s'il est absent ou invalide."""
    if (data[pos + 6] & 0xC0) != 0x80 or data[pos + 8] < 5 or not data[pos + 7] & 0x80:
        return 0
    b0, b1, b2, b3, b4 = data[pos + 9:pos + 14]
    if not (b0 & 0x01 and b2 & 0x01 and b4 & 0x01):
        return 0
    return ((b0 & 0x0E) << 29) | (b1 << 22) | ((b2 & 0xFE) << 14) | (b3 << 7) | ((b4 & 0xFE) >> 1)



class TsFreezeDetector:
    """Garde-fou MPEG-TS léger (100 % stdlib) détectant un flux live figé même quand des octets arrivent.

    Détecte des pannes réelles d'encodeur/fournisseur qui échappent au timeout TCP :
    1. ``null`` : ≥ 95 % de paquets nuls (PID 0x1FFF) ou PSI seuls pendant ``freeze_seconds`` ;
    2. ``no-video`` : PID vidéo annoncé par la PMT (ou observé) mais 0 paquet vidéo pendant ``freeze_seconds`` ;
    3. ``pts`` : horodatages PTS vidéo figés ou bouclant sur le même tampon pendant ``freeze_seconds`` ;
    4. ``low-bitrate`` : flux vidéo tombé sous 16 Ko/s (~128 kbit/s) dès le départ ou en cours de lecture
       pendant ``low_bitrate_seconds`` (les radios sans PID vidéo ne sont jamais concernées) ;
    5. ``no-audio`` : le son, présent jusque-là, a disparu depuis ``freeze_seconds / 2`` alors que l'image continue ;
    6. ``audio-shift`` : grand désaccord des horloges ou dérive durable par rapport au décalage habituel ;
    7. ``video-gaps``, ``audio-gaps`` : pertes ou trous répétés dans une piste identifiée.

    Inerte sur les payloads non-MPEG-TS ou trop courts (< 20 paquets 0x47 alignés).
    """

    MIN_TS_PACKETS = 20
    MAX_SCAN_PACKETS = 192       # ~36 Ko par échantillon en régime nominal (< 0,15 ms CPU)
    MAX_AUDIO_SHIFT = 5          # secondes d'écart entre le son et l'image (normal : moins de 2)
    MAX_SEEN_PTS = 2000          # ~40–80 s de PTS uniques (résolution 10 ms)
    MIN_VIDEO_BITRATE_BPS = 16 * 1024

    def __init__(self, *, freeze_seconds: float = 20.0, low_bitrate_seconds: float = 22.0,
                 min_bitrate_bps: float = MIN_VIDEO_BITRATE_BPS, sample_interval: float = 0.35):
        self.freeze_seconds = max(1.0, float(freeze_seconds))
        self.audio_seconds = max(1.0, self.freeze_seconds / 2)   # sans son, inutile d'attendre aussi longtemps
        self.low_bitrate_seconds = max(self.freeze_seconds, float(low_bitrate_seconds))
        self.min_bitrate_bps = max(1024.0, float(min_bitrate_bps))
        self.sample_interval = max(0.0, float(sample_interval))
        self.pmt_pid = -1
        self.video_pids: set[int] = set()
        self.audio_pids: set[int] = set()
        self._pmt_parsed = False
        self._last_audio_pkt_at = 0.0        # 0 : aucun son entendu, rien à surveiller
        self._video_pts = self._audio_pts = 0
        self._shifted_since = 0.0
        self.ts_packets = 0
        self.has_seen_pts = False
        self.reason = ""
        self._seen_pts_set: set[int] = set()
        self._seen_pts_fifo: deque[int] = deque()
        self._started_at = 0.0
        self._last_scan_at = 0.0
        self._null_only_since = 0.0
        self._last_video_pkt_at = 0.0
        self._last_fresh_pts_at = 0.0
        self._low_rate_since = 0.0
        self._bytes_window: deque[tuple[float, int]] = deque()
        self._last_feed = 0.0
        self._active = 0.0                   # temps de réception, sans les silences entre deux paquets
        self._active_at_audio = 0.0
        self._active_at_video = 0.0
        self.audio = AudioContinuity()
        self.video = VideoContinuity()

    @property
    def gap_ms(self):
        if self.reason == "audio-gaps":
            return self.audio.gap_ms
        if self.reason in ("video-gaps", "audio-shift"):
            return self.video.gap_ms or None
        return None

    def _record_bytes(self, nbytes: int, now: float) -> float:
        if nbytes > 0:
            if self._bytes_window and now - self._bytes_window[-1][0] < 0.25:
                ts, tot = self._bytes_window[-1]
                self._bytes_window[-1] = (ts, tot + nbytes)
            else:
                self._bytes_window.append((now, nbytes))
        cutoff = now - 6.0
        while len(self._bytes_window) > 1 and self._bytes_window[0][0] < cutoff:
            self._bytes_window.popleft()
        if not self._bytes_window:
            return 0.0
        span = max(1.0, min(6.0, now - max(self._started_at, cutoff)))
        return sum(b for _, b in self._bytes_window) / span

    def _parse_pmt_pids(self, data: bytes, off: int) -> None:
        afc = (data[off + 3] >> 4) & 0x03
        if not (data[off + 1] & 0x40) or afc not in (1, 3):
            return
        pos = off + 4
        if afc == 3:
            if pos >= off + 188:
                return
            pos += 1 + data[pos]
        if pos >= off + 180:
            return
        pos += 1 + data[pos]  # pointer_field
        if pos + 16 > off + 188 or data[pos] != 0x02:
            return
        sec_len = ((data[pos + 1] & 0x0F) << 8) | data[pos + 2]
        sec_end = min(off + 188 - 4, pos + 3 + sec_len - 4)
        prog_info_len = ((data[pos + 10] & 0x0F) << 8) | data[pos + 11]
        q = pos + 12 + prog_info_len
        while q + 5 <= sec_end:
            stype = data[q]
            epid = ((data[q + 1] & 0x1F) << 8) | data[q + 2]
            es_len = ((data[q + 3] & 0x0F) << 8) | data[q + 4]
            if stype in _VIDEO_STREAM_TYPES and 0 < epid < 0x1FFF:
                self.video_pids.add(epid)
            elif 0 < epid < 0x1FFF and (stype in _AUDIO_STREAM_TYPES or (
                    stype == 0x06 and self._has_audio_descriptor(data[q + 5:min(q + 5 + es_len, sec_end)]))):
                self.audio_pids.add(epid)
            q += 5 + es_len
        self._pmt_parsed = True

    @staticmethod
    def _has_audio_descriptor(info: bytes) -> bool:
        pos = 0
        while pos + 2 <= len(info):
            if info[pos] in _AUDIO_DESCRIPTORS:
                return True
            pos += 2 + info[pos + 1]
        return False

    @property
    def media_stale(self) -> bool:
        """Retirer une confirmation si une piste manque pendant quatre secondes de réception.

        Sur une rafale répartie entre plusieurs lectures HTTP, les paquets son et image
        n'arrivent pas dans le même bloc. Le délai entre deux rafales ne suffit pas.
        """
        return self._active - min(self._active_at_audio, self._active_at_video) >= 4

    @property
    def audio_video_progress(self) -> bool:
        """Les horodatages vidéo avancent et des paquets audio sont arrivés sur cette connexion."""
        return (not self.reason and len(self._seen_pts_set) >= 3 and self._last_audio_pkt_at > 0
                and abs(self._last_audio_pkt_at - self._last_fresh_pts_at) < 2)

    def feed(self, chunk: bytes, *, now: float | None = None) -> str:
        """Analyse un bloc entrant. Retourne ``""`` si sain ou la raison du gel détecté."""
        if self.reason:
            return self.reason
        if not chunk:
            return ""
        now = time.monotonic() if now is None else now
        if self._started_at == 0.0:
            self._started_at = self._last_feed = now
        self._active += min(max(0.0, now - self._last_feed), 1.0)
        self._last_feed = now
        rate = self._record_bytes(len(chunk), now)
        # Ce contrôle doit précéder le sous-échantillonnage vidéo. Sinon les paquets
        # ignorés volontairement ressembleraient à des pertes sur le réseau.
        track = next(iter(self.audio_pids)) if self._pmt_parsed and len(self.audio_pids) == 1 else None
        if self.audio.feed(chunk, track) and self.video_pids and self.has_seen_pts:
            self.reason = "audio-gaps"
            return self.reason
        video = next(iter(self.video_pids)) if self._pmt_parsed and len(self.video_pids) == 1 else None
        reason = self.video.feed(chunk, video, track, now)
        if reason and self.has_seen_pts:
            self.reason = reason
            return reason

        # Échantillonnage léger uniquement quand le flux vidéo vient de prouver qu'il progresse :
        # si aucun PTS frais n'a été vu depuis > 2 s, on scanne tout le bloc (évite de rater un PES après une grosse I-frame 4K/FHD).
        recently_healthy = (
            self.ts_packets >= 200
            and (not self.has_seen_pts or (self._last_fresh_pts_at > 0 and (now - self._last_fresh_pts_at) < 2.0))
            and (not self.video_pids or (self._last_video_pkt_at > 0 and (now - self._last_video_pkt_at) < 2.0))
            and (not self._last_audio_pkt_at or (now - self._last_audio_pkt_at) < 2.0)
        )
        if recently_healthy and len(chunk) >= 32 * 1024 and (now - self._last_scan_at) < self.sample_interval:
            return ""
        self._last_scan_at = now

        aligned = _ts_align(chunk)
        if not aligned and len(chunk) >= 188 and chunk[0] == 0x47:
            aligned = chunk
        if not aligned:
            return ""

        limit = (
            min(len(aligned) - 187, self.MAX_SCAN_PACKETS * 188)
            if recently_healthy else (len(aligned) - 187)
        )
        scanned = 0
        null_or_psi = 0
        video_pkts = 0
        audio_pkts = 0
        for off in range(0, limit, 188):
            if aligned[off] != 0x47:
                break
            scanned += 1
            pid = ((aligned[off + 1] & 0x1F) << 8) | aligned[off + 2]
            if pid == 0x1FFF or pid < 0x0020:
                null_or_psi += 1
                if pid == 0 and self.pmt_pid < 0:
                    _, _, cand_pmt = _extract_pat_pmt(aligned[off:off + 188])
                    if cand_pmt > 0:
                        self.pmt_pid = cand_pmt
                continue
            if pid == self.pmt_pid:
                null_or_psi += 1
                if not self._pmt_parsed:
                    self._parse_pmt_pids(aligned, off)
                continue
            pusi = bool(aligned[off + 1] & 0x40)
            afc = (aligned[off + 3] >> 4) & 0x03
            if pusi and afc in (1, 3):
                pos = off + 4
                if afc == 3 and pos < off + 188:
                    pos += 1 + aligned[pos]
                if (pos + 14 <= off + 188 and aligned[pos] == 0x00
                        and aligned[pos + 1] == 0x00 and aligned[pos + 2] == 0x01):
                    stream_id = aligned[pos + 3]
                    if 0xE0 <= stream_id <= 0xEF:
                        self.video_pids.add(pid)
                        pts = _pes_pts(aligned, pos)
                        # Ignorer PTS == 0 (remuxeurs IPTV sans horodatage réel sur flux pourtant lisible)
                        if pts > 0:
                            self._video_pts = pts
                            bucket = pts // 900  # résolution 10 ms
                            self.has_seen_pts = True
                            if bucket not in self._seen_pts_set:
                                self._seen_pts_set.add(bucket)
                                self._seen_pts_fifo.append(bucket)
                                if len(self._seen_pts_fifo) > self.MAX_SEEN_PTS:
                                    self._seen_pts_set.discard(self._seen_pts_fifo.popleft())
                                self._last_fresh_pts_at = now
                                self._active_at_video = self._active
                            elif self._last_fresh_pts_at == 0.0:
                                self._last_fresh_pts_at = now
                    elif 0xC0 <= stream_id <= 0xDF or pid in self.audio_pids:
                        self.audio_pids.add(pid)
                        self._audio_pts = _pes_pts(aligned, pos) or self._audio_pts
            if pid in self.video_pids:
                video_pkts += 1
            elif pid in self.audio_pids:
                audio_pkts += 1

        self.ts_packets += scanned
        if self.ts_packets < self.MIN_TS_PACKETS:
            return ""

        # 1) Flux rempli de paquets nuls (0x1FFF) ou PSI seuls
        if scanned > 0 and (null_or_psi / scanned) >= 0.95:
            if self._null_only_since == 0.0:
                self._null_only_since = now
            elif self.ts_packets >= 50 and (now - self._null_only_since) >= self.freeze_seconds:
                self.reason = "null"
                return self.reason
        else:
            self._null_only_since = 0.0

        # 2) PID vidéo annoncé/vu mais plus aucun paquet vidéo
        if self.video_pids:
            if video_pkts > 0:
                self._last_video_pkt_at = now
            elif self._last_video_pkt_at == 0.0:
                self._last_video_pkt_at = now
            elif (now - self._last_video_pkt_at) >= self.freeze_seconds:
                self.reason = "no-video"
                return self.reason

        # 3) PTS vidéo figé ou tampon qui tourne en boucle
        if self.has_seen_pts:
            if self._last_fresh_pts_at == 0.0:
                self._last_fresh_pts_at = now
            elif (now - self._last_fresh_pts_at) >= self.freeze_seconds:
                self.reason = "pts"
                return self.reason

        # 4) L'image continue mais le son a disparu, ou son horloge s'est écartée de celle de l'image
        if audio_pkts:
            self._last_audio_pkt_at = now
            self._active_at_audio = self._active
        elif (self._last_audio_pkt_at and self.video_pids and now - self._last_audio_pkt_at >= self.audio_seconds
              and self._active - self._active_at_audio >= min(4.0, self.audio_seconds / 2)):
            self.reason = "no-audio"
            return self.reason
        if self._video_pts and self._audio_pts:
            gap = abs(self._video_pts - self._audio_pts)
            if min(gap, _PTS_WRAP - gap) < self.MAX_AUDIO_SHIFT * 90000:
                self._shifted_since = 0.0
            elif self._shifted_since == 0.0:
                self._shifted_since = now
            elif now - self._shifted_since >= self.audio_seconds:
                self.reason = "audio-shift"
                return self.reason

        # 5) Débit vidéo effondré (< 16 Ko/s) dès le début ou en cours de lecture (radios exclues)
        if self.video_pids and (now - self._started_at) >= min(4.0, self.low_bitrate_seconds * 0.5):
            if rate < self.min_bitrate_bps:
                if self._low_rate_since == 0.0:
                    self._low_rate_since = now
                elif (now - self._low_rate_since) >= self.low_bitrate_seconds:
                    self.reason = "low-bitrate"
                    return self.reason
            else:
                self._low_rate_since = 0.0

        return ""


class ViewerQueue(queue.Queue):
    """File d'attente d'un écran, limitée en octets et non en nombre de blocs (un bloc réseau fait 1 à 64 Kio).

    Aucun bloc n'est jamais jeté : un trou dans le flux décale le son ou le fait disparaître sur la TV.
    """

    def _init(self, maxsize: int) -> None:
        super()._init(maxsize)
        self._bytes = 0

    def _qsize(self) -> int:
        return self._bytes

    def _put(self, item: bytes | None) -> None:
        super()._put(item)
        self._bytes += len(item) if item else 1

    def _get(self) -> bytes | None:
        item = super()._get()
        self._bytes -= len(item) if item else 1
        return item

    def end(self) -> None:
        """Marque la fin du flux, même si la file est pleine."""
        with self.mutex:
            self._put(None)
            self.not_empty.notify()


class LiveChannelPump:
    """Pompe partagée pour un flux direct MPEG-TS : une seule connexion fournisseur sert plusieurs écrans.

    Maintient un tampon circulaire aligné sur 0x47 + les derniers paquets PAT/PMT pour un démarrage
    rapide et net sur un 2e écran ou lors d'une reconnexion brève (délai de grâce).
    """

    JOIN_BURST_BYTES = 256 * 1024  # pré-remplissage envoyé à un nouvel écran (démarrage rapide)
    VIEWER_BUFFER_BYTES = 4 * 1024 * 1024         # écran seul : au-delà, on lit le fournisseur au rythme de la TV
    SHARED_BUFFER_BYTES = 16 * 1024 * 1024        # chaîne partagée : au-delà, l'écran en retard est déconnecté

    def __init__(self, sid: str, upstream, session: StreamSession, streams: StreamManager, hub: "LiveHub", *,
                 stall_timeout: float | None = None, slow_ratio: float = 0.0,
                 warmup: float = 25, slow_windows_limit: int = 3,
                 buffer_bytes: int = 2 * 1024 * 1024, grace_seconds: float = 0.0,
                 freeze_seconds: float = 0.0,
                 recover: Callable[[str, int], tuple[str, object, Callable] | None] | None = None):
        self.sid = sid
        self.upstream = upstream
        self.session = session
        self.streams = streams
        self.hub = hub
        self._stall = stall_timeout
        self._slow_ratio = slow_ratio
        self._warmup = warmup
        self._slow_windows_limit = slow_windows_limit
        self._buffer_bytes = max(0, int(buffer_bytes))
        self._grace = max(0.0, float(grace_seconds))
        self._freeze_seconds = max(0.0, float(freeze_seconds))
        self.status = getattr(upstream, "status", 200)
        up_headers = getattr(upstream, "headers", None)
        self.headers = {
            k: up_headers.get(k)
            for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")
            if up_headers and up_headers.get(k)
        }
        self._lock = threading.Lock()
        self._viewers: dict[int, dict] = {}
        self._accepting = True
        self._owns_session = False
        self._released = False
        self._started = False
        self._idle_since = 0.0
        self._grace_timer: threading.Timer | None = None
        self.outcome = ""
        self._last_sync_chunk = b""
        self._pat_pkt = b""
        self._pmt_pkt = b""
        self._pmt_pid = -1
        self._ts_synced = False
        self._ts_tail = b""
        self._ring: deque[bytes] = deque()
        self._ring_bytes = 0
        self._recover = recover           # rouvre le flux : (cause, essai) -> (version, connexion, à appeler si réussi)
        if recover is not None:
            # La reprise continue au-delà de la taille de la première réponse du fournisseur.
            self.headers.pop("Content-Length", None)
            self.headers.pop("Content-Range", None)
        self._recovering = False
        self._raccord: Raccord | None = None
        self._tables: Tables | None = None
        self._formats: dict[int, bytes | None] = {}
        self._formats_at, self._formats_tries = 0.0, 0
        self._tables_at = 0.0
        self._clock = LiveClock()
        self._short_resumes = 0
        self.next_sid = ""                # version qui marche mais que la TV ne peut pas enchaîner sans se reconnecter
        session.attach(self.force_close)

    def _consume_ts(self, chunk: bytes) -> tuple[bytes, bytes]:
        """Réassemble les paquets MPEG-TS sur des multiples exacts de 188 octets sans jamais couper un paquet.

        Retourne ``(bloc_a_diffuser, bloc_ts_aligne_complet)``. Les flux non-MPEG-TS passent tels quels.
        """
        if self._ts_synced:
            buf = self._ts_tail + chunk
            if buf and buf[0] == 0x47:
                if len(buf) < 188:
                    self._ts_tail = buf
                    return b"", b""
                usable = (len(buf) // 188) * 188
                self._ts_tail = buf[usable:]
                complete = buf[:usable]
                return complete, complete
            aligned = _ts_align(buf)
            if aligned:
                usable = (len(aligned) // 188) * 188
                self._ts_tail = aligned[usable:]
                complete = aligned[:usable]
                return complete, complete
            if len(buf) < 376:
                self._ts_tail = buf
                return b"", b""
            self._ts_synced = False
            self._ts_tail = b""
            return buf, b""
        # Le premier read1 peut ne contenir qu'une partie du premier paquet.
        # Ne pas l'envoyer isolément avant de retrouver la synchro au paquet suivant.
        chunk = self._ts_tail + chunk
        self._ts_tail = b""
        if len(chunk) < 376 and chunk.startswith(b"\x47"):
            self._ts_tail = chunk
            return b"", b""
        aligned = _ts_align(chunk)
        if aligned:
            self._ts_synced = True
            usable = (len(aligned) // 188) * 188
            self._ts_tail = aligned[usable:]
            complete = aligned[:usable]
            return complete, complete
        return chunk, b""

    @property
    def accepting(self) -> bool:
        return self._accepting and not self.session.cancelled.is_set()

    def is_idle(self) -> bool:
        with self._lock:
            return self._idle_since > 0 and not self._viewers

    def _cancel_grace_timer_locked(self) -> None:
        timer = self._grace_timer
        self._grace_timer = None
        if timer is not None:
            timer.cancel()

    def _expire_idle(self) -> None:
        with self._lock:
            still_idle = self._idle_since > 0 and not self._viewers
            self._grace_timer = None
        if still_idle:
            self.force_close()

    def _push_ring_locked(self, aligned: bytes) -> None:
        if not aligned:
            return
        self._last_sync_chunk = aligned
        self._ring.append(aligned)
        self._ring_bytes += len(aligned)
        while self._ring_bytes > self._buffer_bytes and len(self._ring) > 1:
            dropped = self._ring.popleft()
            self._ring_bytes -= len(dropped)
        now = time.monotonic()
        if self._pat_pkt and self._pmt_pkt and now - self._tables_at < 1:
            return                        # tables déjà connues : inutile de relire chaque bloc
        self._tables_at = now
        pat, pmt, pmt_pid = _extract_pat_pmt(aligned)
        if pat:
            self._pat_pkt = pat
            if pmt_pid > 0:
                self._pmt_pid = pmt_pid
        if pmt:
            self._pmt_pkt = pmt
        elif self._pmt_pid > 0 and not self._pmt_pkt:
            for off in range(0, len(aligned) - 187, 188):
                if aligned[off] != 0x47:
                    break
                if (((aligned[off + 1] & 0x1F) << 8) | aligned[off + 2]) == self._pmt_pid:
                    self._pmt_pkt = aligned[off:off + 188]
                    break
        if self._raccord is None and self._pat_pkt and self._pmt_pkt and (
                self._tables is None or self._tables.pmt[4:] != self._pmt_pkt[4:]):
            try:
                self._tables, self._formats = Tables(self._pat_pkt, self._pmt_pkt), {}
                self._formats_at, self._formats_tries = 0.0, 0
            except (ValueError, IndexError):
                self._tables = None
        if self._tables is not None and self._formats_tries < 12 and (not self._formats or None in self._formats.values()) \
                and (now := time.monotonic()) - self._formats_at >= 1:
            self._formats_at, self._formats_tries = now, self._formats_tries + 1    # codec inconnu : ne pas chercher sans fin
            known = {pid: value for pid, value in self._formats.items() if value is not None}
            self._formats = {**read_formats(self._tables, b"".join(self._ring)), **known}

    def _seed_chunks_locked(self) -> list[bytes]:
        """Prépare les premiers blocs propres (PAT/PMT + fin du tampon circulaire) pour un écran qui rejoint."""
        seed: list[bytes] = []
        header = self._pat_pkt + self._pmt_pkt
        if header:
            seed.append(header)
        video = self._tables.of("video") if self._tables is not None else []
        if video and self._ring:
            # Depuis la plus ancienne image complète : la TV démarre tout de suite, avec de l'avance.
            data, (pid, code) = b"".join(self._ring), video[0]
            for off in range(0, len(data) - 187, 188):
                if data[off + 1] & 0x40 and ((data[off + 1] & 0x1F) << 8) | data[off + 2] == pid and is_key(data, off, code):
                    return [*seed, data[off:]]
        if self._ring:
            tail: list[bytes] = []
            total = 0
            for chunk in reversed(self._ring):
                if tail and total + len(chunk) > self.JOIN_BURST_BYTES:
                    break
                tail.append(chunk)
                total += len(chunk)
            tail.reverse()
            seed.extend(tail)
        elif self._last_sync_chunk:
            seed.append(self._last_sync_chunk)
        return seed

    def subscribe(self, *, client: str, device: str = "", priority: str = "normal",
                  device_id: str = "", primary: bool = False, consumer_profile: str = "") -> dict | None:
        with self._lock:
            if not self._accepting or self.session.cancelled.is_set():
                return None
            self._idle_since = 0.0
            self._cancel_grace_timer_locked()
            vid = self.session.add_viewer(client=client, device=device, priority=priority,
                                          device_id=device_id, consumer_profile=consumer_profile)
            q = ViewerQueue(maxsize=self.SHARED_BUFFER_BYTES)
            if not primary:
                for chunk in self._seed_chunks_locked():
                    try:
                        q.put_nowait(chunk)
                    except queue.Full:
                        break
            entry = {"vid": vid, "q": q, "stop": threading.Event(), "done": threading.Event(),
                     "client": client, "device": device, "primary": primary}
            self._viewers[vid] = entry
            return entry

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._run, name=f"livehub-{self.sid}", daemon=True).start()

    def force_close(self) -> None:
        with self._lock:
            self._accepting = False
            self._idle_since = 0.0
            self._cancel_grace_timer_locked()
            viewers = list(self._viewers.values())
            release_now = (not self._started) and self._owns_session and not self._released
            if release_now:
                self._released = True
        self.hub._remove(self)
        if self._recovering:
            self.session._close_upstream()    # réouverture en cours : l'abandonner aussitôt
        _shutdown_upstream(self.upstream)
        for viewer in viewers:
            viewer["q"].end()
            # La fin de file ne débloque pas un sendall déjà en cours. Quand
            # l'utilisateur réclame une autre source, libérer aussi cette écriture.
            if len(viewers) == 1 and self.session.cancelled.is_set() and self.session.reason == "manual":
                _abort_viewer(viewer)
        if release_now:
            self.streams.release(self.session)

    def _finish(self, outcome: str) -> None:
        with self._lock:
            self._accepting = False
            self._idle_since = 0.0
            self._cancel_grace_timer_locked()
            if not self.outcome:
                self.outcome = outcome
            queues = [v["q"] for v in self._viewers.values()]
            release_now = not self._viewers and self._owns_session and not self._released
            if release_now:
                self._released = True
        self.hub._remove(self)
        _shutdown_upstream(self.upstream)
        for q in queues:
            q.end()
        if release_now:
            self.streams.release(self.session)

    def unsubscribe(self, entry: dict) -> bool:
        with self._lock:
            vid = entry["vid"]
            self._viewers.pop(vid, None)
            self.session.remove_viewer(vid)
            entry["done"].set()
            remaining = len(self._viewers)
            transferred = False
            if entry["primary"] and remaining > 0 and self._accepting and not self.session.cancelled.is_set():
                self._owns_session = True
                transferred = True
            # Délai de grâce : si le dernier écran coupe brièvement (ex. sonde VLC/Apple TV) sans zapping,
            # garder la pompe chaude quelques secondes pour réutiliser la même connexion fournisseur.
            enter_grace = (
                remaining == 0 and self._grace > 0 and self._accepting
                and not self.session.cancelled.is_set() and not entry["stop"].is_set()
                and not self.outcome
            )
            if enter_grace:
                self._owns_session = True
                transferred = True
                self._idle_since = time.monotonic()
                self._cancel_grace_timer_locked()
                timer = threading.Timer(self._grace, self._expire_idle)
                timer.daemon = True
                self._grace_timer = timer
                timer.start()
                return transferred
            close_now = remaining == 0
            release_now = remaining == 0 and self._owns_session and not self._released
            if release_now:
                self._released = True
            if close_now:
                self._accepting = False
                self._idle_since = 0.0
                self._cancel_grace_timer_locked()
        if close_now:
            self.hub._remove(self)
            if self._recovering:
                self.session._close_upstream()
            _shutdown_upstream(self.upstream)
        if release_now:
            self.streams.release(self.session)
        return transferred

    def _deliver(self, chunk: bytes, aligned: bytes) -> tuple[bool, bool]:
        """Donne un bloc à chaque écran, sans en perdre un seul. Retourne ``(encore_un_écran, on_a_attendu)``.

        Un écran seul qui lit lentement ralentit la lecture chez le fournisseur, comme une connexion directe.
        À plusieurs, il ne doit pas gêner les autres : trop en retard, il est déconnecté et le lecteur se reconnecte.
        """
        waited = False
        with self._lock:
            viewers = list(self._viewers.values())
        try:
            while len(viewers) == 1 and viewers[0]["q"].qsize() >= self.VIEWER_BUFFER_BYTES:
                if self.session.cancelled.is_set() or not self._accepting or viewers[0]["stop"].is_set():
                    return False, True
                if not waited:
                    self.session.delivery_since = time.monotonic()
                    waited = True
                time.sleep(0.02)
                with self._lock:
                    viewers = list(self._viewers.values())
        finally:
            if waited:
                self.session.delivery_since = 0.0
        with self._lock:
            if aligned:
                self._push_ring_locked(aligned)   # avec l'envoi : un écran qui rejoint ne reçoit pas le bloc deux fois
            viewers = list(self._viewers.values())
            for viewer in viewers:
                try:
                    viewer["q"].put_nowait(chunk)
                except queue.Full:
                    self.session.trace("downstream", "lag", source=self.sid)
                    LOG.info("Écran trop en retard sur le flux partagé %s : déconnecté", self.sid)
                    viewer["stop"].set()
                    threading.Thread(target=_abort_viewer, args=(viewer,), daemon=True).start()
        return bool(viewers), waited

    def _run(self) -> None:
        outcome = "ended"
        try:
            while True:
                outcome = self._read_upstream()
                if outcome in ("stalled", "ended", "failed", "slow") and self.accepting:
                    self.session.reason = outcome
                    self.session.trace("upstream", outcome, source=self.sid, bytes=self.session.bytes)
                if not self._resume(outcome):
                    break
        except Exception:
            self.session.trace("server", "internal", source=self.sid)
            LOG.exception("Flux %s interrompu", self.sid)
            outcome = "failed"
        finally:
            self._finish(outcome)

    # ---------------------------------------------------------- reprise après une coupure
    def _resume(self, outcome: str) -> bool:
        """Rouvre le flux et le raccorde à ce que la TV a déjà reçu. ``False`` : la TV devra se reconnecter."""
        if self._recover is None or self.next_sid or outcome not in ("ended", "failed", "stalled", "frozen", "slow"):
            return False
        with self._lock:
            sent = b"".join(self._ring)
            if not self._viewers or not self._accepting or self._tables is None or not sent:
                return False
        now = time.monotonic()
        self._short_resumes = self._short_resumes + 1 if now - self._resumed_at < 5 else 0
        if self._short_resumes >= 3:
            LOG.warning("Flux %s coupé sans cesse par le fournisseur", self.sid)
            return False
        self._recovering = True
        _shutdown_upstream(self.upstream)
        try:
            for attempt in range(self.MAX_RESUME_ATTEMPTS):
                if not self._accepting or self.session.cancelled.is_set() or time.monotonic() - now > self.RESUME_SECONDS:
                    return False
                found = self._recover(outcome, attempt)
                if found is None:
                    return False
                sid, upstream, joined_on = found
                try:
                    joined = self._splice(sid, upstream, sent)
                except Incompatible as exc:
                    LOG.info("Version %s impossible à enchaîner (%s) : la TV se reconnecte", sid, exc)
                    _shutdown_upstream(upstream)
                    self.next_sid = sid
                    return False
                if joined:
                    self.session.resumes += 1
                    self._resumed_at = time.monotonic()
                    joined_on(outcome)
                    LOG.info("Coupure du fournisseur rattrapée en %.1f s sur %s (%s), réserve de la TV %.1f s",
                             self._resumed_at - now, sid, outcome, self._clock.lead(self._resumed_at))
                    return True
                _shutdown_upstream(upstream)
            return False
        finally:
            self._recovering = False

    MAX_RESUME_ATTEMPTS = 8
    RESUME_SECONDS = 25.0
    _resumed_at = 0.0

    def _splice(self, sid: str, upstream, sent: bytes) -> bool:
        """Lit la nouvelle connexion jusqu'au point de reprise. ``False`` si elle ne donne rien."""
        same = sid == self.sid
        raccord = Raccord(Tail(self._tables, sent[-(len(sent) // 188 * 188):], dict(self._formats)), same_source=same,
                          offset=self._raccord.offset if same and self._raccord is not None else 0)
        reader = getattr(upstream, "read1", upstream.read)
        self._ts_synced, self._ts_tail = False, b""
        limit, raw_bytes = time.monotonic() + 12, 0
        self._set_timeout(upstream, max(6.0, self._stall or 0))
        while not raccord.joined:
            try:
                raw = reader(64 * 1024)
            except (OSError, ValueError, AttributeError, HTTPException):
                return False
            raw_bytes += len(raw)
            if not raw or time.monotonic() > limit or not self._accepting:
                if self._ts_synced and not same and self._accepting:
                    raise Incompatible("aucun point de reprise")    # elle marche : la TV s'y reconnectera
                return False
            _, aligned = self._consume_ts(raw)
            if aligned:
                chunk = raccord.feed(aligned)
            elif not self._ts_synced and raw_bytes > 256 * 1024:
                return False
        with self._lock:
            if not self._accepting or self.session.cancelled.is_set():
                return False
            self.upstream, self._raccord = upstream, raccord
        self.session.attach(self.force_close)
        if not same:
            self.sid = sid
        if chunk:
            self.session.touch(len(chunk))
            self._clock.feed(chunk, time.monotonic(), 0.0)
            served, _ = self._deliver(chunk, chunk)
            if served:
                self.session.confirm_source(sid)
        return True

    @staticmethod
    def _set_timeout(upstream, seconds: float) -> None:
        try:
            upstream.fp.raw._sock.settimeout(seconds)
        except (AttributeError, OSError):      # déjà fermée par le départ de la TV : la lecture suivante le dira
            pass

    def _read_upstream(self) -> str:
        """Relaie la connexion en cours jusqu'à sa fin et en retourne la cause."""
        reader = getattr(self.upstream, "read1", self.upstream.read)
        def new_freeze_detector() -> TsFreezeDetector | None:
            return (TsFreezeDetector(freeze_seconds=self._freeze_seconds, low_bitrate_seconds=self._freeze_seconds + 2.0)
                    if self._freeze_seconds > 0 else None)

        freeze_det = new_freeze_detector()
        window, window_start, slow_windows = 0, time.monotonic(), 0
        rates: list[float] = []
        started = window_start
        starved = self._clock.starved
        while not self.session.cancelled.is_set():
            with self._lock:
                if not self._viewers and self._started:
                    if self._idle_since > 0 and self._grace > 0 and time.monotonic() - self._idle_since < self._grace:
                        pass  # période de grâce : on garde le tampon chaud quelques secondes
                    else:
                        return "client"
            asked = time.monotonic()
            if self._stall is not None:
                stall = min(self._stall, 4.0) if self._stall <= 6 and self._clock.known and self._recover is not None else self._stall
                self._set_timeout(self.upstream, self._clock.patience(stall, asked))
            try:
                raw_chunk = reader(64 * 1024)
            except (socket.timeout, TimeoutError):
                return "cancelled" if self.session.cancelled.is_set() else "stalled"
            except Exception:
                return "cancelled" if self.session.cancelled.is_set() else "failed"
            if not raw_chunk:
                if not self._ts_synced and self._ts_tail and self._raccord is None:
                    self._deliver(self._ts_tail, b"")
                    self.session.touch(len(self._ts_tail))
                    self.session.confirm_source(self.sid)
                    self._ts_tail = b""
                return "ended"
            chunk, aligned = self._consume_ts(raw_chunk)
            if self._raccord is not None:
                try:
                    chunk = aligned = self._raccord.feed(aligned)
                except Incompatible as exc:
                    LOG.info("Flux %s : %s", self.sid, exc)
                    self.next_sid = self.sid
                    return "ended"
            if not chunk:
                continue
            arrived = time.monotonic()
            self._clock.feed(aligned, arrived, arrived - asked)
            with self._lock:
                in_grace = (not self._viewers and self._idle_since > 0
                            and (time.monotonic() - self._idle_since) < self._grace)
            served, waited = self._deliver(chunk, aligned)
            if waited:
                self.session.trace("downstream", "lag", source=self.sid, send_ms=int((time.monotonic() - arrived) * 1000))
            if self.session.cancelled.is_set():
                return "cancelled"
            if not served and not in_grace:
                return "client"
            if served and (self.session.served_sid != self.sid or self.session.pending_sid):
                self.session.confirm_source(self.sid)
            if served and self.session.signal:
                self.session.signal.feed(chunk)
            if self.session.journal and arrived - self.session._progress_at >= 10:
                self.session._progress_at = arrived
                self.session.trace("upstream", "received", source=self.sid, bytes=self.session.bytes + len(chunk),
                                   ms=int((arrived - asked) * 1000), send_ms=int((time.monotonic() - arrived) * 1000))
            if waited:
                # C'est la TV qui a ralenti, pas le fournisseur : ces mesures ne valent plus rien.
                freeze_det = new_freeze_detector()
                window, window_start = 0, time.monotonic()
            self.session.touch(len(chunk))
            window += len(chunk)
            now = time.monotonic()
            if freeze_det is not None:
                if served and not waited and self.session.check_combined(self.sid):
                    return "frozen"
                freeze_reason = freeze_det.feed(chunk, now=now)
                if served:
                    self.session.observe_media(freeze_det)
                if freeze_reason:
                    self.session.reason = freeze_reason
                    self.session.trace("upstream", freeze_reason, source=self.sid,
                                       gap_ms=freeze_det.gap_ms)
                    if self.session.no_usable_backup(self.sid, freeze_reason, self.streams.health):
                        freeze_det = new_freeze_detector()
                        continue
                    LOG.warning("Flux MPEG-TS figé détecté sur %s (%s) : bascule automatique",
                                self.sid, freeze_reason)
                    return "frozen"
            if self._slow_ratio and now - window_start >= 10:
                rate = window / (now - window_start)
                if now - started > self._warmup:
                    baseline = sorted(rates)[len(rates) // 2] if len(rates) >= 2 else 0.0
                    slow = bool(baseline and rate < baseline * self._slow_ratio)
                    if self._clock.known and self._clock.starved - starved < 1:
                        slow = False      # débit variable, mais la TV n'a manqué de rien
                    slow_windows = slow_windows + 1 if slow else 0
                    if slow_windows >= self._slow_windows_limit:
                        return "slow"
                    if not slow:
                        rates = (rates + [rate])[-6:]
                window, window_start, starved = 0, now, self._clock.starved
        return "cancelled"

    def stream_to(self, wfile, entry: dict, *, on_start: Callable[["LiveChannelPump"], None] | None = None,
                  return_after: float = 0.0) -> tuple[str, bool]:
        if entry is None:
            # Lecture remplacée (zapping) entre la réponse du fournisseur et l'inscription de l'écran.
            self.force_close()
            return "cancelled", False
        entry["wfile"] = wfile
        if on_start is not None:
            on_start(self)
        self.start()
        viewer_started = time.monotonic()
        outcome = ""
        try:
            while not entry["stop"].is_set() and not self.session.cancelled.is_set():
                if return_after and time.monotonic() - viewer_started >= return_after:
                    outcome = "best"
                    break
                try:
                    chunk = entry["q"].get(timeout=0.25)
                except queue.Empty:
                    continue
                if chunk is None:
                    break
                try:
                    write_live(wfile, chunk, self.session, entry)
                    if not self.session.open_ms and self.session.asked_at:
                        self.session.open_ms = max(1, int((time.monotonic() - self.session.asked_at) * 1000))
                except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
                    if self.session.cancelled.is_set():
                        outcome = "cancelled"
                    else:
                        self.session.trace("downstream", "client-closed", source=self.sid)
                        outcome = "client"
                    break
            if not outcome:
                if self.session.cancelled.is_set():
                    outcome = "cancelled"
                elif entry["stop"].is_set():
                    outcome = "client"
                else:
                    outcome = self.outcome or "ended"
        finally:
            transferred = self.unsubscribe(entry)
        return outcome, transferred


def write_live(wfile, chunk, session, entry=None):
    """Un lecteur qui ne vide plus sa socket ne doit pas bloquer un changement manuel.

    sendall ne permet pas de reprendre au bon octet après un timeout. Utiliser send
    sur la socket HTTP non tamponnée et conserver le délai total du serveur.
    """
    sock = getattr(wfile, "_sock", None)
    if type(sock) is not socket.socket:
        return wfile.write(chunk)
    timeout = sock.gettimeout()
    if not timeout or timeout <= 1:
        return wfile.write(chunk)
    deadline = time.monotonic() + timeout
    remaining = memoryview(chunk)
    sock.settimeout(1)
    try:
        while remaining:
            if session.cancelled.is_set() or (entry and entry["stop"].is_set()):
                raise ConnectionAbortedError()
            try:
                n = sock.send(remaining)
            except socket.timeout:
                if time.monotonic() >= deadline:
                    raise
                continue
            if not n:
                raise ConnectionAbortedError()
            remaining = remaining[n:]
            if remaining and time.monotonic() >= deadline:
                raise socket.timeout()
    finally:
        sock.settimeout(timeout)


def _abort_viewer(entry: dict) -> None:
    """Débloque un écran dont le lecteur garde sa connexion ouverte sans plus la lire (écriture bloquée)."""
    sock = getattr(entry.get("wfile"), "_sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class LiveHub:
    """Registre des flux directs MPEG-TS actifs : partage automatique entre écrans locaux."""

    def __init__(self, streams: StreamManager, *, buffer_bytes: int = 2 * 1024 * 1024,
                 grace_seconds: float = 0.0):
        self.streams = streams
        self.buffer_bytes = max(0, int(buffer_bytes))
        self.grace_seconds = max(0.0, float(grace_seconds))
        self._lock = threading.Lock()
        # Plusieurs lectures du même flux peuvent avoir des droits de secours différents.
        self._pumps: dict[int, LiveChannelPump] = {}

    def _remove(self, pump: LiveChannelPump) -> None:
        with self._lock:
            self._pumps.pop(id(pump), None)

    def evict_idle(self, provider: str | None = None, *, except_sid: str = "") -> int:
        """Ferme immédiatement les pompes en période de grâce (0 écran) avant d'ouvrir une nouvelle lecture."""
        with self._lock:
            candidates = [
                p for p in self._pumps.values()
                if p.sid != except_sid and (provider is None or p.session.provider == str(provider))
            ]
        closed = []
        for pump in candidates:
            if pump.is_idle():
                pump.force_close()
                closed.append(pump)
        for pump in closed:
            pump.session.closed.wait(1.5)
        return len(closed)

    def detach_viewer(self, client: str, device: str, *, except_sid: str = "") -> None:
        """Quand un appareil zappe, le retire proprement d'un éventuel flux partagé précédent."""
        targets: list[tuple[LiveChannelPump, dict, bool]] = []
        idle_pumps: list[LiveChannelPump] = []
        with self._lock:
            pumps = [p for p in self._pumps.values() if p.sid != except_sid]
        for pump in pumps:
            with pump._lock:
                matched = [v for v in pump._viewers.values() if v["client"] == client and v["device"] == device]
                others_left = len(pump._viewers) - len(matched)
                idle_same = (not pump._viewers and pump._idle_since > 0)
            if idle_same:
                pump.force_close()
                idle_pumps.append(pump)
                continue
            for entry in matched:
                entry["stop"].set()
                entry["q"].end()
                targets.append((pump, entry, others_left == 0))
        for pump in idle_pumps:
            pump.session.closed.wait(1.5)
        for pump, entry, sole_viewer in targets:
            if not entry["done"].wait(0.3):
                _abort_viewer(entry)
                entry["done"].wait(1.0)
            if sole_viewer:
                pump.session.closed.wait(1.5)

    def try_join(self, sid: str, *, client: str, device: str = "", priority: str = "normal",
                 device_id: str = "", consumer_profile: str = "",
                 playback_scope: tuple | None = None) -> tuple[LiveChannelPump, dict] | None:
        """Rejoint un flux direct déjà ouvert pour ``sid`` sans consommer de connexion supplémentaire."""
        if self.streams.in_cooldown(client, device, "live", sid):
            return None
        with self._lock:
            pump = next((p for p in self._pumps.values() if p.sid == sid
                         and p.session.playback_scope == playback_scope and p.accepting), None)
            if pump is None:
                return None
            was_idle = pump.is_idle()
            entry = pump.subscribe(client=client, device=device, priority=priority, device_id=device_id,
                                   primary=False, consumer_profile=consumer_profile)
            if entry is None:
                return None
        LOG.info("Flux direct %s sur %s : « %s » rejoint la connexion en cours (0 connexion supplémentaire)",
                 "réutilisé (grâce)" if was_idle else "partagé", sid, device or client)
        return pump, entry

    def register(self, sid: str, upstream, session: StreamSession, *,
                 client: str, device: str = "", priority: str = "normal", device_id: str = "",
                 consumer_profile: str = "",
                 stall_timeout: float | None = None, slow_ratio: float = 0.0,
                 warmup: float = 25, slow_windows_limit: int = 3,
                 freeze_seconds: float = 0.0,
                 recover: Callable[[str, int], tuple[str, object, Callable] | None] | None = None,
                 ) -> tuple[LiveChannelPump, dict | None]:
        pump = LiveChannelPump(
            sid, upstream, session, self.streams, self,
            stall_timeout=stall_timeout, slow_ratio=slow_ratio,
            warmup=warmup, slow_windows_limit=slow_windows_limit,
            buffer_bytes=self.buffer_bytes, grace_seconds=self.grace_seconds,
            freeze_seconds=freeze_seconds, recover=recover,
        )
        entry = pump.subscribe(client=client, device=device, priority=priority, device_id=device_id,
                               primary=True, consumer_profile=consumer_profile or session.consumer_profile)
        if entry is not None:
            with self._lock:
                self._pumps[id(pump)] = pump
        return pump, entry

    def close_all(self) -> int:
        """Ferme immédiatement toutes les pompes actives ou en grâce (arrêt propre du conteneur)."""
        with self._lock:
            pumps = list(self._pumps.values())
            self._pumps.clear()
        for pump in pumps:
            pump.force_close()
        for pump in pumps:
            pump.session.closed.wait(1.0)
        return len(pumps)


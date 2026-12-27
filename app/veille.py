"""Lecteur HLS silencieux, limité à une chaîne de la playlist d'un appareil."""
from __future__ import annotations

import hmac
from http.client import HTTPConnection, HTTPException
import re
import secrets
import threading
import time
from urllib.parse import urlencode, urlsplit

from .devices import is_blocked
from .signalwatch import FFMPEG


class Halt(Exception):
    """Message local sans adresse, URL fournisseur ni code de lecture."""


def parse_list(text):
    """Le relais réécrit tous les liens. Seules ses routes opaques sont acceptées."""
    if not text.lstrip("\ufeff \r\n").startswith("#EXTM3U"):
        raise Halt("Liste HLS illisible.")
    if re.search(r"#EXT-X-(?:KEY:METHOD=(?!NONE)|BYTERANGE|MAP:|ENDLIST)", text):
        raise Halt("La veille attend un direct HLS MPEG-TS en clair.")
    target, number, master = 10., None, False
    parts = []
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#EXT-X-TARGETDURATION:"):
            target = min(25., max(1., float(line.partition(":")[2])))
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            number = int(line.partition(":")[2])
        elif line.startswith("#EXT-X-STREAM-INF:"):
            master = True
        elif line and not line.startswith("#"):
            url = urlsplit(line)
            if url.scheme or url.netloc or url.fragment or not line.startswith("/hls/"):
                raise Halt("Lien extérieur refusé.")
            if master and re.fullmatch(r"/hls/v/[a-zA-Z0-9_-]{16,32}\.m3u8", url.path):
                return url.path, [], target
            if number is None or not re.fullmatch(r"/hls/s/[a-zA-Z0-9_-]{16,32}\.[a-zA-Z0-9]{1,5}", url.path):
                raise Halt("Format de fragment non pris en charge.")
            parts.append((number, url.path))
            number += 1
    if not parts:
        raise Halt("Liste HLS vide.")
    return None, parts, target


def label(value):
    text = str(value or "")
    return "" if "://" in text or "=" in text else text[:160]


class Watch:
    def __init__(self, streams, devices, emulator, port):
        self.streams, self.devices, self.emulator, self.port = streams, devices, emulator, port
        self.lock = threading.Lock()
        self.thread = None
        self.stop = threading.Event()
        self.key = ""
        self.data = {"running": False}
        self.events = []
        self.reason = ""
        self.session = None

    def device(self, key):
        d = next((d for d in self.devices.list() if d["id"] == key), None)
        if not d or not d.get("playlist") or not d.get("password") or is_blocked(d):
            raise Halt("Il faut un appareil autorisé avec une playlist.")
        return d

    def search(self, key, query):
        device = self.device(key)
        index, _ = self.emulator.playable(device, "live")
        names = []
        for sid, item in index.items():
            name = label(item.get("name"))
            if not name or query.casefold() not in name.casefold():
                continue
            if not re.fullmatch(r"[0-9]{1,12}", str(sid)):
                continue
            names.append({"id": str(sid), "name": name, "provider": self.emulator.api.provider_of(sid)})
            if len(names) == 80:
                break
        return names

    def status(self, detail=False):
        with self.lock:
            result = dict(self.data, available=bool(FFMPEG))
            if detail:
                result["events"] = list(self.events)
            return result

    def note(self, message):
        with self.lock:
            self.events.append({"at": int(time.time()), "text": message})
            del self.events[:-300]

    def allowed(self, device_id, scope):
        # Appelé sous le verrou du relais. Ne pas y faire d'E/S.
        return bool(self.key and not self.stop.is_set() and scope and self.device_id == device_id
                    and scope[:3] == self.scope and scope[3])

    def matches(self, secret, device):
        return bool(self.key and not self.stop.is_set() and hmac.compare_digest(self.key.encode(), secret.encode())
                    and self.device_id == device.get("id")
                    and self.scope[:2] == (device.get("playlist"), device.get("profile")))

    def start(self, key, sid, minutes):
        if not FFMPEG:
            raise Halt("Décodeur FFmpeg indisponible sur ce serveur.")
        if type(minutes) is not int or minutes not in (5, 15, 30, 60):
            raise Halt("Durée non proposée.")
        if not isinstance(sid, str) or not re.fullmatch(r"[0-9]{1,12}", sid):
            raise Halt("Chaîne invalide.")
        d = self.device(key)
        index, _ = self.emulator.playable(d, "live")
        ids, _ = self.emulator.stream_plan(d, sid)
        if sid not in index or not ids:
            raise Halt("Chaîne absente de la playlist ou non autorisée.")
        if self.streams.list():
            raise Halt("Une lecture est en cours. Les TV sont prioritaires.")
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise Halt("Une surveillance est déjà lancée.")
            self.device_id = key
            self.scope = (d["playlist"], d.get("profile"), sid)
            self.key = secrets.token_hex(24)
            self.reason = ""
            self.stop.clear()
            self.session = self.last_signal = None
            self.total = dict(stills=0, silences=0, combined=0, errors=0, longest_ms=0, max_silence_ms=0)
            self.data = dict(running=True, device=label(d["name"]), channel=label(index[sid].get("name")),
                             minutes=minutes, started=0, status="Vérification des places", segments=0,
                             switches=0, **self.total)
            self.events = []
            self.thread = threading.Thread(target=self._run, args=(sid, minutes), daemon=True, name="veille-hls")
            self.thread.start()

    def interrupt(self, message="Une TV a pris la priorité."):
        self.reason = message
        self.stop.set()

    def close(self):
        self.interrupt("Veille arrêtée.")
        if self.thread:
            self.thread.join(2)

    def check(self):
        if self.stop.is_set():
            raise Halt(self.reason or "Arrêt demandé.")
        if self.end and time.monotonic() >= self.end:
            raise Halt("Durée prévue atteinte.")
        if self.session and (self.session.cancelled.is_set() or self.session.closed.is_set()):
            raise Halt("Session de surveillance terminée.")

    def _wait_place(self, sid):
        until = time.monotonic() + 300
        while True:
            self.check()
            d = self.device(self.device_id)
            plan, _ = self.emulator.stream_plan(d, sid)
            if not plan or self.streams.list() or not self.matches(self.key, d):
                raise Halt("Lecture en cours ou autorisations modifiées.")
            provider = self.emulator.api.provider_of(plan[0])
            sample = self.streams.monitor.snapshot().get(str(provider), {}) if self.streams.monitor else {}
            if (not sample.get("stale", True) and sample.get("used") is not None
                    and sample.get("capacity") and 0 <= time.time() - sample.get("checked_at", 0) <= 100):
                if sample["used"] >= sample["capacity"]:
                    raise Halt("Abonnement complet. Aucune lecture lancée.")
                return d
            if time.monotonic() >= until:
                raise Halt("Compteur toujours indisponible après cinq minutes.")
            with self.lock:
                self.data["status"] = "En attente d’un compteur fiable (5 min maximum)"
            self.stop.wait(4)

    def _read(self, path, token, *, media=False):
        self.check()
        conn = HTTPConnection("127.0.0.1", self.port, timeout=max(.25, min(12, self.end - time.monotonic())))
        try:
            # Aucun suivi de redirection, ni proxy, ni URL saisie dans l'interface.
            conn.request("GET", path + "?" + urlencode({"token": token}), headers={"X-Xtream-Watch": self.key})
            with conn.getresponse() as response:
                if response.status != 200:
                    if response.status in (403, 409, 410):
                        raise Halt("Veille interrompue par le relais.")
                    raise OSError()
                expected = response.length
                if not media:
                    return response.read(2 * 1024 * 1024).decode("utf-8-sig", "replace")
                size = 0
                while True:
                    self.check()
                    block = response.read1(65536)
                    if not block:
                        break
                    size += len(block)
                if size < 188 or (expected is not None and size != expected):
                    raise OSError()
        finally:
            conn.close()

    def _update(self):
        s = self.session
        if not s:
            return
        signal = s.signal
        if not signal:
            return
        if self.last_signal is not signal:
            if self.last_signal:
                # Inclure une alerte arrivée entre la dernière interrogation et la bascule.
                self.total = self._read_signal(self.last_signal)[1]
            self.last_signal = signal
            self.cursor = 0
            self.note(f"Abonnement {s.served_provider} · " + label(s.playback()["playback"]["source"]))
        current, totals = self._read_signal(signal)
        with self.lock:
            self.data.update(totals, switches=s.switches, provider=s.served_provider,
                             source=label(s.playback()["playback"]["source"]), analysis=current,
                             elapsed=max(0, int(time.time()) - self.data["started"]))

    def _read_signal(self, signal):
        names = {"decoded": "Image et son décodés", "still": "Image fixe possible",
                 "av-freeze": "Image fixe et silence simultanés",
                 "av-repeat": "Image fixe et silence répétés",
                 "silence": "Passage silencieux", "motion": "Retour du mouvement",
                 "sound": "Retour du son", "drift": "Dérive audio et vidéo", "drift-end": "Horloges stabilisées"}
        current = signal.snapshot()
        for seq, at, event, ms in signal.recent():
            if seq > self.cursor:
                self.cursor = seq
                with self.lock:
                    self.events.append({"at": at, "text": names.get(event, "Signal") +
                                        (f" · {ms} ms" if ms is not None else "")})
                    del self.events[:-300]
        totals = {k: max(current[k], n) if k.endswith("_ms") else current[k] + n for k, n in self.total.items()}
        return current, totals

    def _listen(self, sid, token):
        latest, number, errors = None, None, 0
        while True:
            self.check()
            try:
                path = "/hls/" + sid + ".m3u8"
                for _ in range(3):
                    path, parts, target = parse_list(self._read(path, token))
                    if not path:
                        break
                else:
                    raise Halt("Trop de variantes imbriquées.")
                self.check()
                session = self.streams.watching()
                if not session or (self.session and session is not self.session):
                    raise Halt("La session de veille a changé.")
                self.session = session
                if latest != session.served_sid:
                    latest = session.served_sid
                    number = None
                self._update()
                pending = parts[-1:] if number is None else [x for x in parts if x[0] > number]
                for n, link in pending:
                    self._read(link, token, media=True)
                    number = n
                    errors = 0
                    with self.lock:
                        self.data["segments"] += 1
                    self._update()
                delay = max(1, min(7, target * (.53 if pending else .33)))
            except (HTTPException, OSError):
                self.check()
                errors += 1
                self.note("Réponse de lecture absente ou incomplète.")
                if errors >= 3:
                    raise Halt("Trois essais de lecture en échec.")
                delay = 2
            until = min(self.end, time.monotonic() + delay)
            while time.monotonic() < until:
                self.check()
                self._update()
                self.stop.wait(max(0, min(1, until - time.monotonic())))

    def _run(self, sid, minutes):
        self.end = 0
        reason = "Impossible de poursuivre la surveillance."
        try:
            device = self._wait_place(sid)
            self.end = time.monotonic() + minutes * 60
            with self.lock:
                self.data.update(started=int(time.time()), status="Analyse silencieuse")
            self._listen(sid, device["password"])
        except Halt as exc:
            reason = str(exc)
        except Exception:
            pass  # ne jamais propager une exception HTTP contenant le code de l'appareil
        finally:
            self.key = ""
            probe = self.streams.watching()
            if probe:
                self.streams.stop(probe.id, cooldown=False)
            try:
                self._update()
            finally:
                self.note(reason)
                with self.lock:
                    self.data.update(running=False, status=reason, ended=int(time.time()))

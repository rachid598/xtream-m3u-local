"""Alertes automatiques Telegram avec couplage par QR code local (100 % bibliothèque standard).

Identifiants stockés dans ``DATA_DIR/alerts.json`` (droits 0600), jamais exposés en clair ni exportés
dans les sauvegardes. Le couplage utilise un lien officiel ``https://t.me/<bot>?start=<code>`` encodé
en QR code SVG local et récupère automatiquement le ``chat_id`` via ``getUpdates`` (aucun port à ouvrir).
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import __version__, access, backups, devices as devices_mod, qrcode_svg, settings

LOG = logging.getLogger("xtream-m3u-local.alerts")
DEFAULT_API_BASE = "https://api.telegram.org"
TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$")
CHAT_ID_RE = re.compile(r"^-?\d{4,20}$")
PAIRING_TTL = 300          # 5 min pour scanner le QR code et appuyer sur « Démarrer »
WATCHDOG_INTERVAL = 60     # vérifications horaires (1 min), tunnel (5 min), expiration (6 h)
TUNNEL_CHECK_EVERY = 300
EXPIRY_CHECK_EVERY = 6 * 3600
DEFAULT_EVENTS = {
    "expiry": True, "provider": True, "tunnel": True, "security": True,
    "unstable": True, "weekly": False,
}
BOT_COMMANDS = [
    {"command": "statut", "description": "Lectures en cours, débit, durée, bascules et actions rapides"},
    {"command": "abos", "description": "État, connexions et expiration des abonnements"},
    {"command": "historique", "description": "Activité et bascules des dernières 24 h"},
    {"command": "sante", "description": "Flux en quarantaine, fiabilité abonnements (/sante reset)"},
    {"command": "tunnel", "description": "Tunnel Cloudflare, domaines, IP bloquées et appareils"},
    {"command": "pause", "description": "Mettre un appareil en pause (/pause ou /pause <nom>)"},
    {"command": "reprendre", "description": "Réactiver un appareil en pause (/reprendre <nom>)"},
    {"command": "diag", "description": "Diagnostic rapide (abonnements, tunnel, EPG, sauvegardes)"},
    {"command": "backup", "description": "Recevoir la sauvegarde JSON (playlists + appareils)"},
    {"command": "recap", "description": "Récapitulatif des 7 derniers jours"},
    {"command": "bascule", "description": "Signaler une chaîne figée (quarantaine 2 h) et basculer sur le secours"},
    {"command": "stop", "description": "Couper une lecture en cours (/stop <id ou nom>)"},
    {"command": "aide", "description": "Afficher la liste des commandes"},
]
_KIND_LABELS = {"live": "Direct", "vod": "Film", "series": "Série", "timeshift": "Replay", "hls": "HLS"}


def _fmt_duration(seconds: int | float) -> str:
    sec = max(0, int(seconds or 0))
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min"
    if sec < 86400:
        h, rem = divmod(sec, 3600)
        return f"{h} h {rem // 60:02d}"
    d, rem = divmod(sec, 86400)
    return f"{d} j {rem // 3600} h"


def _fmt_bytes(nbytes: int | float) -> str:
    n = max(0, int(nbytes or 0))
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} Go".replace(".", ",")
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.0f} Mo"
    if n >= 1024:
        return f"{n / 1024:.0f} Ko"
    return ""


def _fmt_rate(bps: int | float) -> str:
    n = max(0, int(bps or 0))
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} Mo/s".replace(".", ",")
    if n >= 1024:
        return f"{n / 1024:.0f} Ko/s"
    return ""


def _provider_names(api) -> dict[str, str]:
    if api is None:
        return {}
    indices = getattr(api, "indices", None)
    names = getattr(api, "names", None)
    if indices and names:
        return {str(i): str(n) for i, n in zip(indices, names)}
    cfg = getattr(api, "config", None)
    return {"1": (getattr(cfg, "provider_name", "") or "Abonnement 1")}


class AlertError(Exception):
    """Erreur de configuration ou d'envoi Telegram (message lisible par l'utilisateur)."""


def mask_token(token: str) -> str:
    if not token:
        return ""
    if ":" in token:
        head, tail = token.split(":", 1)
        return f"{head}:•••{tail[-4:]}" if len(tail) > 4 else f"{head}:•••"
    return f"•••{token[-4:]}" if len(token) > 4 else "•••"


class AlertManager:
    def __init__(self, data_dir: str, *, api_base: str = DEFAULT_API_BASE,
                 poll_interval: float = 2.5, pairing_ttl: float = PAIRING_TTL,
                 command_poll_timeout: int = 25) -> None:
        self.path = Path(data_dir) / "alerts.json"
        self.api_base = api_base.rstrip("/")
        self._poll_interval = poll_interval
        self._pairing_ttl = pairing_ttl
        self._command_poll_timeout = max(0, int(command_poll_timeout))
        self._started_at = time.time()
        self._lock = threading.Lock()
        self._state = self._load()
        self._pairing: dict | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._commands_started = False
        self._cooldowns: dict[str, float] = {}
        self._last_expiry_check = 0.0
        self._last_tunnel_state = ""

    # ---------------------------------------------------------- persistance
    def _empty(self) -> dict:
        return {
            "enabled": False, "bot_token": "", "bot_username": "",
            "chat_id": "", "chat_label": "",
            "events": dict(DEFAULT_EVENTS), "sent": {},
            "last_sent_at": 0, "last_error": "",
        }

    def _load(self) -> dict:
        base = self._empty()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return base
        if not isinstance(raw, dict):
            return base
        base["enabled"] = bool(raw.get("enabled"))
        base["bot_token"] = str(raw.get("bot_token") or "").strip()
        base["bot_username"] = str(raw.get("bot_username") or "").strip()
        base["chat_id"] = str(raw.get("chat_id") or "").strip()
        base["chat_label"] = str(raw.get("chat_label") or "").strip()
        ev = raw.get("events") if isinstance(raw.get("events"), dict) else {}
        base["events"] = {k: bool(ev.get(k, default)) for k, default in DEFAULT_EVENTS.items()}
        sent = raw.get("sent") if isinstance(raw.get("sent"), dict) else {}
        base["sent"] = {str(k): float(v) for k, v in list(sent.items())[-200:] if isinstance(v, (int, float))}
        base["last_sent_at"] = int(raw.get("last_sent_at") or 0)
        base["last_error"] = str(raw.get("last_error") or "")
        return base

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".alerts-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._state, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def secrets(self) -> list[str]:
        """Jeton Telegram à masquer dans les journaux et exports."""
        with self._lock:
            tok = self._state.get("bot_token") or ""
            pair_tok = (self._pairing or {}).get("bot_token") or ""
        return [s for s in dict.fromkeys((tok, pair_tok)) if s]

    # ---------------------------------------------------------- API Telegram
    def _tg_call(self, token: str, method: str, payload: dict | None = None, *, timeout: float = 12) -> dict:
        url = f"{self.api_base}/bot{token}/{method}"
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
        try:
            with urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            detail = ""
            try:
                err_json = json.loads(exc.read().decode("utf-8"))
                detail = str(err_json.get("description") or "")
            except Exception:
                pass
            if exc.code in (401, 404):
                raise AlertError("Token Telegram refusé : vérifie le token copié depuis @BotFather") from exc
            raise AlertError(f"Telegram a répondu HTTP {exc.code}{f' ({detail})' if detail else ''}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise AlertError("Impossible de joindre api.telegram.org (accès Internet du conteneur ?)") from exc
        if not isinstance(body, dict) or not body.get("ok"):
            raise AlertError(str((body or {}).get("description") or "Réponse Telegram invalide"))
        return body

    def _validate_token(self, token: str) -> str:
        tok = str(token or "").strip()
        if not TOKEN_RE.fullmatch(tok):
            raise AlertError("Format de token Telegram invalide (exemple : 123456789:AAH…)")
        return tok

    # ------------------------------------------------- couplage par QR code
    def start_pairing(self, bot_token: str) -> dict:
        """Vérifie le bot Telegram, génère un QR code SVG local et attend le clic « Démarrer »."""
        tok = self._validate_token(bot_token)
        me = self._tg_call(tok, "getMe").get("result") or {}
        username = str(me.get("username") or "").strip()
        if not username:
            raise AlertError("Nom d'utilisateur du bot introuvable chez Telegram")
        # Sauter les anciens messages pour ne capter que le nouveau /start.
        offset = 0
        try:
            prev = self._tg_call(tok, "getUpdates?offset=-1&limit=1", timeout=8).get("result") or []
            if prev:
                offset = int(prev[-1]["update_id"]) + 1
        except (AlertError, KeyError, ValueError, TypeError):
            offset = 0
        code = "xtm_" + secrets.token_hex(6)
        deep_link = f"https://t.me/{username}?start={code}"
        qr = qrcode_svg.qr_svg(deep_link)
        expires_at = time.time() + self._pairing_ttl
        pair_id = secrets.token_hex(4)
        with self._lock:
            self._pairing = {
                "id": pair_id, "bot_token": tok, "bot_username": username,
                "code": code, "deep_link": deep_link, "qr_svg": qr,
                "offset": offset, "expires_at": expires_at, "status": "waiting", "error": "",
            }
        threading.Thread(target=self._poll_pairing, args=(pair_id,), name="telegram-pair", daemon=True).start()
        return self.status()

    def _poll_pairing(self, pair_id: str) -> None:
        while not self._stop.is_set():
            with self._lock:
                pair = self._pairing
                if pair is None or pair["id"] != pair_id or pair["status"] != "waiting":
                    return
                if time.time() >= pair["expires_at"]:
                    pair["status"] = "expired"
                    return
                tok, code, offset = pair["bot_token"], pair["code"], pair["offset"]
                username = pair["bot_username"]
            try:
                query = urlencode({"offset": offset, "limit": 20, "timeout": 0})
                updates = self._tg_call(tok, f"getUpdates?{query}", timeout=10).get("result") or []
            except AlertError as exc:
                with self._lock:
                    if self._pairing and self._pairing["id"] == pair_id:
                        self._pairing["error"] = str(exc)
                self._stop.wait(self._poll_interval)
                continue
            matched = None
            new_offset = offset
            for upd in updates:
                uid = int(upd.get("update_id") or 0)
                if uid >= new_offset:
                    new_offset = uid + 1
                msg = upd.get("message") or upd.get("edited_message") or {}
                text = str(msg.get("text") or "").strip()
                chat = msg.get("chat") or {}
                cid = str(chat.get("id") or "")
                if not cid:
                    continue
                if text == f"/start {code}" or text.startswith(f"/start {code} ") or text == "/start":
                    label = " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p).strip()
                    if not label:
                        label = f"@{chat['username']}" if chat.get("username") else f"Chat {cid}"
                    matched = (cid, label)
                    break
            with self._lock:
                pair = self._pairing
                if pair is None or pair["id"] != pair_id:
                    return
                pair["offset"] = new_offset
                if matched:
                    cid, label = matched
                    self._state.update({
                        "enabled": True, "bot_token": tok, "bot_username": username,
                        "chat_id": cid, "chat_label": label, "last_error": "",
                    })
                    self._save_locked()
                    self._pairing = None
            if matched:
                LOG.info("Alertes Telegram connectées (%s, @%s)", matched[1], username)
                self._wake.set()
                try:
                    self.send_message(
                        "✅ Xtream M3U Local connecté !\n"
                        "Tu recevras ici les alertes automatiques (expiration d'abonnement, blocage fournisseur, tunnel, sécurité).\n"
                        "💬 Envoie /statut pour voir qui regarde en ce moment, ou /aide pour toutes les commandes."
                    )
                except AlertError:
                    pass
                return
            self._stop.wait(self._poll_interval)

    def cancel_pairing(self) -> dict:
        with self._lock:
            self._pairing = None
        self._wake.set()
        return self.status()

    def connect_manual(self, bot_token: str, chat_id: str) -> dict:
        """Connexion directe (repli avancé sans QR code)."""
        tok = self._validate_token(bot_token)
        cid = str(chat_id or "").strip()
        if not CHAT_ID_RE.fullmatch(cid):
            raise AlertError("Identifiant de discussion (chat_id) invalide (nombre attendu)")
        me = self._tg_call(tok, "getMe").get("result") or {}
        username = str(me.get("username") or "").strip()
        with self._lock:
            self._pairing = None
            self._state.update({
                "enabled": True, "bot_token": tok, "bot_username": username,
                "chat_id": cid, "chat_label": f"Chat {cid}", "last_error": "",
            })
            self._save_locked()
        self._wake.set()
        self.send_message(
            "✅ Xtream M3U Local connecté manuellement !\n"
            "💬 Envoie /statut pour voir qui regarde en ce moment, ou /aide pour toutes les commandes."
        )
        return self.status()

    def update_options(self, *, enabled: bool | None = None, events: dict | None = None) -> dict:
        with self._lock:
            if enabled is not None:
                self._state["enabled"] = bool(enabled)
            if isinstance(events, dict):
                self._state["events"] = {
                    k: bool(events.get(k, self._state["events"].get(k, default)))
                    for k, default in DEFAULT_EVENTS.items()
                }
            self._save_locked()
        return self.status()

    def disconnect(self) -> dict:
        with self._lock:
            self._pairing = None
            self._state = self._empty()
            self._save_locked()
        return self.status()

    def status(self) -> dict:
        with self._lock:
            st = self._state
            connected = bool(st["bot_token"] and st["chat_id"])
            pair = None
            if self._pairing is not None:
                remaining = max(0, int(self._pairing["expires_at"] - time.time()))
                if remaining == 0 and self._pairing["status"] == "waiting":
                    self._pairing["status"] = "expired"
                pair = {
                    "status": self._pairing["status"],
                    "bot_username": self._pairing["bot_username"],
                    "deep_link": self._pairing["deep_link"],
                    "qr_svg": self._pairing["qr_svg"],
                    "expires_in": remaining,
                    "error": self._pairing.get("error", ""),
                }
            return {
                "connected": connected,
                "enabled": bool(st["enabled"]) and connected,
                "bot_username": st["bot_username"],
                "bot_token_masked": mask_token(st["bot_token"]),
                "chat_label": st["chat_label"],
                "events": dict(st["events"]),
                "last_sent_at": st["last_sent_at"],
                "last_error": st["last_error"],
                "pairing": pair,
            }

    # --------------------------------------------------------- envoi alertes
    def send_message(self, text: str, *, reply_markup: dict | None = None) -> None:
        with self._lock:
            tok, cid = self._state.get("bot_token") or "", self._state.get("chat_id") or ""
        if not tok or not cid:
            raise AlertError("Telegram n'est pas encore connecté")
        payload: dict = {"chat_id": cid, "text": text[:3800], "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            self._tg_call(tok, "sendMessage", payload)
        except AlertError as exc:
            with self._lock:
                self._state["last_error"] = str(exc)
                self._save_locked()
            raise
        with self._lock:
            self._state["last_sent_at"] = int(time.time())
            self._state["last_error"] = ""
            self._save_locked()

    def edit_message(self, message_id: int, text: str, *, reply_markup: dict | None = None) -> None:
        with self._lock:
            tok, cid = self._state.get("bot_token") or "", self._state.get("chat_id") or ""
        if not tok or not cid:
            return
        payload: dict = {
            "chat_id": cid, "message_id": int(message_id),
            "text": text[:3800], "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            self._tg_call(tok, "editMessageText", payload)
        except AlertError as exc:
            if "message is not modified" not in str(exc).lower():
                self.send_message(text, reply_markup=reply_markup)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        with self._lock:
            tok = self._state.get("bot_token") or ""
        if not tok or not callback_id:
            return
        payload: dict = {"callback_query_id": str(callback_id)}
        if text:
            payload["text"] = text[:180]
        try:
            self._tg_call(tok, "answerCallbackQuery", payload, timeout=6)
        except AlertError:
            pass

    def send_document(self, filename: str, content: bytes, *, caption: str = "",
                      content_type: str = "application/json") -> None:
        """Envoie un fichier dans la discussion couplée (``multipart/form-data`` en stdlib pure)."""
        with self._lock:
            tok, cid = self._state.get("bot_token") or "", self._state.get("chat_id") or ""
        if not tok or not cid:
            raise AlertError("Telegram n'est pas encore connecté")
        boundary = f"----XtreamM3U{secrets.token_hex(12)}"
        parts: list[bytes] = []
        for field, value in (("chat_id", cid), ("caption", caption[:900])):
            if not value:
                continue
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "backup.json")
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{safe_name}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
            + content + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        url = f"{self.api_base}/bot{tok}/sendDocument"
        req = Request(url, data=body, method="POST", headers={
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        })
        try:
            with urlopen(req, timeout=20) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise AlertError(f"Envoi du fichier Telegram impossible ({type(exc).__name__})") from exc
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            raise AlertError(str((parsed or {}).get("description") or "Réponse Telegram invalide"))
        with self._lock:
            self._state["last_sent_at"] = int(time.time())
            self._state["last_error"] = ""
            self._save_locked()

    def send_test(self) -> dict:
        self.send_message("🔔 Test Xtream M3U Local : les alertes Telegram fonctionnent correctement !")
        return self.status()

    def notify(self, category: str, dedupe_key: str, text: str, *, cooldown: float = 3600,
               persist: bool = False) -> bool:
        """Envoie une alerte en arrière-plan si Telegram est actif, l'événement coché et hors délai anti-spam."""
        with self._lock:
            if not self._state["enabled"] or not self._state["bot_token"] or not self._state["chat_id"]:
                return False
            if category in DEFAULT_EVENTS and not self._state["events"].get(category, True):
                return False
            now_mono = time.monotonic()
            now_wall = time.time()
            if persist and dedupe_key in self._state["sent"]:
                if cooldown <= 0 or (now_wall - self._state["sent"][dedupe_key]) < cooldown:
                    return False
            if not persist and self._cooldowns.get(dedupe_key, 0.0) > now_mono:
                return False
            if persist:
                self._state["sent"][dedupe_key] = now_wall
                self._save_locked()
            else:
                self._cooldowns[dedupe_key] = now_mono + cooldown

        def _send() -> None:
            try:
                self.send_message(text)
            except AlertError as exc:
                LOG.warning("Alerte Telegram non envoyée (%s) : %s", category, exc)

        threading.Thread(target=_send, name=f"tg-alert-{category}", daemon=True).start()
        return True

    # ----------------------------------------------------------- surveillance
    def check_expiries(self, api) -> int:
        """Vérifie les dates d'expiration de tous les abonnements (paliers J-7, J-2, expiré)."""
        if api is None:
            return 0
        accounts_fn = getattr(api, "accounts", None)
        entries = accounts_fn() if accounts_fn is not None else [{"index": 1, "name": "Mon abonnement", "account": api.account()}]
        now = time.time()
        sent = 0
        for row in entries:
            acct = row.get("account") or {}
            raw_exp = acct.get("exp_date")
            try:
                exp = int(str(raw_exp))
            except (TypeError, ValueError):
                continue
            if exp <= 0:
                continue
            days = (exp - now) / 86400
            name = row.get("name") or f"Abonnement {row.get('index', 1)}"
            idx = row.get("index", 1)
            date_str = time.strftime("%d/%m/%Y", time.localtime(exp))
            if days <= 0:
                tier, msg = "expired", f"🚨 Abonnement « {name} » expiré (échéance : {date_str})."
            elif days <= 2:
                tier, msg = "2d", f"⚠️ Abonnement « {name} » expire dans moins de 48 h (le {date_str})."
            elif days <= 7:
                tier, msg = "7d", f"📅 Abonnement « {name} » expire dans {max(1, int(days))} jour(s) (le {date_str})."
            else:
                continue
            key = f"expiry:{idx}:{exp}:{tier}"
            if self.notify("expiry", key, msg, cooldown=0, persist=True):
                sent += 1
        return sent

    def check_tunnel(self, tunnel_mgr) -> bool:
        if tunnel_mgr is None:
            return False
        st = tunnel_mgr.status()
        state = str(st.get("state") or "")
        host = st.get("hostname") or ""
        prev = self._last_tunnel_state
        self._last_tunnel_state = state
        if prev == "connected" and state in ("error", "stopped") and host:
            return self.notify(
                "tunnel", f"tunnel:{host}",
                f"🌐 Tunnel Cloudflare ({host}) déconnecté (état : {state}).",
                cooldown=3600,
            )
        return False

    def build_weekly_summary(self, api, streams=None) -> str:
        """Construit un récapitulatif lisible des 7 derniers jours (temps, top chaînes, bascules, expirations)."""
        now = time.time()
        entries = streams.history() if streams is not None else []
        recent = [h for h in entries if now - h.get("started_at", 0) <= 7 * 86400]
        total_sec = sum(int(h.get("seconds", 0) or 0) for h in recent)
        total_switches = sum(int(h.get("switches", 0) or 0) for h in recent)

        def fmt_dur(sec: int) -> str:
            h, rem = divmod(max(0, sec), 3600)
            m = rem // 60
            return f"{h} h {m:02d}" if h else f"{m} min"

        lines = [f"📊 Récapitulatif Xtream M3U Local (7 derniers jours)"]
        lines.append(f"• {len(recent)} lecture(s) · {fmt_dur(total_sec)} cumulées · {total_switches} bascule(s)")

        by_dev: dict[str, int] = {}
        by_ch: dict[str, int] = {}
        unstable: dict[str, int] = {}
        for h in recent:
            dev = str(h.get("device") or "").strip() or (f"IP {h.get('client')}" if h.get("client") else "Sans code")
            secs = int(h.get("seconds", 0) or 0)
            by_dev[dev] = by_dev.get(dev, 0) + secs
            lbl = h.get("label") or h.get("item_id") or "?"
            if secs >= 20:
                by_ch[lbl] = by_ch.get(lbl, 0) + secs
            if h.get("switches"):
                unstable[lbl] = unstable.get(lbl, 0) + int(h["switches"])

        if by_dev:
            top_devs = sorted(by_dev.items(), key=lambda kv: -kv[1])[:4]
            lines.append("👤 Par personne : " + " · ".join(f"{k} ({fmt_dur(v)})" for k, v in top_devs))
        if by_ch:
            top_chs = sorted(by_ch.items(), key=lambda kv: -kv[1])[:3]
            lines.append("📺 Top chaînes : " + " · ".join(f"{k} ({fmt_dur(v)})" for k, v in top_chs))
        if unstable:
            top_un = sorted(unstable.items(), key=lambda kv: -kv[1])[:3]
            lines.append("🔁 Plus de bascules : " + " · ".join(f"{k} ({v})" for k, v in top_un))

        if api is not None:
            try:
                accounts_fn = getattr(api, "accounts", None)
                rows = accounts_fn() if accounts_fn is not None else [{"index": 1, "name": "Abonnement 1", "account": api.account()}]
                exp_bits = []
                for r in rows:
                    raw_exp = (r.get("account") or {}).get("exp_date")
                    try:
                        exp = int(str(raw_exp))
                    except (TypeError, ValueError):
                        continue
                    if exp > 0:
                        days_left = int((exp - now) / 86400)
                        name = r.get("name") or f"Abo {r.get('index', 1)}"
                        exp_bits.append(f"{name} ({'expiré' if days_left <= 0 else f'J-{days_left}'})")
                if exp_bits:
                    lines.append("🔑 Abonnements : " + " · ".join(exp_bits))
            except Exception:
                pass
        return "\n".join(lines)

    def send_weekly_summary(self, api, streams=None) -> dict:
        self.send_message(self.build_weekly_summary(api, streams))
        return self.status()

    def check_weekly(self, api, streams=None) -> bool:
        """Envoie le récapitulatif hebdomadaire le dimanche à partir de 20 h (une seule fois par semaine)."""
        lt = time.localtime()
        if lt.tm_wday != 6 or lt.tm_hour < 20:
            return False
        week_key = f"weekly:{time.strftime('%G-W%V', lt)}"
        return self.notify("weekly", week_key, self.build_weekly_summary(api, streams), cooldown=0, persist=True)

    # ---------------------------------------------- commandes interactives
    def build_help_text(self) -> str:
        return "\n".join([
            f"🤖 Commandes Xtream M3U Local (v{__version__})",
            "• /statut — Qui regarde, débit, durée, bascules + boutons rapides",
            "• /abos — Abonnements, connexions et dates d'expiration",
            "• /historique — Activité et bascules des dernières 24 h",
            "• /sante — Quarantaine, fiabilité abonnements (/sante reset pour vider)",
            "• /tunnel — Tunnel Cloudflare, domaines, IP bloquées et appareils",
            "• /pause [nom] — Mettre un appareil en pause (ou choisir via boutons)",
            "• /reprendre [nom] — Réactiver un appareil en pause",
            "• /diag — Diagnostic rapide (abonnements, tunnel, EPG, sauvegardes)",
            "• /backup — Recevoir la sauvegarde JSON (playlists + appareils)",
            "• /recap — Récapitulatif complet des 7 derniers jours",
            "• /bascule [id ou nom] — Signaler une chaîne figée (quarantaine 2 h) et forcer le secours",
            "• /stop <id ou nom> — Couper une lecture en cours (ex. /stop 4 ou /stop Chambre)",
            "• /aide — Afficher cette aide",
        ])

    def _live_status_markup(self, active: list[dict]) -> dict:
        rows: list[list[dict]] = [[
            {"text": "🔄 Actualiser", "callback_data": "statut"},
            {"text": "🩺 Santé", "callback_data": "sante"},
            {"text": "🔑 Abos", "callback_data": "abos"},
        ]]
        for s in active[:4]:
            who = str(s.get("device") or s.get("client") or f"#{s.get('id')}")[:16]
            row = []
            if s.get("kind") in ("live", "hls"):
                row.append({"text": f"🔁 Secours {who}", "callback_data": f"switch:{s.get('id')}"})
            row.append({"text": f"⏹ Couper {who}", "callback_data": f"stop:{s.get('id')}"})
            rows.append(row)
        return {"inline_keyboard": rows}

    def build_live_status(self, api, tunnel_mgr=None, streams=None, devices=None) -> str:
        """État en direct : lectures actives (qui, quoi, débit, durée, bascules) + résumé serveur."""
        pnames = _provider_names(api)
        active = streams.list() if streams is not None else []
        lines = [f"📡 Statut Xtream M3U Local (v{__version__})"]
        if active:
            lines.append(f"▶️ {len(active)} lecture(s) en cours :")
            for s in active[:12]:
                who = s.get("device") or (f"IP {s.get('client')}" if s.get("client") else "Sans code")
                if int(s.get("viewers") or 1) > 1:
                    who = f"{who} ({s['viewers']} écrans)"
                label = s.get("label") or s.get("channel") or f"Flux {s.get('item_id', '?')}"
                kind = _KIND_LABELS.get(str(s.get("kind") or "live"), str(s.get("kind") or "Direct"))
                dur = _fmt_duration(s.get("seconds") or 0)
                rate = _fmt_rate(s.get("bitrate_bps") or 0)
                vol = _fmt_bytes(s.get("bytes") or 0)
                switches = int(s.get("switches") or 0)
                sw_txt = f"🔁 {switches} bascule{'s' if switches > 1 else ''}" if switches else "✅ stable"
                prov = pnames.get(str(s.get("provider") or "1"), "")
                meta = [kind, f"depuis {dur}"]
                if rate:
                    meta.append(rate)
                if vol:
                    meta.append(vol)
                if prov and len(pnames) > 1:
                    meta.append(prov)
                meta.append(sw_txt)
                lines.append(f"• #{s.get('id')} {who} → {label} ({' · '.join(meta)})")
            if len(active) > 12:
                lines.append(f"… et {len(active) - 12} autre(s) lecture(s)")
        else:
            lines.append("😴 Aucune lecture en cours.")

        # Connexions par abonnement
        if streams is not None:
            prov_ids = list(pnames.keys()) or ["1"]
            bits = []
            for pid in prov_ids:
                used = streams.count(pid)
                lim = streams.limit(pid)
                cap = str(lim) if lim > 0 else "∞"
                label = pnames.get(pid, f"Abo {pid}")
                bits.append(f"{label} {used}/{cap}" if len(prov_ids) > 1 else f"{used}/{cap}")
            lines.append("🔌 Connexions : " + " · ".join(bits))

        # Quarantaine santé
        if streams is not None and hasattr(streams, "health"):
            quarantined = streams.health.snapshot()
            if quarantined:
                lines.append(f"🩺 Quarantaine : {len(quarantined)} flux mis de côté (/sante)")

        # Tunnel Cloudflare
        if tunnel_mgr is not None:
            st = tunnel_mgr.status()
            if st.get("enabled") or st.get("hostname"):
                state = str(st.get("state") or "")
                host = st.get("hostname") or ""
                icon = "🟢" if state == "connected" else ("🟡" if state in ("starting", "connecting") else "🔴")
                lines.append(f"🌐 Tunnel : {icon} {state or 'inconnu'}{f' ({host})' if host else ''}")

        # Appareils en pause / hors plage horaire
        if devices is not None:
            try:
                all_devs = devices.list()
                paused = sum(1 for d in all_devs if d.get("paused"))
                sched = sum(1 for d in all_devs if not d.get("paused") and devices_mod.is_schedule_blocked(d))
                if paused:
                    lines.append(f"⏸ {paused} appareil(s) en pause sur {len(all_devs)}")
                if sched:
                    lines.append(f"🌙 {sched} appareil(s) hors plage horaire")
            except Exception:
                pass

        lines.append(f"⏱ Serveur en ligne depuis {_fmt_duration(time.time() - self._started_at)}")
        return "\n".join(lines)

    def build_providers_status(self, api, streams=None) -> str:
        """État détaillé des abonnements (statut, expiration, connexions, éventuelle pause 429)."""
        if api is None:
            return "🔑 Aucun abonnement configuré."
        accounts_fn = getattr(api, "accounts", None)
        try:
            rows = accounts_fn() if accounts_fn is not None else [
                {"index": 1, "name": _provider_names(api).get("1", "Abonnement 1"), "account": api.account()}
            ]
        except Exception as exc:
            return f"⚠️ Impossible de lire les abonnements : {exc}"
        apis_by_idx = {}
        if getattr(api, "apis", None) and getattr(api, "indices", None):
            apis_by_idx = {int(i): a for i, a in zip(api.indices, api.apis)}
        else:
            apis_by_idx = {1: api}
        now = time.time()
        lines = [f"🔑 Abonnements ({len(rows)})"]
        for r in rows:
            idx = int(r.get("index") or 1)
            pid = str(idx)
            name = r.get("name") or f"Abonnement {idx}"
            acct = r.get("account") or {}
            status = str(acct.get("status") or "?")
            exp_txt = "illimité"
            raw_exp = acct.get("exp_date")
            try:
                exp = int(str(raw_exp))
            except (TypeError, ValueError):
                exp = 0
            if exp > 0:
                days_left = int((exp - now) / 86400)
                date_str = time.strftime("%d/%m/%Y", time.localtime(exp))
                exp_txt = f"expiré ({date_str})" if days_left <= 0 else f"expire le {date_str} (J-{days_left})"
            used = streams.count(pid) if streams is not None else 0
            lim = streams.limit(pid) if streams is not None else int(acct.get("max_connections") or 0)
            cap = str(lim) if lim > 0 else "?"
            sub_api = apis_by_idx.get(idx)
            paused = sub_api.paused_for() if sub_api is not None and hasattr(sub_api, "paused_for") else 0
            icon = "🚨" if (exp > 0 and exp <= now) else ("⏳" if paused > 0 else ("✅" if status.lower() == "active" else "⚠️"))
            extra = f" · ⏳ pause 429 ({int(paused)} s)" if paused > 0 else ""
            lines.append(f"{icon} {name} : {status} · {exp_txt} · {used}/{cap} conn.{extra}")
        return "\n".join(lines)

    def build_history_status(self, streams=None) -> str:
        """Activité et bascules des dernières 24 heures."""
        if streams is None:
            return "📜 Historique indisponible."
        now = time.time()
        entries = streams.history()
        recent = [h for h in entries if now - float(h.get("started_at") or 0) <= 86400]
        if not recent:
            return "📜 Aucune lecture enregistrée sur les dernières 24 h."
        total_sec = sum(int(h.get("seconds") or 0) for h in recent)
        total_sw = sum(int(h.get("switches") or 0) for h in recent)
        lines = [
            "📜 Historique (dernières 24 h)",
            f"• {len(recent)} lecture(s) · {_fmt_duration(total_sec)} cumulées · {total_sw} bascule(s)",
        ]
        by_dev: dict[str, int] = {}
        for h in recent:
            dev = str(h.get("device") or "").strip() or (f"IP {h.get('client')}" if h.get("client") else "Sans code")
            by_dev[dev] = by_dev.get(dev, 0) + int(h.get("seconds") or 0)
        if by_dev:
            top = sorted(by_dev.items(), key=lambda kv: -kv[1])[:4]
            lines.append("👤 Par appareil : " + " · ".join(f"{k} ({_fmt_duration(v)})" for k, v in top))
        lines.append("Dernières lectures :")
        for h in sorted(recent, key=lambda x: -float(x.get("started_at") or 0))[:8]:
            when = time.strftime("%H:%M", time.localtime(float(h.get("started_at") or now)))
            dev = str(h.get("device") or "").strip() or (f"IP {h.get('client')}" if h.get("client") else "Sans code")
            lbl = h.get("label") or h.get("item_id") or "?"
            dur = _fmt_duration(h.get("seconds") or 0)
            sw = int(h.get("switches") or 0)
            sw_txt = f" · 🔁 {sw}" if sw else ""
            lines.append(f"• {when} · {dev} → {lbl} ({dur}{sw_txt})")
        return "\n".join(lines)

    def build_health_status(self, streams=None, api=None) -> str:
        """Flux en quarantaine, classement fiabilité par abonnement et chaînes ayant le plus basculé (7 j)."""
        if streams is None:
            return "🩺 Suivi santé indisponible."
        lines = ["🩺 Santé des flux & fiabilité"]
        quarantined = streams.health.snapshot() if hasattr(streams, "health") else {}
        if quarantined:
            lines.append(f"⚠️ {len(quarantined)} flux en quarantaine temporaire :")
            lookup = getattr(api, "lookup", None) if api is not None else None
            for sid, rem in sorted(quarantined.items(), key=lambda kv: -kv[1])[:10]:
                item = lookup("live", sid) if lookup is not None else None
                name = (item.get("name") if isinstance(item, dict) else None) or f"Flux {sid}"
                lines.append(f"• {name} (#{sid}) — reste {_fmt_duration(rem)}")
            lines.append("💡 Envoie /sante reset pour réinitialiser la quarantaine.")
        else:
            lines.append("✅ Aucun flux en quarantaine actuellement.")
        now = time.time()
        pnames = _provider_names(api)
        prov_stats: dict[str, list[int]] = {}  # pid -> [sessions, stable_sessions, seconds, switches]
        unstable: dict[str, int] = {}
        for h in streams.history():
            if now - float(h.get("started_at") or 0) > 7 * 86400:
                continue
            sw = int(h.get("switches") or 0)
            sec = int(h.get("seconds") or 0)
            pid = str(h.get("provider") or "1")
            st = prov_stats.setdefault(pid, [0, 0, 0, 0])
            st[0] += 1
            if sw == 0:
                st[1] += 1
            st[2] += sec
            st[3] += sw
            if sw:
                lbl = h.get("label") or h.get("item_id") or "?"
                unstable[lbl] = unstable.get(lbl, 0) + sw
        if prov_stats:
            lines.append("📊 Fiabilité abonnements (7 j) :")
            ranked = sorted(prov_stats.items(), key=lambda kv: (-(kv[1][1] / max(1, kv[1][0])), -kv[1][2]))
            for pid, (sess, stable, sec, sw) in ranked:
                pct = int(round(100 * stable / max(1, sess)))
                sph = sw / max(0.1, sec / 3600) if sec >= 60 else float(sw)
                pname = pnames.get(pid, f"Abonnement {pid}")
                lines.append(f"• {pname} : {pct} % stable ({sess} lect., {sw} basc., {sph:.1f}/h)")
        if unstable:
            top = sorted(unstable.items(), key=lambda kv: -kv[1])[:5]
            lines.append("🔁 Plus de bascules (7 j) : " + " · ".join(f"{k} ({v})" for k, v in top))
        return "\n".join(lines)

    def build_tunnel_status(self, tunnel_mgr=None, devices=None, guard=None) -> str:
        """État du tunnel Cloudflare, des domaines reverse proxy, des IP bloquées et des appareils."""
        lines = ["🌐 Accès distant, sécurité & appareils"]
        if tunnel_mgr is not None:
            st = tunnel_mgr.status()
            state = str(st.get("state") or "stopped")
            host = st.get("hostname") or ""
            icon = "🟢" if state == "connected" else ("🟡" if state in ("starting", "connecting") else "🔴")
            lines.append(f"• Tunnel Cloudflare : {icon} {state}{f' — https://{host}' if host else ''}")
        else:
            lines.append("• Tunnel Cloudflare : non configuré")
        hosts = settings.public_hosts()
        if hosts:
            lines.append("• Domaines déclarés : " + ", ".join(f"https://{h}" for h in hosts[:5]))
        g = guard or access.current_guard()
        blocked = g.blocked() if g is not None else []
        if blocked:
            lines.append(f"🛡️ IP bloquées ({len(blocked)}) : " + ", ".join(
                f"{b['ip']} ({_fmt_duration(b['seconds'])})" for b in blocked[:5]
            ))
        else:
            lines.append("🛡️ Sécurité : aucune IP bloquée actuellement")
        if devices is not None:
            try:
                all_devs = devices.list()
                paused = [d.get("name") or d.get("id") for d in all_devs if d.get("paused")]
                sched = [d.get("name") or d.get("id") for d in all_devs
                         if not d.get("paused") and devices_mod.is_schedule_blocked(d)]
                parts = []
                if paused:
                    parts.append(f"{len(paused)} en pause : {', '.join(paused[:4])}")
                if sched:
                    parts.append(f"{len(sched)} hors horaire : {', '.join(sched[:4])}")
                lines.append(f"• Appareils : {len(all_devs)} configuré(s)"
                             + (f" ({' ; '.join(parts)})" if parts else " (tous actifs)"))
            except Exception:
                pass
        return "\n".join(lines)

    def handle_pause_command(self, arg: str, *, pause: bool, devices=None, streams=None) -> tuple[str, dict | None]:
        """Met un appareil en pause ou le réactive (/pause, /reprendre), avec boutons si aucun nom précisé."""
        if devices is None:
            return "📱 Gestion des appareils indisponible.", None
        all_devs = devices.list()
        if not all_devs:
            return "📱 Aucun appareil configuré.", None
        if not arg:
            verb = "mettre en pause" if pause else "réactiver"
            lines = [f"📱 Choisis un appareil à {verb} :"]
            buttons: list[dict] = []
            for d in all_devs[:10]:
                is_p = bool(d.get("paused"))
                sched_off = not is_p and devices_mod.is_schedule_blocked(d)
                icon = "⏸" if is_p else ("🌙" if sched_off else "▶️")
                sched_txt = f" ({d['schedule_start']}–{d['schedule_end']})" if d.get("schedule_start") and d.get("schedule_end") else ""
                lines.append(f"{icon} {d['name']}{sched_txt}")
                if is_p:
                    buttons.append({"text": f"▶ Reprendre {d['name'][:16]}", "callback_data": f"resume:{d['id']}"})
                else:
                    buttons.append({"text": f"⏸ Pause {d['name'][:16]}", "callback_data": f"pause:{d['id']}"})
            rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
            return "\n".join(lines), {"inline_keyboard": rows} if rows else None

        needle = arg.strip().lower()
        target = next((d for d in all_devs if str(d.get("id") or "").lower() == needle
                       or str(d.get("name") or "").lower() == needle
                       or str(d.get("username") or "").lower() == needle), None)
        if target is None:
            target = next((d for d in all_devs if needle in str(d.get("name") or "").lower()), None)
        if target is None:
            return f"❓ Aucun appareil trouvé pour « {arg} ».", None
        updated = devices.update(target["id"], {"paused": pause})
        stopped = 0
        if pause and streams is not None:
            stopped = streams.stop_device(target["id"])
        if pause:
            extra = f" ({stopped} lecture(s) coupée(s))" if stopped else ""
            return (f"⏸ Appareil « {updated['name']} » mis en pause{extra}.",
                    {"inline_keyboard": [[{"text": f"▶ Reprendre {updated['name'][:18]}", "callback_data": f"resume:{updated['id']}"}]]})
        return (f"▶️ Appareil « {updated['name']} » réactivé.",
                {"inline_keyboard": [[{"text": f"⏸ Pause {updated['name'][:18]}", "callback_data": f"pause:{updated['id']}"}]]})

    def build_diag_status(self, api, tunnel_mgr=None, streams=None, epg=None, devices=None,
                          guard=None, backup_mgr=None) -> str:
        """Diagnostic rapide (sans consommer de connexion vidéo fournisseur)."""
        lines = [f"🧪 Diagnostic rapide Xtream M3U Local (v{__version__})"]
        # Abonnements & catalogues en mémoire
        if api is not None:
            try:
                st_live = api.kind_state("live")
                st_vod = api.kind_state("vod")
                st_ser = api.kind_state("series")
                lines.append(
                    f"• Catalogues : {len(st_live.items or ())} live · "
                    f"{len(st_vod.items or ())} films · {len(st_ser.items or ())} séries"
                )
            except Exception:
                pass
            lines.append(self.build_providers_status(api, streams))
        # Tunnel & IP
        if tunnel_mgr is not None:
            st = tunnel_mgr.status()
            state = str(st.get("state") or "stopped")
            host = st.get("hostname") or ""
            icon = "🟢" if state == "connected" else "🔴"
            lines.append(f"• Tunnel : {icon} {state}{f' ({host})' if host else ''}")
        g = guard or access.current_guard()
        if g is not None:
            blk = g.blocked()
            lines.append(f"• IP bloquées : {len(blk)}" if blk else "• IP bloquées : 0")
        # EPG
        if epg is not None and hasattr(epg, "status"):
            try:
                es = epg.status()
                if isinstance(es, dict):
                    ext_n = len(es.get("external") or ())
                    lines.append(f"• Guide TV (EPG) : {'actif' if es.get('enabled', True) else 'désactivé'} ({ext_n} guide(s) externe(s))")
            except Exception:
                pass
        # Sauvegardes rotatives
        bm = backup_mgr or backups.current()
        if bm is not None:
            snaps = bm.list()
            lines.append(f"• Sauvegardes locales : {len(snaps)} instantané(s)")
        # Santé conteneur (RAM, uptime, threads, cache disque)
        try:
            from .httputil import runtime_metrics
            m = runtime_metrics(str(self.path.parent))
            up = _fmt_duration(m["uptime_seconds"])
            lines.append(
                f"• Conteneur : {m['ram_mb']:.0f} Mo RAM · uptime {up} · "
                f"{m['threads']} threads · cache {m['cache_mb']:.1f} Mo"
            )
        except Exception:
            pass
        return "\n".join(lines)

    def handle_backup_command(self, store=None, devices=None, backup_mgr=None) -> str:
        """Génère et envoie la sauvegarde JSON portable (playlists + appareils) en pièce jointe Telegram."""
        if store is None:
            return "💾 Sauvegarde indisponible (magasin de playlists non connecté)."
        payload = backups.build_backup_payload(store, devices, reason="telegram")
        raw = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(payload["exported_at"]))
        filename = f"xtream-m3u-backup-{stamp}.json"
        pl_n = len(payload.get("playlists") or ())
        dev_n = len((payload.get("devices") or {}).get("devices") or ())
        caption = f"💾 Sauvegarde Xtream M3U Local v{__version__} — {pl_n} playlist(s), {dev_n} appareil(s) (sans mots de passe fournisseur)"
        bm = backup_mgr or backups.current()
        if bm is not None:
            bm.create(store, devices, reason="telegram")
        self.send_document(filename, raw, caption=caption)
        return ""

    def handle_stop_command(self, arg: str, streams=None, devices=None) -> str:
        """Coupe une lecture active par numéro (#id) ou par nom d'appareil."""
        if streams is None:
            return "⏹ Gestionnaire de lectures indisponible."
        active = streams.list()
        if not arg:
            if not active:
                return "😴 Aucune lecture en cours à couper."
            lines = ["⏹ Quelle lecture couper ? Envoie /stop <numéro> ou /stop <appareil> :"]
            for s in active[:10]:
                who = s.get("device") or (f"IP {s.get('client')}" if s.get("client") else "Sans code")
                lbl = s.get("label") or s.get("channel") or f"Flux {s.get('item_id', '?')}"
                lines.append(f"• /stop {s.get('id')} — {who} → {lbl}")
            return "\n".join(lines)
        token = arg.lstrip("#").strip()
        if token.isdigit():
            sid = int(token)
            found = next((s for s in active if int(s.get("id") or -1) == sid), None)
            if streams.stop(sid):
                if found:
                    who = found.get("device") or found.get("client") or "lecteur"
                    lbl = found.get("label") or found.get("channel") or f"#{sid}"
                    return f"⏹ Lecture #{sid} coupée ({who} — {lbl})."
                return f"⏹ Lecture #{sid} coupée."
            return f"❓ Aucune lecture active avec le numéro #{sid}."
        needle = token.lower()
        stopped = 0
        matched_label = ""
        for s in active:
            names = [str(s.get("device") or ""), *[str(d) for d in (s.get("devices") or [])]]
            if any(needle in n.lower() for n in names if n):
                if streams.stop(int(s["id"])):
                    stopped += 1
                    matched_label = matched_label or (s.get("device") or token)
        if not stopped and devices is not None:
            try:
                for d in devices.list():
                    if needle in str(d.get("name") or "").lower():
                        stopped += streams.stop_device(str(d.get("id") or ""))
                        matched_label = matched_label or str(d.get("name") or token)
            except Exception:
                pass
        if stopped:
            return f"⏹ {stopped} lecture(s) coupée(s) pour « {matched_label or token} »."
        return f"❓ Aucune lecture active trouvée pour « {token} »."

    def handle_switch_command(self, arg: str, streams=None, devices=None) -> tuple[str, dict | None]:
        """Signale une source figée (quarantaine 2 h) et force la bascule sur le secours sans cooldown."""
        if streams is None:
            return "🔁 Gestionnaire de lectures indisponible.", None
        active = [s for s in streams.list() if s.get("kind") in ("live", "hls")]
        if not active:
            return "😴 Aucune lecture TV en direct en cours à basculer.", None
        token = arg.lstrip("#").strip()
        target = None
        if not token:
            if len(active) == 1:
                target = active[0]
            else:
                lines = ["🔁 Quelle chaîne figée basculer sur le secours ? Choisis ci-dessous ou envoie /bascule <id ou nom> :"]
                rows = []
                for s in active[:8]:
                    who = s.get("device") or (f"IP {s.get('client')}" if s.get("client") else "Sans code")
                    lbl = s.get("label") or s.get("channel") or f"Flux {s.get('item_id', '?')}"
                    lines.append(f"• /bascule {s.get('id')} — {who} → {lbl}")
                    rows.append([{"text": f"🔁 {who[:14]} · {lbl[:18]}", "callback_data": f"switch:{s.get('id')}"}])
                return "\n".join(lines), {"inline_keyboard": rows}
        elif token.isdigit():
            sid = int(token)
            target = next((s for s in active if int(s.get("id") or -1) == sid), None)
        else:
            needle = token.lower()
            for s in active:
                haystack = [
                    str(s.get("device") or ""),
                    *(str(d) for d in (s.get("devices") or [])),
                    str(s.get("channel") or ""),
                    str(s.get("label") or ""),
                ]
                if any(needle in h.lower() for h in haystack if h):
                    target = s
                    break
        if target is None:
            return f"❓ Aucune lecture en direct trouvée pour « {token} ».", None
        info = streams.force_switch(int(target["id"]))
        if info is None:
            return f"❓ La lecture #{target.get('id')} s'est déjà arrêtée.", None
        who = info.get("device") or info.get("client") or "lecteur"
        ch = info.get("channel") or f"#{info['id']}"
        mins = max(1, int(info.get("duration") or 7200) // 60)
        return (
            f"🔁 Source #{info['bad_sid']} de « {ch} » ({who}) mise en quarantaine ({mins} min). "
            "Le lecteur bascule sur la version de secours dès reconnexion ou zapping.",
            None,
        )

    def handle_command_rich(self, text: str, *, api=None, tunnel_mgr=None, streams=None, devices=None,
                            store=None, epg=None, guard=None, backup_mgr=None) -> tuple[str | None, dict | None]:
        """Traite une commande slash Telegram et retourne ``(texte, reply_markup_ou_None)``."""
        raw = str(text or "").strip()
        if not raw.startswith("/"):
            return None, None
        parts = raw.split(None, 1)
        cmd = parts[0].split("@", 1)[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd in ("/statut", "/status", "/live", "/en_cours"):
            active = streams.list() if streams is not None else []
            return self.build_live_status(api, tunnel_mgr, streams, devices), self._live_status_markup(active)
        if cmd in ("/abos", "/abonnements", "/providers", "/comptes"):
            return (self.build_providers_status(api, streams),
                    {"inline_keyboard": [[{"text": "🔄 Actualiser", "callback_data": "abos"},
                                          {"text": "📡 Statut", "callback_data": "statut"}]]})
        if cmd in ("/historique", "/histo", "/aujourd_hui", "/today"):
            return self.build_history_status(streams), None
        if cmd in ("/sante", "/health", "/bascules", "/instables"):
            if arg.lower() in ("reset", "effacer", "vider"):
                if streams is not None and hasattr(streams, "health"):
                    streams.health.reset()
                    return "✅ Quarantaine des flux réinitialisée : toutes les versions repassent en tête.", None
                return "🩺 Suivi santé indisponible.", None
            body = self.build_health_status(streams, api)
            quarantined = streams.health.snapshot() if streams is not None and hasattr(streams, "health") else {}
            btns = [{"text": "🔄 Actualiser", "callback_data": "sante"}]
            if quarantined:
                btns.insert(0, {"text": "↺ Vider la quarantaine", "callback_data": "sante_reset"})
            return body, {"inline_keyboard": [btns]}
        if cmd in ("/tunnel", "/acces", "/distant"):
            g = guard or access.current_guard()
            body = self.build_tunnel_status(tunnel_mgr, devices, guard=g)
            btns = [{"text": "🔄 Actualiser", "callback_data": "tunnel"}]
            if g is not None and g.blocked():
                btns.insert(0, {"text": "🔓 Débloquer les IP", "callback_data": "unblock_ips"})
            return body, {"inline_keyboard": [btns]}
        if cmd in ("/pause",):
            return self.handle_pause_command(arg, pause=True, devices=devices, streams=streams)
        if cmd in ("/reprendre", "/resume", "/unpause"):
            return self.handle_pause_command(arg, pause=False, devices=devices, streams=streams)
        if cmd in ("/diag", "/diagnostic"):
            return self.build_diag_status(api, tunnel_mgr, streams, epg, devices, guard, backup_mgr), None
        if cmd in ("/backup", "/sauvegarde"):
            msg = self.handle_backup_command(store=store, devices=devices, backup_mgr=backup_mgr)
            return (msg or None), None
        if cmd in ("/recap", "/weekly", "/semaine"):
            return self.build_weekly_summary(api, streams), None
        if cmd in ("/bascule", "/secours", "/fige", "/figee", "/switch"):
            return self.handle_switch_command(arg, streams, devices)
        if cmd in ("/stop", "/couper"):
            return self.handle_stop_command(arg, streams, devices), None
        if cmd in ("/aide", "/help", "/start"):
            return self.build_help_text(), None
        return "❓ Commande inconnue. Envoie /aide pour la liste des commandes.", None

    def handle_command(self, text: str, *, api=None, tunnel_mgr=None, streams=None, devices=None,
                       store=None, epg=None, guard=None, backup_mgr=None) -> str | None:
        reply, _ = self.handle_command_rich(
            text, api=api, tunnel_mgr=tunnel_mgr, streams=streams, devices=devices,
            store=store, epg=epg, guard=guard, backup_mgr=backup_mgr,
        )
        return reply

    def handle_callback(self, data: str, *, api=None, tunnel_mgr=None, streams=None, devices=None,
                        guard=None) -> tuple[str, str | None, dict | None]:
        """Traite un clic sur un bouton inline. Retourne ``(toast, nouveau_texte_ou_None, nouveau_markup)``."""
        cb = str(data or "").strip()
        if cb == "statut":
            active = streams.list() if streams is not None else []
            return "Actualisé", self.build_live_status(api, tunnel_mgr, streams, devices), self._live_status_markup(active)
        if cb == "abos":
            return ("Actualisé", self.build_providers_status(api, streams),
                    {"inline_keyboard": [[{"text": "🔄 Actualiser", "callback_data": "abos"},
                                          {"text": "📡 Statut", "callback_data": "statut"}]]})
        if cb == "sante":
            quarantined = streams.health.snapshot() if streams is not None and hasattr(streams, "health") else {}
            btns = [{"text": "🔄 Actualiser", "callback_data": "sante"}]
            if quarantined:
                btns.insert(0, {"text": "↺ Vider la quarantaine", "callback_data": "sante_reset"})
            return "Actualisé", self.build_health_status(streams, api), {"inline_keyboard": [btns]}
        if cb == "sante_reset":
            if streams is not None and hasattr(streams, "health"):
                streams.health.reset()
            return ("Quarantaine réinitialisée", self.build_health_status(streams, api),
                    {"inline_keyboard": [[{"text": "🔄 Actualiser", "callback_data": "sante"}]]})
        if cb == "tunnel":
            g = guard or access.current_guard()
            btns = [{"text": "🔄 Actualiser", "callback_data": "tunnel"}]
            if g is not None and g.blocked():
                btns.insert(0, {"text": "🔓 Débloquer les IP", "callback_data": "unblock_ips"})
            return "Actualisé", self.build_tunnel_status(tunnel_mgr, devices, guard=g), {"inline_keyboard": [btns]}
        if cb == "unblock_ips":
            g = guard or access.current_guard()
            n = g.unblock(None) if g is not None else 0
            return (f"{n} IP débloquée(s)", self.build_tunnel_status(tunnel_mgr, devices, guard=g),
                    {"inline_keyboard": [[{"text": "🔄 Actualiser", "callback_data": "tunnel"}]]})
        if cb.startswith("switch:"):
            sid = cb.split(":", 1)[1].strip()
            toast_txt, _ = self.handle_switch_command(sid, streams, devices)
            active = streams.list() if streams is not None else []
            return toast_txt, self.build_live_status(api, tunnel_mgr, streams, devices), self._live_status_markup(active)
        if cb.startswith("stop:"):
            sid = cb.split(":", 1)[1].strip()
            toast_txt = self.handle_stop_command(sid, streams, devices)
            active = streams.list() if streams is not None else []
            return toast_txt, self.build_live_status(api, tunnel_mgr, streams, devices), self._live_status_markup(active)
        if cb.startswith("pause:"):
            dev_id = cb.split(":", 1)[1].strip()
            msg, markup = self.handle_pause_command(dev_id, pause=True, devices=devices, streams=streams)
            return msg, msg, markup
        if cb.startswith("resume:"):
            dev_id = cb.split(":", 1)[1].strip()
            msg, markup = self.handle_pause_command(dev_id, pause=False, devices=devices, streams=streams)
            return msg, msg, markup
        return "Action inconnue", None, None

    def enforce_schedules(self, devices=None, streams=None) -> int:
        """Coupe doucement les lectures des appareils venant de sortir de leur plage horaire autorisée."""
        if devices is None or streams is None:
            return 0
        stopped = 0
        try:
            for d in devices.list():
                if devices_mod.is_schedule_blocked(d):
                    stopped += streams.stop_device(str(d.get("id") or ""))
        except Exception:
            pass
        return stopped

    def _poll_commands(self, api, tunnel_mgr=None, streams=None, devices=None,
                       store=None, epg=None, guard=None, backup_mgr=None) -> None:
        """Écoute en long-polling les commandes et boutons envoyés UNIQUEMENT par le chat_id couplé."""
        active_token = ""
        offset: int | None = None
        commands_registered = False
        backoff = 5.0
        while not self._stop.is_set():
            with self._lock:
                tok = self._state.get("bot_token") or ""
                cid = self._state.get("chat_id") or ""
                pairing_active = self._pairing is not None and self._pairing.get("status") == "waiting"
            if not tok or not cid or pairing_active:
                if not tok or not cid:
                    active_token = ""
                    offset = None
                    commands_registered = False
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            if tok != active_token:
                active_token = tok
                offset = None
                commands_registered = False
                backoff = 5.0
            if not commands_registered:
                try:
                    self._tg_call(tok, "setMyCommands", {"commands": BOT_COMMANDS}, timeout=8)
                except AlertError:
                    pass
                commands_registered = True
            try:
                if offset is None:
                    prev = self._tg_call(tok, "getUpdates?offset=-1&limit=1", timeout=8).get("result") or []
                    offset = int(prev[-1]["update_id"]) + 1 if prev else 0
                query = urlencode({"offset": offset, "limit": 20, "timeout": self._command_poll_timeout})
                http_timeout = max(10, self._command_poll_timeout + 10)
                updates = self._tg_call(tok, f"getUpdates?{query}", timeout=http_timeout).get("result") or []
                backoff = 5.0
            except AlertError as exc:
                LOG.debug("Écoute commandes Telegram interrompue : %s", exc)
                self._stop.wait(backoff)
                backoff = min(30.0, backoff * 2)
                continue
            for upd in updates:
                uid = int(upd.get("update_id") or 0)
                if uid >= offset:
                    offset = uid + 1
                with self._lock:
                    expected_cid = self._state.get("chat_id") or ""
                cb = upd.get("callback_query")
                if isinstance(cb, dict):
                    cb_msg = cb.get("message") or {}
                    cb_cid = str((cb_msg.get("chat") or {}).get("id") or "")
                    if not cb_cid or cb_cid != expected_cid:
                        continue
                    try:
                        toast_txt, new_text, new_markup = self.handle_callback(
                            str(cb.get("data") or ""), api=api, tunnel_mgr=tunnel_mgr,
                            streams=streams, devices=devices, guard=guard,
                        )
                        self.answer_callback(str(cb.get("id") or ""), toast_txt)
                        mid = cb_msg.get("message_id")
                        if new_text and mid:
                            self.edit_message(int(mid), new_text, reply_markup=new_markup)
                    except Exception as exc:
                        LOG.debug("Erreur bouton Telegram : %s", exc)
                    continue
                msg = upd.get("message") or {}
                msg_cid = str((msg.get("chat") or {}).get("id") or "")
                text = str(msg.get("text") or "").strip()
                if not msg_cid or msg_cid != expected_cid or not text.startswith("/"):
                    continue
                try:
                    reply, markup = self.handle_command_rich(
                        text, api=api, tunnel_mgr=tunnel_mgr, streams=streams, devices=devices,
                        store=store, epg=epg, guard=guard, backup_mgr=backup_mgr,
                    )
                    if reply:
                        self.send_message(reply, reply_markup=markup)
                except AlertError as exc:
                    LOG.warning("Réponse commande Telegram non envoyée : %s", exc)
                except Exception as exc:
                    LOG.debug("Erreur traitement commande Telegram : %s", exc)
            if self._command_poll_timeout == 0 and not updates:
                self._stop.wait(min(self._poll_interval, 0.2))

    def start_watchdog(self, api, tunnel_mgr=None, streams=None, devices=None, *,
                       store=None, epg=None, guard=None, backup_mgr=None,
                       initial_delay: float = 120, start_commands: bool = True) -> None:
        def _loop() -> None:
            if self._stop.wait(initial_delay):
                return
            last_tunnel = 0.0
            while not self._stop.is_set():
                try:
                    now_m = time.monotonic()
                    self.enforce_schedules(devices, streams)
                    if now_m - last_tunnel >= TUNNEL_CHECK_EVERY:
                        last_tunnel = now_m
                        if tunnel_mgr is not None and hasattr(tunnel_mgr, "check_health"):
                            tunnel_mgr.check_health()
                        self.check_tunnel(tunnel_mgr)
                        self.check_weekly(api, streams)
                        bm = backup_mgr or backups.current()
                        if bm is not None and store is not None:
                            bm.create(store, devices, reason="daily", min_interval=23 * 3600)
                    if now_m - self._last_expiry_check >= EXPIRY_CHECK_EVERY:
                        self._last_expiry_check = now_m
                        self.check_expiries(api)
                except Exception as exc:  # ne doit jamais interrompre le serveur
                    LOG.debug("Surveillance alertes ignorée : %s", exc)
                self._stop.wait(WATCHDOG_INTERVAL)

        threading.Thread(target=_loop, name="alerts-watchdog", daemon=True).start()
        if start_commands:
            with self._lock:
                already = self._commands_started
                self._commands_started = True
            if not already:
                threading.Thread(
                    target=self._poll_commands,
                    args=(api, tunnel_mgr, streams, devices, store, epg, guard, backup_mgr),
                    name="telegram-commands",
                    daemon=True,
                ).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()


_ALERTS: AlertManager | None = None


def install(manager: AlertManager | None) -> None:
    global _ALERTS
    _ALERTS = manager


def current() -> AlertManager | None:
    return _ALERTS


def notify(category: str, dedupe_key: str, text: str, *, cooldown: float = 3600, persist: bool = False) -> bool:
    mgr = _ALERTS
    if mgr is None:
        return False
    return mgr.notify(category, dedupe_key, text, cooldown=cooldown, persist=persist)

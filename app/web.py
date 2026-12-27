"""Interface Web de gestion (port 7778), séparée du port des lecteurs (7777)."""
from __future__ import annotations

import base64
import gzip
import hmac
import itertools
import json
import logging
import re
from collections import Counter, OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, access, alerts, backups, logos, nightly, people, provider_store, qrcode_svg, restoration, settings, tunnel
from .httputil import MIN_GZIP_SIZE, accepts_gzip, encode_body, etag_matches, etag_of
from .custom import InvalidPlaylist, PlaylistStore, validate_playlist
from .epg import EpgCache
import threading
import time

from .builder import (CUSTOM_PREFIX, FAVORITES_GROUP, add_favorites, display_logo, missing_group_channels, normalize,
                      regional_group_key, rule_matches, select_items)
from .custom import SLUG_RE, uses
from .epg import EpgUnavailable, read_schedule, xml_channel_id
from .httputil import runtime_metrics as httputil_runtime_metrics
from .server import KINDS, Config, UpstreamError, XtreamAPI, live_channels_in_order, order_entries, redact, redact_raw
from .devices import DeviceStore, InvalidDevice, is_blocked as device_is_blocked, is_schedule_blocked
from .streams import StreamManager
from .vod import SeriesCache

LOG = logging.getLogger("xtream-m3u-local.web")
STATIC_DIR = Path(__file__).with_name("static")
from . import foyer
from .veille import Halt

STATIC_FILES = {
    "/static/veille.js": ("veille.js", "text/javascript; charset=utf-8"),
    "/static/foyer.css": ("foyer.css", "text/css; charset=utf-8"),
    "/static/foyer.js": ("foyer.js", "text/javascript; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    # Nouvelle interface, servie sur « / » à la place de index.html sauf si ce navigateur a choisi l'ancienne.
    "/static/nouvelle.css": ("nouvelle.css", "text/css; charset=utf-8"),
    "/static/nouvelle-journal.js": ("nouvelle-journal.js", "text/javascript; charset=utf-8"),
    "/static/nouvelle.js": ("nouvelle.js", "text/javascript; charset=utf-8"),
    "/static/nouvelle-reglages.js": ("nouvelle-reglages.js", "text/javascript; charset=utf-8"),
    "/static/nouvelle-playlist.js": ("nouvelle-playlist.js", "text/javascript; charset=utf-8"),
    "/static/nouvelle-personnes.js": ("nouvelle-personnes.js", "text/javascript; charset=utf-8"),
    "/static/modeles.json": ("modeles.json", "application/json; charset=utf-8"),
    "/static/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/static/marque.svg": ("marque.svg", "image/svg+xml"),
    "/static/vendor/figtree.woff2": ("vendor/figtree.woff2", "font/woff2"),   # police Figtree, licence OFL, embarquée
    # Lecteur HLS pour l'aperçu dans le navigateur (hls.js 1.5.20, licence Apache 2.0, embarqué : aucun CDN).
    "/static/vendor/hls.light.min.js": ("vendor/hls.light.min.js", "text/javascript; charset=utf-8"),
}
SLUG_API = re.compile(r"^/api/playlists/([a-z0-9][a-z0-9_-]{0,59})$")
SERIES_API = re.compile(r"^/api/series/([0-9]{1,12})$")
DEVICE_API = re.compile(r"^/api/devices/([A-Za-z0-9_-]{1,16})$")
DEVICE_QR_API = re.compile(r"^/api/devices/([A-Za-z0-9_-]{1,16})/qr$")
PERSON_API = re.compile(r"^/api/people/([^/]{1,400})$")
STREAM_STOP_API = re.compile(r"^/api/streams/([0-9]{1,9})/stop$")
STREAM_SWITCH_API = re.compile(r"^/api/streams/([0-9]{1,9})/switch$")
PROVIDER_API = re.compile(r"^/api/providers/([2-9])$")
MIX_API = re.compile(r"^/api/providers/([1-9])/mix$")
CREDENTIALS_API = re.compile(r"^/api/providers/([1-9])/credentials$")
BACKUP_API = re.compile(r"^/api/backups/(backup-\d{8}-\d{6}(?:-\d{1,3})?\.json)$")
# Adresses qui changent la configuration : l'état est copié avant (voir ``_copy_before``).
CHANGE_API = re.compile(r"^/api/(?:settings|(?:playlists|devices|people|providers)"
                        r"(?:/(?!(?:preview|group-channels|probe)$).+)?)$")
CSP = (
    "default-src 'none'; style-src 'self'; font-src 'self'; script-src 'self'; connect-src 'self'{players}; "
    "media-src 'self' blob:{players}; img-src 'self' data: http: https:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


class WebHandler(BaseHTTPRequestHandler):
    def handle(self) -> None:
        # Navigateur ou lecteur qui ferme la connexion avant la fin de la réponse (rechargement, zapping,
        # délai dépassé) : normal, pas de trace d'erreur dans le journal.
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    server_version = f"XtreamM3ULocal-Web/{__version__}"
    sys_version = ""
    timeout = 60
    config: Config
    api: XtreamAPI
    store: PlaylistStore
    epg: EpgCache | None = None
    series: SeriesCache | None = None
    streams: StreamManager | None = None
    devices: DeviceStore | None = None

    def log_message(self, format: str, *args: object) -> None:
        LOG.info("%s %s %s", self.client_address[0], self.command, urlsplit(self.path).path)

    def log_error(self, format: str, *args: object) -> None:
        LOG.debug("HTTP error: " + format, *args)

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP.format(players=self.players_origin()))

    def output(self, status: int, data: bytes, content_type: str, *, auth_challenge: bool = False,
               cacheable: bool = False) -> None:
        etag = etag_of(data) if cacheable and status == 200 else None
        if etag and etag_matches(self.headers, etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self._security_headers()
            self.end_headers()
            return
        data, encoding = encode_body(self.headers, data, content_type)
        self.send_response(status)
        for key, value in encoding.items():
            self.send_header(key, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if etag else "no-store")
        if etag:
            self.send_header("ETag", etag)
        self._security_headers()
        if auth_challenge:
            self.send_header("WWW-Authenticate", 'Basic realm="Xtream M3U Local", charset="UTF-8"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_cached(self, raw: bytes | None, packed: bytes | None, etag: str, content_type: str, *,
                    allow_304: bool = True) -> None:
        """Réponse déjà sérialisée/compressée en mémoire : validation ``ETag``/``304`` sans recalcul.

        ``raw`` vaut ``None`` quand seule la version compressée est gardée en mémoire.
        """
        if allow_304 and etag_matches(self.headers, etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self._security_headers()
            self.end_headers()
            return
        use_gzip = packed is not None and accepts_gzip(self.headers)
        body = packed if use_gzip else (raw if raw is not None else gzip.decompress(packed or b""))
        self.send_response(200)
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self._security_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def players_origin(self) -> str:
        """Origine du port lecteurs (7777) autorisée pour l'aperçu HLS (CSP connect-src / media-src)."""
        if self.config.public_base_url:
            parts = urlsplit(self.config.public_base_url)
            return f" {parts.scheme}://{parts.netloc}"
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:.]{2,45}\]", host):
            return ""
        return f" http://{host}:{self.config.port}"

    def json(self, status: int, data: object) -> None:
        self.output(status, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ------------------------------------------------------------ sécurité
    def authorized(self) -> bool:
        if not self.config.web_password:
            return True
        raw = self.headers.get("Authorization", "")
        if not raw.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(raw[6:].strip(), validate=True).decode("utf-8")
        except (ValueError, UnicodeError):
            return False
        if ":" not in decoded:
            return False
        username, password = decoded.split(":", 1)
        user_ok = hmac.compare_digest(username.encode(), self.config.web_username.encode())
        pass_ok = hmac.compare_digest(password.encode(), self.config.web_password.encode())
        return user_ok and pass_ok

    def check_auth(self) -> bool:
        if not self.config.host_ok(self.headers.get("Host", ""), self.client_address[0]):
            # DNS rebinding : un site piégé ne doit pas pouvoir lire l'interface (codes, sauvegarde…).
            LOG.warning("Interface Web : nom d'hôte « %s » refusé (protection DNS rebinding) — ajoute-le dans "
                        "ALLOWED_HOSTS s'il est à toi", access.host_name(self.headers.get("Host", ""))[:80])
            self.output(403, "Nom d'hôte refusé : ouvre l'interface par l'adresse IP du serveur, un nom local "
                             "(.local, .lan…) ou ajoute ce nom dans ALLOWED_HOSTS\n".encode(), "text/plain; charset=utf-8")
            return False
        ip, remote = access.client_address(self.client_address[0], self.headers, self.config.proxies(),
                                           settings.local_networks(self.config))
        if remote:
            # L'interface de gestion reste sur le réseau local, sauf WEB_REMOTE=true (mot de passe obligatoire).
            if not self.config.web_remote:
                self.output(403, "Interface Web réservée au réseau local (WEB_REMOTE=false)\n".encode(),
                            "text/plain; charset=utf-8")
                return False
            wait = self.guard.blocked_for(ip)
            if wait:
                self.output(429, f"Trop d'essais : réessaie dans {wait} s\n".encode(), "text/plain; charset=utf-8")
                return False
        if self.authorized():
            return True
        if remote and self.headers.get("Authorization") and self.guard.fail(ip):
            LOG.warning("Interface Web : %s bloquée %d min (trop d'essais de mot de passe)", ip, access.BLOCK_SECONDS // 60)
        self.output(401, "Authentification requise\n".encode(), "text/plain; charset=utf-8", auth_challenge=True)
        return False

    def same_origin(self) -> bool:
        """Protection CSRF : en-tête personnalisé obligatoire + Origin cohérent s'il est présent."""
        if self.headers.get("X-Requested-With") != "XtreamM3ULocal":
            self.json(403, {"error": "En-tête de requête manquant"})
            return False
        origin = self.headers.get("Origin")
        if origin:
            if origin == "null" or urlsplit(origin).netloc.lower() != (self.headers.get("Host") or "").lower():
                self.json(403, {"error": "Origine de la requête refusée"})
                return False
        return True

    # ---------------------------------------------------------------- GET
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self.check_auth():
            return
        parts = urlsplit(self.path)
        path = parts.path
        qs = parse_qs(parts.query)
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            forced = qs.get("ui", [""])[0]
            if name == "index.html" and (forced == "5" or self.wants_new_ui(forced)):
                name = "foyer.html" if forced == "5" or (forced != "2" and foyer.enabled()) else "nouvelle.html"
            try:
                return self.output(200, (STATIC_DIR / name).read_bytes(), ctype, cacheable=True)
            except OSError:
                return self.json(500, {"error": "Fichier d'interface manquant"})
        if path.startswith("/logo/") and logos.serve(self, path, head_only=self.command == "HEAD"):
            return
        if path == "/api/foyer":
            state = foyer.current()
            return self.json(200, {"enabled": state.get("enabled", False), "revision": state.get("revision", 0),
                                   "individual": state.get("individual", []),
                                   "labels": state.get("labels", {}), "routes": state.get("routes", {})})
        if path == "/api/status":
            return self.json(200, self.status(include_account=qs.get("account", [""])[0] == "1"))
        if path == "/api/playlists":
            try:
                return self.json(200, self.store.list())
            except RuntimeError:
                return self.json(500, {"error": "Sauvegarde illisible : vérifie /data/playlists.json"})
        kind = qs.get("kind", ["live"])[0]
        refresh = qs.get("refresh", [""])[0] == "1"
        profile = qs.get("profile", [""])[0]
        profile = profile if profile.isdigit() else ""
        if path in ("/api/catalog", "/api/catalog/export") and kind not in KINDS:
            return self.json(400, {"error": "kind doit valoir live, vod ou series"})
        if path == "/api/catalog/summary":
            return self.json(200, self.catalog_summary(refresh=refresh, profile=profile))
        if path == "/api/catalog/export":
            return self.export_catalog(refresh=refresh, kind=kind, profile=profile)
        if path == "/api/catalog/channels-export":
            fmt = qs.get("format", ["csv"])[0].strip().lower()
            export_kind = qs.get("kind", ["live"])[0].strip().lower()
            return self.export_all_channels(fmt=fmt, kind=export_kind, refresh=refresh)
        if path == "/api/catalog":
            try:
                items, categories = self.api.catalog(refresh=refresh, kind=kind)
            except UpstreamError as exc:
                return self.json(502, {"error": str(exc)})
            wanted = catalog_providers(self.api, qs.get("providers", [""])[0])
            raw, packed, etag = _cached_catalog_response(items, categories, self.api, kind, wanted)
            return self.send_cached(raw, packed, etag, "application/json; charset=utf-8", allow_304=not refresh)
        if path == "/api/streams":
            return self.json(200, self.streams_status(profile))
        if path == "/api/veille":
            watch = getattr(self.streams, "watch", None)
            if not watch:
                return self.json(200, {"available": False, "running": False})
            if qs.get("device"):
                try:
                    return self.json(200, {"channels": watch.search(qs["device"][0], qs.get("q", [""])[0][:80])})
                except Halt as exc:
                    return self.json(400, {"error": str(exc)})
                except Exception:
                    return self.json(503, {"error": "Playlist temporairement indisponible."})
            return self.json(200, watch.status(detail=True))
        if path == "/api/lecture":
            journal = getattr(self.streams, "journal", None)
            if profile not in {str(i) for i in getattr(self.api, "indices", [1])}:
                return self.json(400, {"error": "Abonnement inconnu"})
            if not journal:
                return self.json(200, {"available": False, "samples": [], "events": []})
            return self.json(200, journal.read(profile, detail=qs.get("detail") == ["1"]))
        if path == "/api/history":
            all_entries = self.streams.history() if self.streams is not None else []
            prov_param = qs.get("provider", [""])[0].strip()
            dev_param = qs.get("device", [""])[0].strip()
            sort_param = qs.get("sort", ["seconds"])[0].strip()
            # Rétrocompatibilité : sans ?provider=, ?profile= filtre cet abonnement ; ?provider=all affiche tout.
            active_prov = "" if prov_param == "all" else (prov_param if prov_param.isdigit() else (profile if not prov_param else ""))
            entries = all_entries
            if active_prov:
                entries = [e for e in entries if str(e.get("provider") or "1") == active_prov]
            if dev_param:
                entries = [e for e in entries if _history_device_key(e) == dev_param]
            provider_names = {s["id"]: s["name"] for s in sources(self.api, self.config)}
            return self.json(200, history_payload(
                entries, all_history=all_entries, provider_names=provider_names, sort=sort_param,
            ))
        if path == "/api/devices":
            return self.devices_status()
        if path == "/api/people":
            return self.people_status()
        dev_qr = DEVICE_QR_API.fullmatch(path)
        if dev_qr:
            return self.device_qr(dev_qr.group(1), qs)
        if path == "/api/providers":
            return self.json(200, self.providers_status())
        if path == "/api/settings":
            return self.json(200, self.settings_status())
        if path == "/api/backup":
            return self.backup()
        if path == "/api/backups":
            return self.backups_list()
        if path == "/api/security/blocked":
            return self.security_blocked()
        if path == "/api/audit":
            return self.audit_status()
        if path == "/api/epg":
            return self.epg_status(qs.get("slug", [""])[0] or None)
        creds = CREDENTIALS_API.fullmatch(path)
        if creds:
            return self.provider_credentials(int(creds.group(1)))
        if path == "/api/tunnel":
            return self.json(200, self.tunnel_status())
        if path == "/api/alerts":
            return self.json(200, self.alerts_status())
        if path == "/api/epg/suggest":
            return self.epg_suggest(qs.get("slug", [""])[0])
        if path == "/api/epg/groups":
            return self.epg_groups(qs.get("slug", [""])[0])
        if path == "/api/epg/search":
            return self.epg_search(qs.get("q", [""])[0])
        if path == "/api/covers":
            return self.playlist_covers()
        if path == "/api/now":
            return self.now_on_tv(qs)
        series_match = SERIES_API.fullmatch(path)
        if series_match and self.series is not None:
            episodes = self.series.episodes(series_match.group(1), refresh=refresh, timeout=30)
            if episodes is None:
                return self.json(502, {"error": "Épisodes indisponibles (get_series_info)"})
            return self.json(200, {"series_id": series_match.group(1), "episodes": episodes})
        return self.json(404, {"error": "Route introuvable"})

    def wants_new_ui(self, forced: str) -> bool:
        """Nouvelle interface par défaut ; l'ancienne se choisit dans les Réglages (cookie du navigateur).

        ``?ui=1`` / ``?ui=2`` ouvrent l'une ou l'autre sans changer ce choix."""
        if forced in ("1", "2"):
            return forced == "2"
        return not re.search(r"(?:^|;\s*)xtream-m3u-ui=1(?:;|$)", self.headers.get("Cookie") or "")

    # ------------------------------------------------------------ réglages
    def settings_status(self) -> dict:
        store = settings.current()
        values = store.get() if store is not None else {
            **settings.DEFAULTS, "cache_hours": 0, "nightly_probe": False, "logo_proxy": False,
        }
        ip, remote = access.client_address(self.client_address[0], self.headers, self.config.proxies(),
                                           settings.local_networks(self.config))
        tailscale = any(access._in(access._ip(ip), [n]) for n in settings.TAILSCALE)
        return {**values, "editable": store is not None, "client_ip": ip, "client_tailscale": tailscale,
                "remote_access": self.config.remote_access, "epg_env_sources": list(self.config.epg_extra_urls),
                "cache_seconds_env": self.config.cache_seconds}

    # ---------------------------------------------------------- abonnements
    def providers_editable(self) -> bool:
        from .providers import ApiHolder
        return isinstance(self.api, ApiHolder) and provider_store.current() is not None

    def _provider_max_connections(self, index: int) -> int:
        """Nombre de connexions simultanées autorisées pour l'abonnement ``index`` (0 si inconnu)."""
        if self.config.max_connections > 0:
            return self.config.max_connections
        apis = getattr(self.api, "apis", None)
        indices = getattr(self.api, "indices", None)
        target = dict(zip(indices, apis)).get(index) if apis and indices else (self.api if index == 1 else None)
        if target is not None:
            try:
                acct = target.account()
                val = int((acct or {}).get("max_connections") or 0)
                if val > 0:
                    return val
            except Exception:
                pass
            hint = target.max_connections_hint()
            if hint > 0:
                return hint
        return self.streams.limit(str(index)) if self.streams is not None else 0

    def providers_status(self) -> dict:
        """Abonnements : ceux de la configuration (lecture seule) puis ceux de l'interface (sans secret)."""
        from urllib.parse import urlsplit as _split
        config = self.config
        rows = [{"index": 1, "name": config.provider_name or "Fournisseur 1",
                 "host": _split(config.xtream_url).netloc, "source": "configuration"}]
        from .server import DEFAULT_USER_AGENT
        agents = dict(config.provider_user_agents)
        rows[0]["user_agent"] = "" if config.user_agent == DEFAULT_USER_AGENT else config.user_agent
        for offset, (name, url, _, _) in enumerate(config.extra_providers, start=2):
            rows.append({"index": offset, "name": name, "host": _split(url).netloc, "source": "configuration",
                         "user_agent": agents.get(offset) or rows[0]["user_agent"]})
        active = set(getattr(self.api, "indices", None) or [1])
        store = provider_store.current()
        try:
            stored = store.list() if store is not None else []
        except RuntimeError:
            stored = []
        for entry in stored:
            row = provider_store.public(entry)
            if entry["index"] not in active or any(r["index"] == entry["index"] for r in rows):
                row["error"] = "Numéro déjà pris par la configuration du conteneur : abonnement ignoré"
            rows.append(row)
        mixable = settings.mixable()
        aux = settings.aux_providers()
        res_map = settings.reservations()
        seats = settings.seats()
        for row in rows:
            idx = row["index"]
            row["mixable"] = mixable is None or str(idx) in mixable
            row["aux"] = str(idx) in aux and idx != 1
            row["max_connections"] = 0 if row.get("error") else self._provider_max_connections(idx)
            row["reservation"] = res_map.get(str(idx))
            row["seats"] = seats.get(str(idx), [])
        return {"editable": self.providers_editable(), "mix_editable": settings.current() is not None, "providers": rows}

    def reload_providers(self) -> None:
        """Applique tout de suite les abonnements enregistrés (sans redémarrer le conteneur)."""
        from .server import make_api
        self.api.swap(make_api(self.config, provider_store.current(), self.api, migrate=False))

    def test_provider(self, url: str, username: str, password: str,
                      user_agent: str = "") -> tuple[str | None, dict | None]:
        """Vérifie l'abonnement auprès du fournisseur ; retourne ``(erreur_ou_None, résumé_compte)``."""
        from dataclasses import replace
        from .server import XtreamAPI
        probe = XtreamAPI(replace(self.config, xtream_url=url, username=username, password=password, extra_providers=(),
                                  provider_user_agents=(), user_agent=user_agent or self.config.user_agent))
        account = probe.account()
        if not account:
            return "Connexion refusée : vérifie l'adresse et les identifiants (aucune réponse valide du fournisseur)", None
        if str(account.get("status") or "Active").lower() not in ("active", ""):
            return f"Abonnement « {account.get('status')} » chez le fournisseur", None
        return None, account

    def _check_seats(self, raw: object, max_connections: int = 0) -> list[dict]:
        """Connexions attribuées par personne : liste prête à enregistrer, ou ``ValueError`` avant toute écriture."""
        if raw in (None, []):
            return []
        if not isinstance(raw, list) or not all(isinstance(p, dict) and isinstance(p.get("devices"), list) for p in raw):
            raise ValueError("Répartition par personne invalide")
        known = {d["id"]: d["name"] for d in self.devices.list()} if self.devices is not None else {}
        people, used = [], {}
        for raw_person in raw:
            name = " ".join(str(raw_person.get("name") or "").split())[:40]
            if not name:
                raise ValueError("Écris le prénom de chaque personne")
            if name.casefold() in (p["name"].casefold() for p in people):
                raise ValueError(f"« {name} » est deux fois dans la liste")
            devices = [d for d in dict.fromkeys(map(str, raw_person["devices"])) if d in known]
            if not devices:
                raise ValueError(f"Choisis au moins un appareil pour {name}")
            for device in devices:
                if device in used:
                    raise ValueError(f"L'appareil « {known[device]} » est déjà à {used[device]}")
                used[device] = name
            people.append({"name": name, "devices": devices})
        if len(people) > max_connections:
            raise ValueError(f"Cet abonnement a {max_connections} connexion(s) : pas assez pour {len(people)} personnes"
                             if max_connections else "Nombre de connexions de l'abonnement inconnu : réessaie plus tard")
        return people

    def _apply_sharing(self, index: int, body: dict, people: list[dict] | None, max_connections: int = 0) -> None:
        """Répartition des connexions : par personne (``seats``) ou gardées pour un espace (``reservation``)."""
        if settings.current() is None:
            return
        if "reservation" in body and not people:
            self._apply_reservation(index, body.get("reservation"), max_connections)
            if settings.reservation_for(index):
                people = []      # l'une remplace l'autre
        if people is None:
            return
        settings.set_seats(index, people)
        if people:
            settings.set_reservation(index, None, 0)
            if len(people) < max_connections:
                settings.set_mixable(index, True)    # le reste dépanne les autres abonnements
            if self.streams is not None:
                self.streams.enforce_seats(str(index))

    def _apply_reservation(self, index: int, raw: object, max_connections: int = 0) -> None:
        """Enregistre la réservation de connexions d'un abonnement (Option B garantie souple)."""
        if settings.current() is None:
            return
        if raw is None or not isinstance(raw, dict):
            settings.set_reservation(index, None, 0)
            return
        try:
            count = int(raw.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            settings.set_reservation(index, None, 0)
            return
        prof = str(raw.get("profile") or "").strip()
        if not prof or prof == "self":
            prof = str(index)
        if not prof.isdigit() or int(prof) not in settings.INDICES:
            raise ValueError("Espace bénéficiaire de la réservation invalide")
        if max_connections > 0:
            count = min(count, max_connections)
        settings.set_reservation(index, prof, count)
        # S'il reste des connexions libres pour le secours, activer automatiquement le mélange.
        if max_connections > 0 and 0 < count < max_connections:
            settings.set_mixable(index, True)

    def provider_probe(self) -> None:
        """Teste un abonnement sans l'enregistrer et renvoie son nombre de connexions simultanées."""
        body = self.read_payload()
        if body is None:
            return
        from .server import normalize_xtream_url
        edit_idx = body.get("index")
        current = None
        if isinstance(edit_idx, (int, str)) and str(edit_idx).isdigit():
            store = provider_store.current()
            if store is not None:
                try:
                    current = next((p for p in store.list() if p["index"] == int(edit_idx)), None)
                except RuntimeError:
                    current = None
        try:
            raw_url = str(body.get("url") or "").strip()
            url = normalize_xtream_url(raw_url) if raw_url else (current or {}).get("url", "")
            username = str(body.get("username") or "").strip() or (current or {}).get("username", "")
            password = str(body.get("password") or "") or (current or {}).get("password", "")
            if not url or not username or not password:
                return self.json(400, {"error": "Adresse, utilisateur et mot de passe obligatoires"})
            agent = provider_store._clean(body["user_agent"], "User agent", required=False) \
                if "user_agent" in body else (current or {}).get("user_agent", "")
        except (provider_store.InvalidProvider, ValueError) as exc:
            return self.json(400, {"error": str(exc)})
        error, account = self.test_provider(url, username, password, agent)
        if error:
            return self.json(400, {"error": error})
        try:
            max_cons = int((account or {}).get("max_connections") or 0)
        except (TypeError, ValueError):
            max_cons = 0
        try:
            active_cons = int((account or {}).get("active_connections") or 0)
        except (TypeError, ValueError):
            active_cons = 0
        return self.json(200, {
            "ok": True,
            "status": (account or {}).get("status") or "Active",
            "max_connections": max_cons,
            "active_cons": active_cons,
            "exp_date": (account or {}).get("exp_date"),
        })

    def provider_credentials(self, index: int) -> None:
        """Utilisateur et mot de passe d'un abonnement, à la demande (bouton « Afficher »).

        Réseau local seulement (jamais par un accès distant, même avec mot de passe), en-tête de l'interface
        exigé, jamais mis en cache ni écrit dans le journal.
        """
        if not self.same_origin():
            return
        _, remote = access.client_address(self.client_address[0], self.headers, self.config.proxies(),
                                          settings.local_networks(self.config))
        if remote:
            return self.json(403, {"error": "Identifiants affichables seulement depuis le réseau local"})
        found = None
        if index == 1:
            found = (self.config.username, self.config.password)
        elif index - 2 < len(self.config.extra_providers):
            _, _, user, password = self.config.extra_providers[index - 2]
            found = (user, password)
        else:
            store = provider_store.current()
            try:
                entry = next((p for p in store.list() if p["index"] == index), None) if store else None
            except RuntimeError:
                entry = None
            if entry:
                found = (entry["username"], entry["password"])
        if found is None:
            return self.json(404, {"error": "Abonnement introuvable"})
        return self.json(200, {"index": index, "username": found[0], "password": found[1]})

    def provider_mix(self, index: int) -> None:
        """Rôle d'un abonnement (espace membre séparé ou complément/secours), mélange et réservation."""
        body = self.read_payload()
        if body is None:
            return
        if index not in (getattr(self.api, "indices", None) or [1]):
            return self.json(404, {"error": "Abonnement introuvable"})
        if settings.current() is None:
            return self.json(409, {"error": "Réglages non modifiables dans ce mode de démarrage"})
        try:
            max_c = self._provider_max_connections(index) if {"seats", "reservation"} & body.keys() else 0
            people = self._check_seats(body["seats"], max_c) if "seats" in body else None
            if "aux" in body:
                settings.set_aux(index, bool(body["aux"]))
            if "mixable" in body:
                settings.set_mixable(index, bool(body["mixable"]))
            self._apply_sharing(index, body, people, max_c)
        except ValueError as exc:
            return self.json(400, {"error": str(exc)})
        except OSError:
            return self.json(500, {"error": "Impossible d'enregistrer /data/settings.json"})
        self._auto_backup()
        mix_set = settings.mixable()
        aux_set = settings.aux_providers()
        return self.json(200, {
            "index": index,
            "mixable": mix_set is None or str(index) in mix_set,
            "aux": str(index) in aux_set and index != 1,
            "reservation": settings.reservations().get(str(index)),
            "seats": settings.seats_for(index),
        })

    def provider_write(self, method: str, index: int | None) -> None:
        if method != "DELETE":
            body = self.read_payload()
            if body is None:
                return
        elif not self.same_origin():
            return
        if not self.providers_editable():
            return self.json(409, {"error": "Abonnements non modifiables ici : redémarre le conteneur après avoir "
                                            "changé la configuration"})
        from .server import normalize_xtream_url
        store = provider_store.current()
        reserved = set(range(1, len(self.config.extra_providers) + 2))
        try:
            if method == "DELETE":
                if not store.delete(index):
                    return self.json(404, {"error": "Abonnement introuvable (ceux de la configuration ne se suppriment pas ici)"})
                if settings.current() is not None:
                    settings.set_mixable(index, False)   # numéro réutilisable : pas de réglage hérité
                    settings.set_aux(index, False)
                    settings.clear_reservations_for(index)
                    foyer.register(index, False)
                self.reload_providers()
                self._auto_backup()
                return self.json(200, {"deleted": True})
            current = next((p for p in store.list() if p["index"] == index), None) if index else None
            if method == "PUT" and current is None:
                return self.json(404, {"error": "Abonnement introuvable (ceux de la configuration se modifient dans le conteneur)"})
            raw_url = str(body.get("url") or "").strip()
            url = normalize_xtream_url(raw_url) if raw_url else (current or {}).get("url", "")
            username = str(body.get("username") or "").strip() or (current or {}).get("username", "")
            password = str(body.get("password") or "") or (current or {}).get("password", "")
            if not url or not username or not password:
                return self.json(400, {"error": "Adresse, utilisateur et mot de passe obligatoires"})
            others = [(self.config.xtream_url, self.config.username)] + [(u, n) for _, u, n, _ in self.config.extra_providers]
            others += [(p["url"], p["username"]) for p in store.list() if p["index"] != index]
            if (url, username) in others:
                return self.json(400, {"error": "Cet abonnement est déjà configuré"})
            agent = provider_store._clean(body["user_agent"], "User agent", required=False) \
                if "user_agent" in body else (current or {}).get("user_agent", "")
            changed = current is None or (url, username, password) != (current["url"], current["username"], current["password"])
            probed_max = 0
            if changed or agent != (current or {}).get("user_agent", ""):
                error, account = self.test_provider(url, username, password, agent)
                if error:
                    return self.json(400, {"error": error})
                try:
                    probed_max = int((account or {}).get("max_connections") or 0)
                except (TypeError, ValueError):
                    probed_max = 0
            people = None
            if "seats" in body:
                people = self._check_seats(body["seats"], probed_max or (self._provider_max_connections(index) if index else 0))
            if method == "POST":
                entry = store.add(name=body.get("name"), url=url, username=username, password=password, reserved=reserved,
                                  user_agent=agent)
                if settings.current() is not None:
                    settings.set_mixable(entry["index"], bool(body.get("mixable")))
                    foyer.register(entry["index"], body.get("individual") is True and not body.get("mixable"))
                    if "aux" in body:
                        settings.set_aux(entry["index"], bool(body.get("aux")))
                    self._apply_sharing(entry["index"], body, people, probed_max)
            else:
                entry = store.update(index, name=body.get("name"), url=url, username=username,
                                     password=password if changed else "", user_agent=agent)
                if settings.current() is not None:
                    if "aux" in body:
                        settings.set_aux(index, bool(body.get("aux")))
                    if "mixable" in body:
                        settings.set_mixable(index, bool(body.get("mixable")))
                    self._apply_sharing(index, body, people, probed_max or self._provider_max_connections(index))
            self.reload_providers()
            self._auto_backup()
            pub = provider_store.public(entry)
            pub["aux"] = str(entry["index"]) in settings.aux_providers() and entry["index"] != 1
            pub["max_connections"] = probed_max or self._provider_max_connections(entry["index"])
            pub["reservation"] = settings.reservations().get(str(entry["index"]))
            pub["seats"] = settings.seats_for(entry["index"])
            return self.json(201 if method == "POST" else 200, pub)
        except (provider_store.InvalidProvider, ValueError) as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError:
            return self.json(500, {"error": "Impossible d'enregistrer /data/providers.json"})

    # ------------------------------------------------------------ appareils
    def devices_status(self) -> None:
        if self.devices is None:
            return self.json(200, {"require_token": False, "access_token_env": False, "devices": []})
        try:
            devices = self.devices.list()
            require = self.devices.require_token
        except RuntimeError:
            return self.json(500, {"error": "devices.json illisible : vérifie le dossier /data"})
        for device in devices:
            seen = self.devices.last_seen.get(device["id"])
            device["last_seen"] = int(seen) if seen else None
            device["last_ip"] = self.devices.last_ip.get(device["id"], "")
            device["schedule_blocked"] = is_schedule_blocked(device)
        return self.json(200, {"require_token": require, "access_token_env": bool(self.config.access_token),
                               "devices": devices})

    def device_write(self, method: str, device_id: str | None) -> None:
        if self.devices is None:
            return self.json(404, {"error": "Gestion des appareils indisponible"})
        if method == "DELETE":
            if not self.same_origin():
                return
            try:
                if self.devices.delete(device_id):
                    settings.forget_device(device_id)
                    self._auto_backup()
                    return self.json(200, {"deleted": True})
                return self.json(404, {"error": "Appareil introuvable"})
            except RuntimeError as exc:
                return self.json(500, {"error": str(exc)})
        body = self.read_payload()
        if body is None:
            return
        try:
            if device_id == "settings":
                self.devices.set_require_token(bool(body.get("require_token")))
                return self.devices_status()
            if method == "POST":
                person = str(body.get("person") or "")
                known = self._device_names()
                if person:
                    found = people.find(person)
                    if found is None:
                        return self.json(404, {"error": "Personne introuvable"})
                    # Un nouvel écran suit les mêmes règles que les autres écrans de cette personne.
                    others = [d for d in self.devices.list() if d["id"] in found["devices"]]
                    for key in ("quality_profile", "schedule_start", "schedule_end"):
                        if others:
                            body.setdefault(key, others[0].get(key, ""))
                created = self.devices.create(
                    body.get("name"), body.get("playlist", ""), body.get("username"),
                    body.get("priority", "normal"), body.get("ip", ""), body.get("links", "lan"),
                    body.get("profile", ""),
                    body.get("schedule_start", ""), body.get("schedule_end", ""),
                    body.get("quality_profile", ""),
                    body.get("max_connections", 0),
                )
                if person:
                    if others and all(d.get("paused") for d in others):
                        created = self.devices.update(created["id"], {"paused": True})
                    self._save_person(person, {"devices": [*found["devices"], created["id"]]},
                                      {**known, created["id"]: created["name"]})
                self._auto_backup()
                return self.json(201, created)
            updated = self._update_device(device_id, body)
            self._auto_backup()
            return self.json(200, updated)
        except KeyError:
            return self.json(404, {"error": "Appareil introuvable"})
        except InvalidDevice as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError as exc:
            return self.json(500, {"error": str(exc)})

    def _update_device(self, device_id: str, body: dict) -> dict:
        """Modifie un appareil et arrête aussitôt ses lectures si elles ne sont plus permises."""
        updated = self.devices.update(device_id, body)
        if self.streams is not None:
            if device_is_blocked(updated):
                self.streams.stop_device(device_id)
            elif int(updated.get("max_connections") or 0) > 0:
                self.streams.enforce_device_limit(device_id, int(updated["max_connections"]))
        return updated

    # ----------------------------------------------------------- personnes
    def _device_names(self) -> dict[str, str]:
        return {d["id"]: d["name"] for d in self.devices.list()} if self.devices is not None else {}

    def _provider_of_playlist(self, slug: str) -> str:
        saved = self.store.get(slug) if slug else None
        return str((saved or {}).get("provider") or "1")

    def _home_provider(self, device_ids: list[str]) -> str:
        """Abonnement d'une personne : celui de la playlist de son premier appareil."""
        devices = {d["id"]: d for d in self.devices.list()} if self.devices is not None else {}
        device = next((devices[i] for i in device_ids if i in devices), None)
        if device is None:
            return "1"
        return self._provider_of_playlist(device["playlist"]) if device.get("playlist") else str(device.get("profile") or "1")

    def people_status(self) -> None:
        """Personnes, leur abonnement, leur connexion réservée et leurs dernières lectures."""
        try:
            names = self._device_names()
        except RuntimeError:
            return self.json(500, {"error": "devices.json illisible : vérifie le dossier /data"})
        history = self.streams.history() if self.streams is not None else []
        rows, art = [], {}
        for person in people.listing():
            person["devices"] = [d for d in person["devices"] if d in names]
            person["provider"] = person["reserved"][0] if person["reserved"] else self._home_provider(person["devices"])
            person["recent"] = people.recent(history, {d: names[d] for d in person["devices"]})
            for entry in person["recent"]:
                key = (entry["kind"], entry["item_id"])
                if key not in art:
                    art[key] = self._stream_logo(*key)
                entry["logo"] = art[key]
            rows.append(person)
        return self.json(200, {"people": rows, "reservations": settings.reservations()})

    def _save_person(self, name: str, body: dict, known: dict[str, str]) -> dict:
        new_home = self._provider_of_playlist(str(body["playlist"])) if body.get("playlist") else ""
        person, _ = people.save(name, body, known=known, home=self._home_provider, new_home=new_home,
                                capacity=self._provider_max_connections)
        return person

    def person_write(self, method: str, name: str) -> None:
        """Crée, modifie ou oublie une personne. Les réglages communs vont à tous ses appareils."""
        if method == "DELETE":
            if not self.same_origin():
                return
            if not people.delete(name):
                return self.json(404, {"error": "Personne introuvable"})
            self._auto_backup()
            return self.json(200, {"deleted": True})
        body = self.read_payload()
        if body is None:
            return
        try:
            known = self._device_names()
            patch = {k: body[k] for k in people.DEVICE_KEYS if k in body}
            if patch:
                self.devices.check(patch)          # avant toute écriture : jamais de réglage à moitié appliqué
            person = self._save_person("" if method == "POST" else name, body, known)
            if patch:
                for device_id in person["devices"]:
                    self._update_device(device_id, patch)
            self._auto_backup()
            if self.streams is not None and ({"reserved", "devices", "playlist"} & body.keys()):
                for provider in settings.seats():
                    self.streams.enforce_seats(provider)
            return self.json(201 if method == "POST" else 200, person)
        except KeyError:
            return self.json(404, {"error": "Personne introuvable"})
        except (InvalidDevice, ValueError) as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError as exc:
            return self.json(500, {"error": str(exc)})
        except OSError:
            return self.json(500, {"error": "Impossible d'enregistrer /data/settings.json"})

    def device_qr(self, device_id: str, qs: dict) -> None:
        """Génère un QR code SVG local pour configurer rapidement un appareil (URL M3U ou serveur Xtream)."""
        if self.devices is None:
            return self.json(404, {"error": "Gestion des appareils indisponible"})
        try:
            dev = next((d for d in self.devices.list() if d["id"] == device_id), None)
        except RuntimeError:
            return self.json(500, {"error": "devices.json illisible"})
        if dev is None:
            return self.json(404, {"error": "Appareil introuvable"})
        raw_url = (qs.get("url") or [""])[0].strip()
        if not raw_url or not raw_url.startswith(("http://", "https://")) or len(raw_url) > 106:
            # Construire l'URL M3U ou serveur Xtream local si non fournie / trop longue pour le QR
            host = (self.headers.get("Host") or "127.0.0.1").split(":")[0]
            base = f"http://{host}:{self.config.port}"
            links = dev.get("links") or "lan"
            if isinstance(links, str) and links.startswith("https://"):
                base = links.rstrip("/")
            elif links == "external":
                t = tunnel.current()
                t_host = (t.status().get("hostname") if t is not None else "") or ""
                if t_host:
                    base = f"https://{t_host}"
            mode = (qs.get("mode") or ["m3u"])[0]
            if mode == "xtream":
                raw_url = base
            else:
                slug = dev.get("playlist") or ""
                path_part = f"/p/{slug}.m3u" if slug else "/playlist.m3u"
                raw_url = f"{base}{path_part}?token={dev['password']}"
        try:
            svg = qrcode_svg.qr_svg(raw_url)
        except ValueError:
            return self.json(400, {"error": "Adresse trop longue pour un QR code (106 caractères max)"})
        return self.json(200, {"url": raw_url, "qr_svg": svg, "device": dev["name"]})

    # -------------------------------------------------- sauvegarde et diagnostic
    def _backup_mgr(self) -> backups.BackupManager:
        mgr = backups.current()
        if mgr is not None and str(mgr.root.parent) == str(Path(self.config.data_dir)):
            return mgr
        return getattr(self, "backup_manager", None) or backups.BackupManager(self.config.data_dir)

    def _auto_backup(self, *, reason: str = "auto", min_interval: float = 3600.0) -> None:
        try:
            self._backup_mgr().create(self.store, self.devices, reason=reason, min_interval=min_interval)
        except Exception:
            pass

    def _copy_before(self) -> None:
        """Copie de l'état avant un changement (au plus une par heure)."""
        if self.headers.get("X-Requested-With") != "XtreamM3ULocal" or not CHANGE_API.fullmatch(urlsplit(self.path).path):
            return
        try:
            self._backup_mgr().before_change(self.store, self.devices)
        except Exception:
            LOG.warning("Copie avant changement impossible", exc_info=True)

    def _security_guards(self) -> list[access.FailureGuard]:
        guards = []
        for g in (access.current_guard(), getattr(self, "guard", None)):
            if g is not None and g not in guards:
                guards.append(g)
        return guards

    def security_blocked(self) -> None:
        seen: dict[str, int] = {}
        for g in self._security_guards():
            for row in g.blocked():
                ip = row["ip"]
                seen[ip] = max(seen.get(ip, 0), int(row["seconds"]))
        items = [{"ip": ip, "seconds": sec} for ip, sec in sorted(seen.items(), key=lambda kv: -kv[1])]
        return self.json(200, {"blocked": items})

    def security_unblock(self) -> None:
        body = self.read_payload()
        if body is None:
            return
        ip = str(body.get("ip") or "").strip() or None
        total = sum(g.unblock(ip) for g in self._security_guards())
        return self.json(200, {"unblocked": total, "blocked": [
            {"ip": k, "seconds": v} for k, v in sorted(
                {r["ip"]: r["seconds"] for g in self._security_guards() for r in g.blocked()}.items()
            )
        ]})

    def backups_list(self) -> None:
        return self.json(200, {"backups": self._backup_mgr().list(), "max_keep": backups.MAX_BACKUPS})

    def backups_create(self) -> None:
        if not self.same_origin():
            return
        meta = self._backup_mgr().create(self.store, self.devices, reason="manual", min_interval=0)
        if meta is None:
            return self.json(500, {"error": "Impossible de créer l'instantané dans /data/backups"})
        return self.json(201, {"created": meta, "backups": self._backup_mgr().list()})

    def backups_restore(self) -> None:
        return self._restore(local=True)

    def backups_delete(self, name: str) -> None:
        if not self.same_origin():
            return
        if self._backup_mgr().delete(name):
            return self.json(200, {"deleted": True, "backups": self._backup_mgr().list()})
        return self.json(404, {"error": "Instantané introuvable"})

    def audit_status(self) -> None:
        return self.json(200, {"report": nightly.read_audit(self.config.data_dir)})

    def audit_run(self) -> None:
        if not self.same_origin():
            return
        report = nightly.run_channel_audit(
            self.api, self.store, self.streams, self.config,
            max_channels=30, delay=0.5, alerts_mgr=alerts.current(), force=True,
        )
        return self.json(200, {"report": report})

    def backup(self) -> None:
        try:
            with self.store._lock:
                document = {"generator": f"Xtream M3U Local {__version__}", "format": 1,
                            "exported_at": int(time.time()), "playlists": self.store.list(),
                            "devices": self.devices.export() if self.devices is not None else None,
                            "sharing": restoration.sharing(self.config.data_dir)}
        except RuntimeError:
            return self.json(500, {"error": "Sauvegarde illisible dans /data"})
        data = json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Disposition", f'attachment; filename="xtream-m3u-local-sauvegarde-{stamp}.json"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def restore(self) -> None:
        return self._restore(local=False)

    def _restore(self, *, local: bool) -> None:
        body = self.read_payload()
        if body is None:
            return
        before = self._device_names() if body.get("dry_run") is not True else {}
        try:
            result = restoration.restore(self._backup_mgr(), self.store, self.devices, body, local=local)
        except restoration.RestoreConflict as exc:
            return self.json(409, {"error": str(exc)})
        except FileNotFoundError:
            return self.json(404, {"error": "Instantané introuvable"})
        except (ValueError, TypeError, OverflowError) as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError as exc:
            return self.json(500, {"error": str(exc)})
        except OSError:
            LOG.exception("Échec du stockage lors de la restauration")
            return self.json(500, {"error": "Échec de la restauration. Vérifie le stockage et le journal du serveur."})
        if body.get("dry_run") is not True:
            if local and body.get("exact") is True and self.providers_editable():
                self.reload_providers()
            self._apply_rights(before)
        return self.json(200, result)

    def _apply_rights(self, before: dict[str, str]) -> None:
        """Après une restauration, arrête les lectures qui ne sont plus permises."""
        if self.streams is None or self.devices is None:
            return
        now = {d["id"]: d for d in self.devices.list()}
        for device_id in {*before, *now}:
            if device_id not in now or device_is_blocked(now[device_id]):
                self.streams.stop_device(device_id)
        for provider in settings.seats():
            self.streams.enforce_seats(provider)

    def diagnostic(self) -> None:
        if not self.same_origin():
            return
        from .diagnostic import run
        started = time.time()
        profile = parse_qs(urlsplit(self.path).query).get("profile", [""])[0]
        results = run(self.api, self.epg, self.series, self.streams, self.store, self.config, self.devices,
                      profile=profile if profile.isdigit() else None)
        return self.json(200, {"started_at": int(started), "seconds": round(time.time() - started, 1),
                               "version": __version__, "results": results})

    def _stream_logo(self, kind: str, item_id: str) -> str:
        item = None if kind in ("movie", "series") else self.api.lookup("live", item_id)
        return best_logo(item, self.api.kind_state("live").categories or {}) if item else ""

    def streams_status(self, profile: str = "") -> dict:
        if self.streams is None:
            return {"limit": 0, "auto": False, "takeover": False, "streams": []}
        streams = self.streams.list()
        for s in streams:
            s["logo"] = self._stream_logo(s["kind"], s["item_id"])
        if profile:
            streams = [s for s in streams if str(s.get("provider")) == profile]
        # Garder le résultat à l'accueil si la TV se déconnecte entre deux actualisations.
        recent = []
        cutoff = time.time() - 600
        for event in self.streams.history()[:50]:
            p = event.get("playback")
            if not p or not (p.get("attempts") or p.get("reconnect") or event.get("switches")
                             or event.get("resumes") or p.get("reason") == "manual"):
                continue
            if profile and profile not in (str(event.get("profile")), str(event.get("provider"))):
                continue
            if event["started_at"] + event["seconds"] >= cutoff:
                recent.append({key: event.get(key) for key in ("profile", "provider", "device", "kind", "label",
                              "playback", "switches", "resumes", "started_at", "seconds")})
                if len(recent) >= 10:
                    break
        return {"limit": self.streams.limit(profile or "1"), "auto": self.config.max_connections < 0,
                "recent": recent,
                "watch": self.streams.watch.status() if getattr(self.streams, "watch", None) else None,
                "occupancy": self.streams.monitor.snapshot() if getattr(self.streams, "monitor", None) else {},
                "takeover": self.streams.takeover, "streams": streams,
                "reservation": settings.reservations().get(profile or "1"),
                "health_quarantined": self.streams.health.snapshot() if hasattr(self.streams, "health") else {}}

    def catalog_summary(self, *, refresh: bool, profile: str = "") -> dict:
        """Nombre d'éléments et de catégories par type (léger : ne renvoie pas les listes)."""
        multi = len(getattr(self.api, "apis", ())) > 1
        result: dict[str, object] = {}
        updated: dict[str, int | None] = {}
        for kind in KINDS:
            try:
                items, categories = self.api.catalog(refresh=refresh, kind=kind)
                st = self.api.kind_state(kind)
                if profile and multi:
                    item_count = sum(1 for i in items if self.api.provider_of(i["stream_id"]) == profile)
                    cat_count = sum(1 for cid in categories
                                    if cid == "none" or self.api.provider_of(cid) == profile)
                else:
                    item_count = len(items)
                    cat_count = len(categories)
                result[kind] = {"items": item_count, "categories": cat_count, "error": None}
                updated[kind] = int(st.updated_at) if st and st.updated_at else None
            except UpstreamError as exc:
                result[kind] = {"items": None, "categories": None, "error": str(exc)}
                updated[kind] = None
        result["updated_at"] = updated
        return result

    def export_catalog(self, *, refresh: bool, kind: str = "live", profile: str = "") -> None:
        """Copie de la structure d'origine (réponses brutes ``player_api.php``), identifiants masqués."""
        multi = len(getattr(self.api, "apis", ())) > 1
        target_api = self.api
        if profile and multi:
            by_index = dict(zip(getattr(self.api, "indices", ()), getattr(self.api, "apis", ())))
            target_api = by_index.get(int(profile), self.api)
        try:
            items, categories = target_api.catalog(refresh=refresh, kind=kind)
        except UpstreamError as exc:
            return self.json(502, {"error": str(exc)})
        st = target_api.kind_state(kind)
        categories_action, items_action = KINDS[kind][0], KINDS[kind][1]
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(st.updated_at or time.time()))
        document = {
            "generator": f"Xtream M3U Local {__version__}",
            "kind": kind,
            "exported_at": int(time.time()),
            "catalog_updated_at": int(st.updated_at) if st.updated_at else None,
            "note": f"Réponses brutes de player_api.php ({categories_action}, {items_action}), "
                    "dans l'ordre du fournisseur. Identifiants remplacés par ***.",
            "categories_error": st.categories_error,
            "counts": {"categories": len(st.raw_categories), "streams": len(st.raw_streams),
                       "valid_streams": len(items), "groups": len(categories)},
            categories_action: redact(st.raw_categories, self.config),
            # direct_source : URL directe du fournisseur, parfois avec d'autres identifiants → jamais exportée.
            items_action: redact_raw(redact(st.raw_streams, self.config)),
        }
        data = json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Disposition", f'attachment; filename="catalogue-xtream-{kind}-{stamp}.json"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def export_all_channels(self, *, fmt: str = "csv", kind: str = "live", refresh: bool = False) -> None:
        """Exporte tous les noms bruts de chaînes de tous les abonnements avec leur provenance (1, 2, 3…).

        Aucun identifiant, mot de passe ni URL fournisseur n'est inclus : sert aux rapprochements et regex.
        """
        import csv
        import io
        from .builder import clean_channel_name

        if fmt not in ("csv", "json", "txt"):
            return self.json(400, {"error": "format doit valoir csv, json ou txt"})
        kinds = ("live", "vod", "series") if kind == "all" else (kind,)
        if any(k not in KINDS for k in kinds):
            return self.json(400, {"error": "kind doit valoir live, vod, series ou all"})

        prov_names = {s["id"]: s["name"] for s in sources(self.api, self.config)}
        rows: list[dict] = []
        counts_by_provider: dict[str, int] = {}
        for k in kinds:
            try:
                items, categories = self.api.catalog(refresh=refresh, kind=k)
            except UpstreamError as exc:
                if len(kinds) == 1:
                    return self.json(502, {"error": str(exc)})
                continue
            for item in items:
                sid = str(item.get("stream_id") or "")
                pid = str(item.get("provider") or self.api.provider_of(sid) or "1")
                pname = prov_names.get(pid) or f"Abonnement {pid}"
                cat_id = str(item.get("category_id") or "")
                cat_name = categories.get(cat_id) or ("Sans catégorie" if cat_id == "none" else cat_id)
                raw_name = str(item.get("name") or "")
                rows.append({
                    "provider_index": int(pid) if pid.isdigit() else pid,
                    "provider_name": pname,
                    "kind": k,
                    "category": cat_name,
                    "name": raw_name,
                    "clean_name": clean_channel_name(raw_name) if k == "live" else raw_name,
                    "epg_id": str(item.get("epg_id") or ""),
                    "stream_id": sid,
                })
                counts_by_provider[pid] = counts_by_provider.get(pid, 0) + 1

        rows.sort(key=lambda r: (
            int(r["provider_index"]) if isinstance(r["provider_index"], int) else 99,
            r["kind"], r["category"].lower(), r["name"].lower(),
        ))
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time()))
        if fmt == "json":
            prov_summary = [
                {"index": int(pid) if pid.isdigit() else pid, "name": prov_names.get(pid) or f"Abonnement {pid}", "count": cnt}
                for pid, cnt in sorted(counts_by_provider.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 99)
            ]
            doc = {
                "generator": f"Xtream M3U Local {__version__}",
                "exported_at": int(time.time()),
                "kind": kind,
                "total": len(rows),
                "providers": prov_summary,
                "channels": rows,
            }
            data = json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")
            ctype = "application/json; charset=utf-8"
            ext = "json"
        elif fmt == "txt":
            lines = [
                f"# Xtream M3U Local {__version__} — Export brut multi-abonnements ({len(rows)} entrées)",
                "# Format : [Compte N - Nom] Catégorie :: Nom brut  (-> Nom nettoyé)",
            ]
            for r in rows:
                suffix = f"  (-> {r['clean_name']})" if r["clean_name"] and r["clean_name"] != r["name"] else ""
                lines.append(f"[{r['provider_index']} - {r['provider_name']}] {r['category']} :: {r['name']}{suffix}")
            data = ("\n".join(lines) + "\n").encode("utf-8")
            ctype = "text/plain; charset=utf-8"
            ext = "txt"
        else:
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["provider_index", "provider_name", "kind", "category", "name", "clean_name", "epg_id", "stream_id"])
            for r in rows:
                writer.writerow([r["provider_index"], r["provider_name"], r["kind"], r["category"],
                                 r["name"], r["clean_name"], r["epg_id"], r["stream_id"]])
            data = ("\ufeff" + buf.getvalue()).encode("utf-8")
            ctype = "text/csv; charset=utf-8"
            ext = "csv"

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Disposition", f'attachment; filename="chaines-tous-abonnements-{kind}-{stamp}.{ext}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def status(self, *, include_account: bool) -> dict:
        data = {
            "ok": True,
            "version": __version__,
            "playlist_port": self.config.port,
            "public_base_url": self.config.public_base_url,
            # Adresses publiques pour les appareils « externes » : tunnel Cloudflare, reverse proxy déclarés
            # (Système → Accès à distance), sinon PUBLIC_BASE_URL. La première sert par défaut.
            "public_addresses": public_addresses(self.config),
            "external_base": (public_addresses(self.config) or [{"url": ""}])[0]["url"],
            "epg_enabled": self.config.enable_epg,
            "token_required": bool(self.config.access_token) or bool(self.devices and self.devices.require_token),
            "web_auth": bool(self.config.web_password),
            "catalog_updated_at": int(self.api.updated_at) if self.api.updated_at else None,
            "catalog_error": self.api.last_error,
            "categories_error": self.api.categories_error,
            "runtime": httputil_runtime_metrics(self.config.data_dir),
            "data_file": str(self.store.path),
            "series_cache": self.series.stats() if self.series is not None else None,
            "epg_mode": self.config.epg_source,
            "logos": logos.current().status() if logos.current() else None,
            "profiles": profiles(self.api, self.config, self.store),
            "sources": sources(self.api, self.config),
        }
        # Le token des lecteurs n'est transmis que si l'interface est protégée par mot de passe.
        if self.config.access_token and self.config.web_password:
            data["access_token"] = self.config.access_token
        if include_account:
            data["account"] = self.api.account()
            providers = self.api.accounts()
            if len(providers) > 1:
                data["providers"] = providers
            data["seats"] = settings.seats()
            data["connections"] = {str(i): self._provider_max_connections(i)
                                   for i in getattr(self.api, "indices", None) or [1]}
        return data

    def playlist_preview(self) -> None:
        """Aperçu instantané d'une playlist (même avant enregistrement) : groupes et éléments dans l'ordre final."""
        body = self.read_payload()
        if body is None:
            return
        draft = dict(body)
        raw_slug = str(draft.get("slug") or "").strip()
        draft["slug"] = raw_slug if SLUG_RE.fullmatch(raw_slug) else "apercu"
        draft["name"] = str(draft.get("name") or "").strip()[:100] or "Aperçu"
        try:
            saved = validate_playlist(draft)
        except InvalidPlaylist as exc:
            return self.json(400, {"error": str(exc)})
        entries: list[tuple[dict, str]] = []
        groups: dict[str, str] = {}
        counts = {"live": 0, "vod": 0, "series": 0, "backups": 0}
        for kind in ("live", "vod", "series"):
            if not uses(saved, kind):
                continue
            try:
                selected, kind_groups = select_items(self.api, saved, kind)
            except UpstreamError as exc:
                return self.json(502, {"error": str(exc)})
            groups.update(kind_groups)
            counts[kind] = len(selected)
            if kind == "live":
                counts["backups"] = sum(1 for item, _ in selected if item.get("alternates"))
            entries.extend(selected)
        ordered = order_entries(add_favorites(entries, groups, saved), groups, saved.get("group_order"))
        custom_names = saved.get("group_names") or {}
        grouped: dict[str, dict] = {}
        query = normalize(str(body.get("preview_query") or ""))
        only_kind = body.get("preview_kind", "all")
        only_group = body.get("preview_group")
        # Compter avant la limite d'affichage, sans recompter les favoris.
        coverage = None
        focus = body.get("preview_coverage")
        if body.get("preview_sources") and saved.get("failover"):
            custom = any(gid.startswith(CUSTOM_PREFIX) for _, gid in entries)
            coverage = {"custom": custom, "total": 0, "missing": 0, "same": 0, "other": 0}
            health = getattr(self.streams, "health", None)
        offset = body.get("preview_offset", 0) if only_group is not None else 0
        if not isinstance(offset, int) or offset < 0 or only_kind not in ("all", "live", "vod", "series"):
            return self.json(400, {"error": "Filtre d’aperçu invalide"})
        total_emitted = 0
        for item, gid in ordered:
            kind = item.get("kind", "live")
            ui_kind = "vod" if kind == "movie" else ("series" if kind == "series" else "live")
            if coverage is not None:
                status = ""
                if ui_kind == "live" and gid != FAVORITES_GROUP and (not custom or gid.startswith(CUSTOM_PREFIX)):
                    main = self.api.provider_of(item.get("pinned_stream") or item["stream_id"])
                    alternatives = item.get("alternates") or ()
                    status = ("missing" if not alternatives else
                              "other" if any(self.api.provider_of(s) != main for s in alternatives) else "same")
                    coverage["total"] += 1
                    coverage[status] += 1
                if focus in ("missing", "same", "other") and status != focus:
                    continue
            if only_group is not None and gid != only_group:
                continue
            if only_kind != "all" and ui_kind != only_kind:
                continue
            group_name = custom_names.get(gid) or groups.get(gid) or ("Sans catégorie" if gid == "none" else "TV")
            if (query and query not in normalize(group_name)
                    and query not in normalize(f"{item.get('name', '')} {item.get('num') or ''}")):
                continue
            g = grouped.get(gid)
            if g is None:
                g = {
                    "id": gid,
                    "name": group_name,
                    "kind": "favorites" if gid == FAVORITES_GROUP else ui_kind,
                    "custom": gid.startswith(CUSTOM_PREFIX),
                    "total": 0,
                    "items": [],
                }
                grouped[gid] = g
            g["total"] += 1
            if g["total"] > offset and len(g["items"]) < 120 and total_emitted < 1500:
                row = {
                    "id": item["stream_id"],
                    "kind": ui_kind,
                    "name": item.get("name", ""),
                    "logo": display_logo(item),
                    "num": item.get("num", "") if ui_kind == "live" else "",
                }
                if ui_kind == "live":
                    if item.get("alternates"):
                        row["backups"] = len(item["alternates"])
                    if body.get("preview_sources") and saved.get("failover"):
                        primary = item.get("pinned_stream") or item["stream_id"]
                        ids = dict.fromkeys([primary, *(item.get("alternates") or [])])
                        row["sources"] = [
                            {"provider": self.api.provider_of(sid),
                             "name": (self.api.lookup("live", sid) or {}).get("name") or item["name"]}
                            for sid in ids
                        ]
                        if health:
                            row["cooldown"] = [health.quarantined_seconds(sid) for sid in ids]
                    if item.get("archive"):
                        row["archive"] = item["archive"]
                    if item.get("epg_id") or item.get("epg_prefer_external") or item.get("epg_manual"):
                        row["epg"] = True
                elif item.get("year"):
                    row["year"] = item["year"]
                g["items"].append(row)
                total_emitted += 1
        counts["groups"] = len(grouped)
        result = {"counts": counts, "groups": list(grouped.values()),
                  "matches": sum(g["total"] for g in grouped.values())}
        if coverage is not None:
            result["coverage"] = coverage
        if body.get("preview_live_ids"):
            # Chaînes du direct dans l'ordre affiché sur la TV, une seule fois chacune (numérotation).
            result["live_ids"] = list(dict.fromkeys(item["stream_id"] for item, gid in ordered
                                                    if item.get("kind", "live") == "live" and gid != FAVORITES_GROUP))
        return self.json(200, result)

    def group_channels(self) -> None:
        """Chaînes à ajouter à la playlist (même non enregistrée) pour compléter un de ses groupes perso."""
        body = self.read_payload()
        if body is None:
            return
        try:
            saved = validate_playlist({**body, "slug": "apercu", "name": "Aperçu"})
            return self.json(200, {"add": missing_group_channels(self.api, saved, str(body.get("group") or ""))})
        except InvalidPlaylist as exc:
            return self.json(400, {"error": str(exc)})
        except UpstreamError as exc:
            return self.json(502, {"error": str(exc)})

    # ----------------------------------------------------------- mutations
    def read_payload(self) -> dict | None:
        if not self.same_origin():
            return None
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            self.json(415, {"error": "Content-Type application/json attendu"})
            return None
        try:
            size = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            size = -1
        if not 0 <= size <= 4 * 1024 * 1024:
            self.json(413, {"error": "Corps JSON absent ou trop volumineux"})
            return None
        try:
            body = json.loads(self.rfile.read(size))
        except (UnicodeError, ValueError):
            self.json(400, {"error": "JSON invalide"})
            return None
        if not isinstance(body, dict):
            self.json(400, {"error": "Objet JSON attendu"})
            return None
        return body

    def do_POST(self) -> None:
        if not self.check_auth():
            return
        self._copy_before()
        path = urlsplit(self.path).path
        if path == "/api/veille":
            body = self.read_payload()
            if body is None:
                return
            watch = getattr(self.streams, "watch", None)
            if not watch:
                return self.json(503, {"error": "Surveillance indisponible."})
            try:
                if body.get("action") == "stop":
                    watch.interrupt("Arrêt demandé.")
                elif body.get("action") == "start":
                    watch.start(body.get("device"), body.get("sid"), body.get("minutes"))
                else:
                    return self.json(400, {"error": "Action inconnue."})
            except Halt as exc:
                return self.json(409, {"error": str(exc)})
            except Exception:
                return self.json(503, {"error": "Impossible de lancer la surveillance."})
            return self.json(200, watch.status(detail=True))
        if path == "/api/foyer":
            body = self.read_payload()
            if body is None:
                return
            try:
                ids = [row["id"] for row in sources(self.api, self.config)]
                self._backup_mgr().before_change(self.store, self.devices)
                result = foyer.write(body, self.devices, self.store, self.api, self.config, ids)
            except (InvalidDevice, ValueError) as exc:
                return self.json(400, {"error": str(exc)})
            except Exception:
                return self.json(500, {"error": "Vérification ou enregistrement impossible. Vérifie le catalogue et les sauvegardes."})
            return self.json(200, result)
        if path == "/api/epg/refresh":
            return self.refresh_epg()
        if path == "/api/playlists/preview":
            return self.playlist_preview()
        if path == "/api/playlists/group-channels":
            return self.group_channels()
        if path == "/api/devices":
            return self.device_write("POST", None)
        if path == "/api/people":
            return self.person_write("POST", "")
        if path == "/api/providers/probe":
            return self.provider_probe()
        if path == "/api/providers":
            return self.provider_write("POST", None)
        if path == "/api/restore":
            return self.restore()
        if path == "/api/security/unblock":
            return self.security_unblock()
        if path == "/api/backups":
            return self.backups_create()
        if path == "/api/backups/restore":
            return self.backups_restore()
        if path == "/api/audit/run":
            return self.audit_run()
        if path == "/api/diagnostic":
            return self.diagnostic()
        if path.startswith("/api/tunnel/"):
            return self.tunnel_action(path.rsplit("/", 1)[-1])
        if path.startswith("/api/alerts/"):
            return self.alerts_action(path.rsplit("/", 1)[-1])
        if path == "/api/channels/probe":
            return self.probe_channels()
        if path == "/api/streams/health/reset":
            body = self.read_payload()
            if body is None:
                return
            if self.streams is not None and hasattr(self.streams, "health"):
                sid = str(body.get("stream_id") or "").strip() or None
                self.streams.health.reset(sid)
            return self.json(200, {"reset": True, "health_quarantined": (
                self.streams.health.snapshot() if self.streams is not None and hasattr(self.streams, "health") else {}
            )})
        if path == "/api/history/clear":
            if not self.same_origin():
                return
            q = parse_qs(urlsplit(self.path).query)
            prov_param = q.get("provider", [""])[0].strip()
            prof_param = q.get("profile", [""])[0].strip()
            dev_param = q.get("device", [""])[0].strip()
            target_prov = None if prov_param == "all" else (
                prov_param if prov_param.isdigit() else (prof_param if prof_param.isdigit() else None)
            )
            if self.streams is not None:
                self.streams.clear_history(target_prov, device=dev_param or None)
            return self.json(200, {"cleared": True})
        stop = STREAM_STOP_API.fullmatch(path)
        if stop:
            if not self.same_origin():
                return
            cooldown = parse_qs(urlsplit(self.path).query).get("cooldown", ["1"])[0] != "0"
            if self.streams is None or not self.streams.stop(int(stop.group(1)), cooldown=cooldown):
                return self.json(404, {"error": "Lecture introuvable (déjà terminée ?)"})
            return self.json(200, {"stopped": True})
        switch = STREAM_SWITCH_API.fullmatch(path)
        if switch:
            if not self.same_origin():
                return
            info = self.streams.force_switch(int(switch.group(1))) if self.streams is not None else None
            if info is None:
                return self.json(404, {"error": "Lecture introuvable (déjà terminée ?)"})
            return self.json(200, {
                "switched": True,
                **info,
                "health_quarantined": self.streams.health.snapshot() if hasattr(self.streams, "health") else {},
            })
        if path != "/api/playlists":
            return self.json(404, {"error": "Route introuvable"})
        body = self.read_payload()
        if body is None:
            return
        try:
            saved = self.store.save(body)
            self._auto_backup()
            self.prefetch_series(saved)
            self.prefetch_epg(saved)
            return self.json(201, saved)
        except InvalidPlaylist as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError:
            return self.json(500, {"error": "Échec de l'écriture des playlists dans /data (droits du dossier ?)"})

    def do_PUT(self) -> None:
        if not self.check_auth():
            return
        self._copy_before()
        device = DEVICE_API.fullmatch(urlsplit(self.path).path)
        if device:
            return self.device_write("PUT", device.group(1))
        person = PERSON_API.fullmatch(urlsplit(self.path).path)
        if person:
            return self.person_write("PUT", unquote(person.group(1)))
        provider = PROVIDER_API.fullmatch(urlsplit(self.path).path)
        if provider:
            return self.provider_write("PUT", int(provider.group(1)))
        mix = MIX_API.fullmatch(urlsplit(self.path).path)
        if mix:
            return self.provider_mix(int(mix.group(1)))
        if urlsplit(self.path).path == "/api/settings":
            body = self.read_payload()
            if body is None:
                return
            store = settings.current()
            if store is None:
                return self.json(409, {"error": "Réglages non modifiables dans ce mode de démarrage"})
            try:
                store.update(body)
            except OSError:
                return self.json(500, {"error": "Impossible d'enregistrer /data/settings.json"})
            return self.json(200, self.settings_status())
        if urlsplit(self.path).path == "/api/alerts":
            return self.alerts_update()
        match = SLUG_API.fullmatch(urlsplit(self.path).path)
        if not match:
            return self.json(404, {"error": "Route introuvable"})
        body = self.read_payload()
        if body is None:
            return
        try:
            saved = self.store.save(body, update_slug=match.group(1))
            self._auto_backup()
            self.prefetch_series(saved)
            self.prefetch_epg(saved)
            return self.json(200, saved)
        except KeyError:
            return self.json(404, {"error": "Playlist introuvable"})
        except InvalidPlaylist as exc:
            return self.json(400, {"error": str(exc)})
        except RuntimeError:
            return self.json(500, {"error": "Échec de l'écriture des playlists dans /data (droits du dossier ?)"})

    def prefetch_series(self, saved: dict) -> None:
        """Après un enregistrement : charge en arrière-plan les épisodes des séries sélectionnées (borné)."""
        if self.series is None or not uses(saved, "series"):
            return

        def job() -> None:
            try:
                entries, _ = select_items(self.api, saved, "series")
            except UpstreamError:
                return
            # Borné pour éviter une rafale de milliers d'appels sur un gros catalogue (le reste passe par la nuit).
            ids = [item["stream_id"] for item, _ in entries][:200]
            count = self.series.prefetch(ids)
            if count:
                LOG.info("Playlist %s : préchargement des épisodes de %d série(s)", saved["slug"], count)

        threading.Thread(target=job, daemon=True).start()

    # ----------------------------------------------------------------- EPG
    def playlist_channels(self, saved: dict) -> list[dict]:
        return live_channels_in_order(self.api, saved)

    def epg_status(self, slug: str | None) -> None:
        if self.epg is None:
            return self.json(200, {"enabled": False})
        data = {
            "enabled": self.config.enable_epg,
            "mode": self.config.epg_source,
            "custom_source": bool(self.config.epg_url),
            "source": self.epg.status(),
            "playlist": None,
            "error": None,
        }
        if slug and self.config.enable_epg:
            if not SLUG_RE.fullmatch(slug):
                return self.json(400, {"error": "Playlist invalide"})
            try:
                saved = self.store.get(slug)
            except RuntimeError:
                return self.json(500, {"error": "Sauvegarde illisible"})
            if saved is None:
                return self.json(404, {"error": "Playlist introuvable"})
            try:
                # Budget nul : on mesure la couverture et on planifie les chaînes manquantes en arrière-plan.
                ordered = live_channels_in_order(self.api, saved, with_groups=True)
                _, stats = self.epg.playlist_guide(slug, [c for c, _ in ordered], budget=0)
                # Couverture de « Mes groupes » (TNT, Bouquet Canal+…) et des favoris, à part.
                missing = {m["stream_id"] for m in stats["missing"]}
                favorites = set(saved.get("favorites") or [])
                mine = {c["stream_id"] for c, group in ordered
                        if group.startswith(CUSTOM_PREFIX) or c["stream_id"] in favorites}
                stats["mine"] = {"channels": len(mine), "covered": len(mine - missing)}
                stats.pop("sources", None)   # détail par chaîne : /api/epg/groups
                data["playlist"] = stats
            except (UpstreamError, EpgUnavailable) as exc:
                data["error"] = str(exc)
            data["source"] = self.epg.status()
        return self.json(200, data)

    # ------------------------------------------------------- tunnel Cloudflare
    def tunnel_status(self) -> dict:
        current = tunnel.current()
        if current is None:
            return {"available": False, "managed": False}
        return {**current.status(), "managed": True, "port": self.config.port}

    def tunnel_action(self, action: str) -> None:
        """Connexion au compte Cloudflare, création / démarrage / arrêt / suppression du tunnel."""
        if action in ("setup",):
            body = self.read_payload()
            if body is None:
                return
        elif not self.same_origin():
            return
        current = tunnel.current()
        if current is None:
            return self.json(409, {"error": "Tunnel indisponible dans ce mode de démarrage"})
        try:
            if action == "login":
                url = current.login()
                return self.json(200, {**self.tunnel_status(), "login_url": url})
            if action == "setup":
                current.setup(body.get("hostname"))
            elif action == "start":
                current.start()
            elif action == "stop":
                current.stop()
            elif action == "remove":
                current.remove()
            elif action == "logout":
                current.logout()
            else:
                return self.json(404, {"error": "Action inconnue"})
        except tunnel.TunnelError as exc:
            return self.json(400, {"error": str(exc)})
        except OSError:
            return self.json(500, {"error": "Impossible d'écrire dans /data/cloudflared"})
        return self.json(200, self.tunnel_status())

    # ------------------------------------------------------- alertes Telegram
    def alerts_status(self) -> dict:
        mgr = alerts.current()
        if mgr is None:
            return {"available": False, "connected": False, "enabled": False,
                    "events": dict(alerts.DEFAULT_EVENTS), "pairing": None}
        return {"available": True, **mgr.status()}

    def alerts_action(self, action: str) -> None:
        if action in ("pair", "manual"):
            body = self.read_payload()
            if body is None:
                return
        elif not self.same_origin():
            return
        mgr = alerts.current()
        if mgr is None:
            return self.json(409, {"error": "Alertes Telegram indisponibles dans ce mode de démarrage"})
        try:
            if action == "pair":
                return self.json(200, {"available": True, **mgr.start_pairing(body.get("bot_token", ""))})
            if action == "cancel":
                return self.json(200, {"available": True, **mgr.cancel_pairing()})
            if action == "manual":
                return self.json(200, {"available": True, **mgr.connect_manual(
                    body.get("bot_token", ""), body.get("chat_id", ""))})
            if action == "test":
                return self.json(200, {"available": True, **mgr.send_test()})
            if action == "weekly":
                return self.json(200, {"available": True, **mgr.send_weekly_summary(self.api, self.streams)})
            if action == "disconnect":
                return self.json(200, {"available": True, **mgr.disconnect()})
            return self.json(404, {"error": "Action inconnue"})
        except alerts.AlertError as exc:
            return self.json(400, {"error": str(exc)})
        except OSError:
            return self.json(500, {"error": "Impossible d'enregistrer /data/alerts.json"})

    def probe_channels(self) -> None:
        """Teste séquentiellement jusqu'à 6 versions d'une chaîne (statut HTTP, latence, quarantaine)."""
        from urllib.error import HTTPError, URLError
        from urllib.request import Request, urlopen

        body = self.read_payload()
        if body is None:
            return
        raw_ids = body.get("stream_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return self.json(400, {"error": "Liste de stream_ids attendue"})
        ids = []
        for raw in raw_ids:
            sid = str(raw).strip()
            if sid.isdigit() and len(sid) <= 15 and sid not in ids:
                ids.append(sid)
            if len(ids) >= 6:
                break
        if not ids:
            return self.json(400, {"error": "Aucun identifiant de chaîne valide"})

        prov_names = {s["id"]: s["name"] for s in sources(self.api, self.config)}
        health = getattr(self.streams, "health", None)
        lookup = getattr(self.api, "lookup", None)
        results = []
        for sid in ids:
            item = lookup("live", sid) if lookup else None
            pid = self.api.provider_of(sid)
            try:
                url = self.api.direct_stream(sid)
            except ValueError:
                results.append({
                    "stream_id": sid,
                    "name": (item or {}).get("name") or f"Flux #{sid}",
                    "provider": pid,
                    "provider_name": prov_names.get(pid) or f"Abonnement {pid}",
                    "ok": False, "status": 0, "latency_ms": 0,
                    "error": "Abonnement introuvable",
                    "quarantined_for": health.quarantined_seconds(sid) if health is not None else 0,
                })
                continue
            limit = self.streams.limit(pid) if self.streams is not None else 0
            if limit and self.streams.count(pid) >= limit:
                # Toutes les connexions de cet abonnement sont prises : un test en ouvrirait une de trop
                # (le fournisseur couperait la TV en cours ou bloquerait l'abonnement).
                results.append({
                    "stream_id": sid, "name": (item or {}).get("name") or f"Flux #{sid}",
                    "provider": pid, "provider_name": prov_names.get(pid) or f"Abonnement {pid}",
                    "ok": False, "status": 0, "latency_ms": 0, "skipped": True,
                    "error": "Non testée : l'abonnement est déjà utilisé par une lecture en cours",
                    "quarantined_for": health.quarantined_seconds(sid) if health is not None else 0,
                })
                continue
            ua = self.api.user_agent_for_url(url) if hasattr(self.api, "user_agent_for_url") else self.config.user_agent
            t0 = time.monotonic()
            ok, status, err = False, 0, ""
            try:
                req = Request(url, headers={"User-Agent": ua}, method="GET")
                with urlopen(req, timeout=4) as resp:
                    status = int(getattr(resp, "status", 200) or 200)
                    chunk = resp.read(512)
                    ok = 200 <= status < 300 and len(chunk) > 0
                    if not ok and 200 <= status < 300:
                        err = "Flux vide"
            except HTTPError as exc:
                status = int(exc.code)
                err = f"HTTP {status}"
            except (URLError, TimeoutError, OSError) as exc:
                err = "Injoignable / délai dépassé"
            latency_ms = int((time.monotonic() - t0) * 1000)
            results.append({
                "stream_id": sid,
                "name": (item or {}).get("name") or f"Flux #{sid}",
                "provider": pid,
                "provider_name": prov_names.get(pid) or f"Abonnement {pid}",
                "ok": ok,
                "status": status,
                "latency_ms": latency_ms,
                "error": err,
                "quarantined_for": health.quarantined_seconds(sid) if health is not None else 0,
            })
        return self.json(200, {"results": results})

    def alerts_update(self) -> None:
        body = self.read_payload()
        if body is None:
            return
        mgr = alerts.current()
        if mgr is None:
            return self.json(409, {"error": "Alertes Telegram indisponibles dans ce mode de démarrage"})
        try:
            state = mgr.update_options(
                enabled=body.get("enabled") if "enabled" in body else None,
                events=body.get("events") if "events" in body else None,
            )
            return self.json(200, {"available": True, **state})
        except OSError:
            return self.json(500, {"error": "Impossible d'enregistrer /data/alerts.json"})

    def epg_guides(self) -> list[tuple[str, str, object]]:
        """Guides disponibles : ``[(clé, libellé, EpgCache)]`` (fournisseurs, puis guides externes)."""
        guides = []
        if self.config.epg_source != "api":
            guides.append(("provider", "Guide du fournisseur", self.epg))
            for pid, pcache in sorted(getattr(self.epg, "provider_caches", {}).items(), key=lambda e: int(e[0])):
                label = getattr(pcache, "label", "") or f"abonnement {pid}"
                guides.append((f"provider:{pid}", f"Guide {label}", pcache))
        for n, extra in enumerate(self.epg.extras, start=1):
            host = urlsplit(getattr(extra, "label", "") or "").netloc or f"guide {n}"
            guides.append((f"external:{n}", f"Guide externe {n} ({host})", extra))
        return guides

    def epg_groups(self, slug: str) -> None:
        """Guide de chaque chaîne de « Mes groupes » : d'où il vient, rapprochement manuel possible."""
        if self.epg is None or not self.config.enable_epg:
            return self.json(409, {"error": "EPG désactivé (ENABLE_EPG=false)"})
        if not SLUG_RE.fullmatch(slug or ""):
            return self.json(400, {"error": "Playlist invalide"})
        try:
            saved = self.store.get(slug)
        except RuntimeError:
            return self.json(500, {"error": "Sauvegarde illisible"})
        if saved is None:
            return self.json(404, {"error": "Playlist introuvable"})
        try:
            ordered = live_channels_in_order(self.api, saved, with_groups=True)
            _, stats = self.epg.playlist_guide(slug, [c for c, _ in ordered], budget=0)
        except (UpstreamError, EpgUnavailable) as exc:
            return self.json(502, {"error": str(exc)})
        guides = {key: (label, cache) for key, label, cache in self.epg_guides()}
        names = {g["id"]: g.get("name") or g["id"] for g in saved.get("custom_groups") or []}
        manual = saved.get("item_xmltv") or {}
        rows = []
        for channel, group in ordered:
            if not group.startswith(CUSTOM_PREFIX):
                continue
            found = stats["sources"].get(channel["stream_id"], {"source": "none", "id": ""})
            label, cache = guides.get(found["source"], ("", None))
            xid = found["id"] or (channel.get("epg_id") or "").lower()
            rows.append({
                "stream_id": channel["stream_id"], "name": channel["name"],
                "group": names.get(group[len(CUSTOM_PREFIX):], group[len(CUSTOM_PREFIX):]),
                "source": found["source"], "source_label": label or {"api": "API du fournisseur",
                                                                     "none": "Aucun programme"}.get(found["source"], ""),
                "id": xid, "guide_name": (cache.labels().get(xid, "") if cache is not None and xid else ""),
                "manual": channel["stream_id"] in manual,
            })
        return self.json(200, {"external_guides": len(self.epg.extras), "channels": rows,
                               "group_epg_external": saved.get("group_epg_external", True)})

    def epg_search(self, query: str) -> None:
        """Chaînes des guides (fournisseur et externes) dont le nom contient ``q`` : choix manuel du guide."""
        from .builder import match_name
        from .epg import squash_name
        if self.epg is None or not self.config.enable_epg:
            return self.json(409, {"error": "EPG désactivé (ENABLE_EPG=false)"})
        wanted = squash_name(match_name(query or ""))
        if len(wanted) < 2:
            return self.json(400, {"error": "Tape au moins 2 lettres"})
        results = []
        for key, label, cache in self.epg_guides():
            try:
                labels, counts = cache.labels(), cache.index()
            except Exception:
                continue
            for cid, name in labels.items():
                if wanted in squash_name(match_name(name)) or wanted in cid:
                    results.append({"id": cid, "name": name, "source": key, "source_label": label,
                                    "programmes": counts.get(cid, 0)})
        results.sort(key=lambda r: (r["programmes"] == 0, len(r["name"]), r["name"].lower()))
        return self.json(200, {"results": results[:40]})

    def epg_suggest(self, slug: str) -> None:
        """Chaînes sans programme d'une playlist et identifiants XMLTV de noms proches (à valider dans l'éditeur)."""
        from .epg import suggest_guides
        if self.epg is None or not self.config.enable_epg:
            return self.json(409, {"error": "EPG désactivé (ENABLE_EPG=false)"})
        if not SLUG_RE.fullmatch(slug or ""):
            return self.json(400, {"error": "Playlist invalide"})
        try:
            saved = self.store.get(slug)
        except RuntimeError:
            return self.json(500, {"error": "Sauvegarde illisible"})
        if saved is None:
            return self.json(404, {"error": "Playlist introuvable"})
        try:
            ordered = live_channels_in_order(self.api, saved, with_groups=True)
            _, stats = self.epg.playlist_guide(slug, [c for c, _ in ordered], budget=0)
        except (UpstreamError, EpgUnavailable) as exc:
            return self.json(502, {"error": str(exc)})
        sources = [(label, cache) for _, label, cache in self.epg_guides()]
        suggestions = suggest_guides(sources, stats["missing"])
        return self.json(200, {"missing": len(stats["missing"]), "suggestions": suggestions})

    def playlist_covers(self) -> None:
        """Quelques logos par playlist, pour l'illustrer. Lit seulement les listes déjà en mémoire (aucun appel réseau)."""
        try:
            saved = self.store.list()
        except RuntimeError:
            return self.json(500, {"error": "Sauvegarde illisible"})
        state = self.api.kind_state("live")
        return self.json(200, {p["slug"]: cover_logos(p, state.items or [], state.by_id, state.categories or {}) for p in saved})

    def now_on_tv(self, qs: dict[str, list[str]]) -> None:
        """« En ce moment à la TV » : programme à l'instant ``at`` (défaut : maintenant) et suivant,
        pour les chaînes d'une playlist (favoris et « Mes groupes » d'abord) ; ``q`` : recherche (7 jours) ;
        ``airing=N`` : seulement les N premières chaînes dont le programme en cours est connu ;
        ``ids=1,2`` : seulement ces chaînes."""
        slug = qs.get("slug", [""])[0]
        if not SLUG_RE.fullmatch(slug or ""):
            return self.json(400, {"error": "Playlist invalide"})
        if self.epg is None or not self.config.enable_epg:
            return self.json(409, {"error": "EPG désactivé (ENABLE_EPG=false)"})
        try:
            saved = self.store.get(slug)
        except RuntimeError:
            return self.json(500, {"error": "Sauvegarde illisible"})
        if saved is None:
            return self.json(404, {"error": "Playlist introuvable"})
        now = int(time.time())
        try:
            at = int(qs.get("at", [""])[0] or now)
        except ValueError:
            at = now
        query = [t for t in normalize(qs.get("q", [""])[0]).split() if t][:6]
        try:
            ordered = live_channels_in_order(self.api, saved, with_groups=True)
            _, group_names = select_items(self.api, saved, "live")
            path, _ = self.epg.playlist_guide(slug, [c for c, _ in ordered], budget=0)
        except (UpstreamError, EpgUnavailable) as exc:
            return self.json(502, {"error": str(exc)})
        schedule = read_schedule(path)
        favorites = set(saved.get("favorites") or [])
        names = saved.get("group_names") or {}
        channels, results = [], []
        wanted = set(qs.get("ids", [""])[0].split(",")) - {""}
        for channel, group in ordered:
            if wanted and not wanted & {channel["stream_id"], *(channel.get("alternates") or [])}:
                continue
            programmes = (schedule.get(xml_channel_id(channel).lower())
                          or schedule.get(f"xtream-{channel['stream_id']}") or [])
            info = {"id": channel["stream_id"], "name": channel["name"], "logo": display_logo(channel),
                    "group": names.get(group) or group_names.get(group, ""), "num": channel.get("num", ""),
                    "mine": group.startswith(CUSTOM_PREFIX) or channel["stream_id"] in favorites}
            if channel.get("alternates"):
                # Versions de secours de la chaîne (doublons masqués), dans l'ordre d'essai de la bascule.
                if wanted:
                    info["ids"] = [channel["stream_id"], *channel["alternates"]]
                info["backups"] = [(self.api.lookup("live", sid) or {}).get("name") or sid for sid in channel["alternates"]]
            if query:
                for start, stop, title, desc in programmes:
                    if stop < at or start > at + 7 * 86400:
                        continue
                    text = normalize(f"{title} {desc}")
                    if all(term in text for term in query):
                        results.append({**info, "start": start, "stop": stop, "title": title, "desc": desc})
                continue
            current = next((p for p in programmes if p[0] <= at < p[1]), None)
            upcoming = next((p for p in programmes if p[0] > at), None)
            info["now"] = {"start": current[0], "stop": current[1], "title": current[2], "desc": current[3]} if current else None
            info["next"] = {"start": upcoming[0], "stop": upcoming[1], "title": upcoming[2]} if upcoming else None
            channels.append(info)
        if query:
            results.sort(key=lambda r: (r["start"], not r["mine"]))
            return self.json(200, {"at": at, "query": " ".join(query), "results": results[:200]})
        airing = qs.get("airing", [""])[0]
        if airing.isdigit():
            return self.json(200, {"at": at, "channels": [c for c in channels if c["now"]][:min(int(airing), 50)],
                                   "total": len(channels)})
        return self.json(200, {"at": at, "channels": channels[:500], "total": len(channels)})

    def refresh_epg(self) -> None:
        """Re-télécharge le guide XMLTV et force la relecture des programmes de la playlist (arrière-plan)."""
        body = self.read_payload()
        if body is None:
            return
        slug = body.get("slug")
        saved = None
        if slug is not None:
            if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
                return self.json(400, {"error": "Playlist invalide"})
            saved = self.store.get(slug)
            if saved is None:
                return self.json(404, {"error": "Playlist introuvable"})
        if self.epg is None or not self.config.enable_epg:
            return self.json(409, {"error": "EPG désactivé (ENABLE_EPG=false)"})

        def job() -> None:
            if self.config.epg_source != "api":
                try:
                    self.epg.ensure(refresh=True)
                except EpgUnavailable:
                    pass
                for pcache in getattr(self.epg, "provider_caches", {}).values():
                    try:
                        pcache.ensure(refresh=True)
                    except EpgUnavailable:
                        pass
            if saved is not None and self.epg.api_cache is not None:
                try:
                    ids = [c["stream_id"] for c in self.playlist_channels(saved)]
                except UpstreamError:
                    return
                self.epg.api_cache.prefetch(ids, force=True)

        threading.Thread(target=job, daemon=True).start()
        return self.json(202, {"started": True})

    def prefetch_epg(self, saved: dict) -> None:
        """Après un enregistrement : prépare le guide de la playlist (chaînes à compléter par l'API)."""
        if self.epg is None or not self.config.enable_epg or not uses(saved, "live"):
            return

        def job() -> None:
            try:
                self.epg.playlist_guide(saved["slug"], self.playlist_channels(saved), budget=0)
            except (UpstreamError, EpgUnavailable):
                pass

        threading.Thread(target=job, daemon=True).start()

    def do_DELETE(self) -> None:
        if not self.check_auth():
            return
        self._copy_before()
        path = urlsplit(self.path).path
        backup = BACKUP_API.fullmatch(path)
        if backup:
            return self.backups_delete(backup.group(1))
        device = DEVICE_API.fullmatch(path)
        if device:
            return self.device_write("DELETE", device.group(1))
        person = PERSON_API.fullmatch(path)
        if person:
            return self.person_write("DELETE", unquote(person.group(1)))
        provider = PROVIDER_API.fullmatch(path)
        if provider:
            return self.provider_write("DELETE", int(provider.group(1)))
        match = SLUG_API.fullmatch(path)
        if not match:
            return self.json(404, {"error": "Route introuvable"})
        if not self.same_origin():
            return
        try:
            self._auto_backup()
            if self.store.delete(match.group(1)):
                if self.epg is not None:
                    self.epg.forget(match.group(1))
                return self.json(200, {"deleted": True})
            return self.json(404, {"error": "Playlist introuvable"})
        except RuntimeError:
            return self.json(500, {"error": "Impossible de modifier /data"})


def public_addresses(config) -> list[dict]:
    """Adresses publiques du port des lecteurs : ``[{"url", "source"}]`` (tunnel, reverse proxy, PUBLIC_BASE_URL)."""
    result = []
    if tunnel.hostname():
        result.append({"url": f"https://{tunnel.hostname()}", "source": "tunnel"})
    for host in settings.public_hosts():
        if not any(r["url"] == f"https://{host}" for r in result):
            result.append({"url": f"https://{host}", "source": "proxy"})
    if not result and config.public_base_url:
        result.append({"url": config.public_base_url.rstrip("/"), "source": "config"})
    return result


def sources(api, config) -> list[dict]:
    """Tous les abonnements configurés : espaces membres et abonnements de complément/secours."""
    names = getattr(api, "names", None) or [config.provider_name or "Mon abonnement"]
    indices = getattr(api, "indices", None) or list(range(1, len(names) + 1))
    mixable = settings.mixable()
    aux = settings.aux_providers()
    return [{"id": str(i), "name": name,
             "mixable": mixable is None or str(i) in mixable,
             "aux": str(i) in aux and int(i) != 1}
            for i, name in zip(indices, names)]


def profiles(api, config, store: PlaylistStore | None = None) -> list[dict]:
    """Espaces membres : abonnements ayant leur propre espace (hors compléments/secours sans playlist propre)."""
    all_sources = sources(api, config)
    used: set[str] = set()
    if store is not None:
        try:
            used = {str(p.get("provider") or "1") for p in store.list()}
        except RuntimeError:
            used = set()
    return [s for s in all_sources if s["id"] == "1" or not s["aux"] or s["id"] in used]


def catalog_providers(api, raw: str) -> tuple[str, ...] | None:
    """Abonnements demandés par ``?providers=1,3`` ; ``None`` = catalogue complet (rien à filtrer)."""
    known = [str(i) for i in getattr(api, "indices", None) or ()]
    if len(known) < 2:
        return None
    asked = set(raw.split(","))
    wanted = tuple(i for i in known if i in asked)
    return wanted if wanted and len(wanted) < len(known) else None


def best_logo(item: dict, categories: dict[str, str]) -> str:
    """Logo d'un élément du catalogue pour l'interface : haute qualité si connu, sinon celui du fournisseur."""
    library = logos.current()
    key = library.match(item["name"], categories.get(item.get("category_id", ""), "")) if library else None
    return f"/logo/{key}.png" if key else display_logo(item)


def cover_logos(saved: dict, items: list[dict], by_id: dict[str, dict], names: dict[str, str], count: int = 5) -> list[str]:
    """Logos différents des premières chaînes d'une playlist : favoris, ajouts à l'unité, puis ses catégories."""
    own = saved.get("item_logos") or {}
    excluded = set(saved.get("excluded_stream_ids") or [])
    rules = [r for r in saved.get("rules") or [] if r["kind"] == "live"]
    categories = set(saved.get("category_ids") or []) | {cid for cid, name in names.items() if any(rule_matches(name, r) for r in rules)}
    chosen = (by_id.get(sid) for sid in [*(saved.get("favorites") or []), *(saved.get("included_stream_ids") or [])])
    result: list[str] = []
    candidates = itertools.chain(chosen, (c for c in items if categories and not categories.isdisjoint(c["category_ids"])))
    for item in itertools.islice(candidates, 400):  # au-delà, ce fournisseur n'a pas de logo : inutile de tout lire
        if item is None or item["stream_id"] in excluded:
            continue
        logo = own.get(item["stream_id"]) or (best_logo(item, names) if saved.get("hq_logos", True) else display_logo(item))
        if logo and logo not in result:
            result.append(logo)
            if len(result) == count:
                break
    return result


def catalog_payload(channels: list[dict], categories: dict[str, str], api: XtreamAPI | None = None,
                    kind: str = "live", providers: tuple[str, ...] | None = None, *, gentle: bool = False) -> dict:
    """Catalogue pour le navigateur : aucun identifiant fournisseur, toutes les catégories avec compteurs.

    Même structure pour le direct, les films et les séries (clé ``channels`` = éléments). ``providers`` limite
    la réponse à ces abonnements ; ``gentle`` cède régulièrement la main (préparation en arrière-plan).
    """
    st = api.kind_state(kind) if api else None
    multi = len(getattr(api, "apis", ())) > 1
    keep = set(providers) if providers and multi else None
    counts: Counter[str] = Counter()
    channel_list = []
    library = logos.current() if kind == "live" else None
    names: dict[tuple[str, str], tuple] = {}  # le même nom revient souvent d'un abonnement à l'autre
    for position, c in enumerate(channels):
        if gentle and position % 500 == 0:
            time.sleep(0.001)  # laisse passer les flux en cours de lecture
        profile = api.provider_of(c["stream_id"]) if multi else ""
        if keep is not None and profile not in keep:
            continue
        counts.update(c["category_ids"])
        entry = {
            "stream_id": c["stream_id"],
            "name": c["name"],
            "category_id": c["category_id"],
            "category_ids": c["category_ids"],
            "logo": c["logo"],
            "epg": bool(c["epg_id"]),
            "num": c["num"],
        }
        if multi:
            entry["profile"] = profile
        if kind == "live":
            label = (c["name"], categories.get(c["category_id"], ""))
            found = names.get(label)
            if found is None:
                found = names[label] = (regional_group_key(*label), library.match(*label) if library else None)
            regional, hq = found
            if regional[0]:
                entry["regional"] = regional
            if hq:
                entry["logo_hq"] = f"/logo/{hq}.png"
        for extra in ("ext", "year", "rating", "archive", "adult"):
            if c.get(extra):
                entry[extra] = c[extra]
        channel_list.append(entry)
    meta = st.category_meta if st else {}
    category_list = []
    for position, (cid, name) in enumerate(categories.items()):
        profile = (api.provider_of(cid) if cid != "none" else "1") if multi else ""
        if keep is not None and profile not in keep and not (cid == "none" and counts.get(cid)):
            continue
        info = meta.get(cid, {})
        entry = {"category_id": cid, "name": name, "count": counts.get(cid, 0),
                 "parent_id": info.get("parent_id", ""), "position": position,
                 "source": info.get("source", "provider")}
        if info.get("provider"):
            entry["provider"] = info["provider"]
        if multi:
            entry["profile"] = profile
        category_list.append(entry)
    return {
        "kind": kind,
        "categories": category_list,
        "channels": channel_list,
        "updated_at": int(st.updated_at) if st and st.updated_at else None,
        "categories_error": st.categories_error if st else None,
    }


# Cache mémoire par type et par abonnements demandés : évite de reconstruire et recompresser des dizaines
# de milliers d'entrées à chaque ouverture / F5 de l'interface. Seule la version compressée est gardée.
_CatalogKey = tuple[str, tuple[str, ...] | None]
_CATALOG_CACHE: OrderedDict[_CatalogKey, tuple[tuple, bytes | None, bytes | None, str]] = OrderedDict()
_CATALOG_CACHE_MAX = 24
_CATALOG_LOCKS: dict[str, threading.Lock] = {k: threading.Lock() for k in KINDS}


def _catalog_cache_signature(channels: list[dict], categories: dict[str, str],
                             api: XtreamAPI | None, kind: str) -> tuple:
    client = getattr(api, "_client", api)
    st = api.kind_state(kind) if api else None
    library = logos.current() if kind == "live" else None
    logos_sig = (
        (id(library), round(float(getattr(library, "_built_at", 0) or 0), 3),
         len(getattr(library, "_logos", ())))
        if library is not None else None
    )
    edge_ids = (channels[0]["stream_id"], channels[-1]["stream_id"]) if channels else None
    return (
        id(client),
        id(channels),
        id(categories),
        len(channels),
        len(categories),
        edge_ids,
        round(float(getattr(st, "updated_at", 0) or 0), 3),
        getattr(st, "load_seq", 0),
        getattr(st, "categories_error", None),
        len(getattr(api, "apis", ())),
        logos_sig,
    )


def _cached_catalog_response(channels: list[dict], categories: dict[str, str], api: XtreamAPI | None, kind: str,
                             providers: tuple[str, ...] | None = None, *,
                             gentle: bool = False) -> tuple[bytes | None, bytes | None, str]:
    """``(json_utf8, json_gzip, etag)`` mis en cache tant que le catalogue ne change pas (l'un des deux corps suffit)."""
    key = (kind, providers)
    sig = _catalog_cache_signature(channels, categories, api, kind)
    cached = _CATALOG_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1:]
    lock = _CATALOG_LOCKS.setdefault(kind, threading.Lock())
    with lock:
        cached = _CATALOG_CACHE.get(key)
        if cached is not None and cached[0] == sig:
            return cached[1:]
        raw = json.dumps(catalog_payload(channels, categories, api, kind, providers, gentle=gentle),
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        packed = gzip.compress(raw, compresslevel=6) if len(raw) >= MIN_GZIP_SIZE else None
        etag = etag_of(raw)
        for old in [k for k, v in _CATALOG_CACHE.items() if k[0] == kind and v[0] != sig]:
            _CATALOG_CACHE.pop(old, None)  # catalogue remplacé : les anciennes réponses ne serviront plus
        _CATALOG_CACHE[key] = (sig, None if packed else raw, packed, etag)
        while len(_CATALOG_CACHE) > _CATALOG_CACHE_MAX:
            _CATALOG_CACHE.popitem(last=False)
        return raw, packed, etag


def catalog_sets(api, config, store: PlaylistStore | None = None) -> list[tuple[str, ...] | None]:
    """Abonnements que l'interface demande ensemble : chaque espace seul, puis ses playlists « mélange »."""
    all_sources = sources(api, config)
    if len(all_sources) < 2:
        return [None]
    sets = [[p["id"]] for p in profiles(api, config, store)]
    mixable = [s["id"] for s in all_sources if s["mixable"]]
    try:
        playlists = store.list() if store is not None else []
    except RuntimeError:
        playlists = []
    sets += [[p.get("provider") or "1", *mixable] for p in playlists if p.get("mix") or not p.get("provider")]
    return list(dict.fromkeys(catalog_providers(api, ",".join(ids)) for ids in sets))


def prepare_catalogs(api, config, store: PlaylistStore | None = None) -> int:
    """Prépare d'avance le catalogue du direct demandé par l'interface ; retourne le nombre de réponses en mémoire.

    Ne sollicite jamais le fournisseur : seul un catalogue déjà chargé est préparé.
    """
    st = api.kind_state("live")
    if st.items is None:
        return 0
    wanted = catalog_sets(api, config, store)
    for providers in wanted:
        _cached_catalog_response(st.items, st.categories, api, "live", providers, gentle=True)
    return len(wanted)


def start_catalog_preparation(api, config, store: PlaylistStore, *, interval: float = 5.0,
                              stop: threading.Event | None = None, after=None) -> threading.Thread:
    """Garde le catalogue prêt : la première ouverture après un démarrage ou une mise à jour n'attend plus."""
    stop = stop or threading.Event()

    def loop() -> None:
        seen = None
        while not stop.wait(interval):
            try:
                st = api.kind_state("live")
                state = (id(st.items), st.updated_at) if st.items is not None else None
                if state is not None and state == seen:  # stable depuis un tour : les autres abonnements ont fini
                    prepare_catalogs(api, config, store)
                    if after is not None:
                        after()
                seen = state
            except Exception:  # préparation facultative : la page construira la réponse elle-même
                LOG.debug("Préparation du catalogue impossible", exc_info=True)

    worker = threading.Thread(target=loop, name="catalog-prepare", daemon=True)
    worker.start()
    return worker


def _history_device_key(entry: dict) -> str:
    dev = str(entry.get("device") or "").strip()
    if dev:
        return dev
    client = str(entry.get("client") or "").strip()
    return f"ip:{client}" if client else "unknown"


def _history_device_label(entry: dict) -> str:
    dev = str(entry.get("device") or "").strip()
    if dev:
        return dev
    client = str(entry.get("client") or "").strip()
    return f"Sans code ({client})" if client else "Appareil inconnu"


def history_payload(history: list[dict], *, days: int = 30, now: float | None = None,
                    all_history: list[dict] | None = None,
                    provider_names: dict[str, str] | None = None,
                    sort: str = "seconds") -> dict:
    """Historique des lectures : 100 dernières, classements (30 j) et répartitions par abonnement / personne.

    Les lectures de moins de 20 s (zapping) ne comptent pas dans le classement « Les plus regardées ».
    """
    now = now or time.time()
    names = provider_names or {}
    recent = [h for h in history if now - h.get("started_at", 0) <= days * 86400]
    scope = [h for h in (all_history if all_history is not None else history)
             if now - h.get("started_at", 0) <= days * 86400]

    def prov_label(pid: str) -> str:
        return names.get(pid) or f"Abonnement {pid}"

    # Répartitions globales (30 j) par abonnement et par personne / appareil
    prov_agg: dict[str, dict] = {}
    dev_agg: dict[str, dict] = {}
    for h in scope:
        pid = str(h.get("provider") or "1")
        secs = int(h.get("seconds", 0) or 0)
        sw = int(h.get("switches", 0) or 0)
        lbl = h.get("label") or h.get("item_id") or "?"
        started = int(h.get("started_at", 0) or 0)

        p = prov_agg.setdefault(pid, {
            "id": pid, "name": prov_label(pid), "sessions": 0, "stable_sessions": 0, "seconds": 0,
            "switches": 0, "last_at": 0, "_channels": {},
        })
        p["sessions"] += 1
        if sw == 0:
            p["stable_sessions"] += 1
        p["seconds"] += secs
        p["switches"] += sw
        p["last_at"] = max(p["last_at"], started)
        if secs >= 20:
            p["_channels"][lbl] = p["_channels"].get(lbl, 0) + secs

        dk = _history_device_key(h)
        d = dev_agg.setdefault(dk, {
            "id": dk, "label": _history_device_label(h), "sessions": 0, "seconds": 0,
            "switches": 0, "last_at": 0, "_providers": set(), "_channels": {},
        })
        d["sessions"] += 1
        d["seconds"] += secs
        d["switches"] += sw
        d["last_at"] = max(d["last_at"], started)
        d["_providers"].add(pid)
        if secs >= 20:
            d["_channels"][lbl] = d["_channels"].get(lbl, 0) + secs

    by_provider = []
    for row in sorted(prov_agg.values(), key=lambda r: (-r["seconds"], -r["sessions"], r["id"])):
        ch = row.pop("_channels")
        row["top_label"] = max(ch.items(), key=lambda kv: kv[1])[0] if ch else ""
        sess = max(1, row["sessions"])
        row["stability_pct"] = int(round(100 * row["stable_sessions"] / sess))
        hours = row["seconds"] / 3600.0
        row["switches_per_hour"] = round(row["switches"] / hours, 2) if hours >= 0.05 else float(row["switches"])
        by_provider.append(row)

    by_device = []
    for row in sorted(dev_agg.values(), key=lambda r: (-r["seconds"], -r["sessions"], r["label"].lower())):
        ch = row.pop("_channels")
        provs = sorted(row.pop("_providers"), key=lambda x: int(x) if x.isdigit() else 99)
        row["providers"] = [{"id": p, "name": prov_label(p)} for p in provs]
        row["top_label"] = max(ch.items(), key=lambda kv: kv[1])[0] if ch else ""
        by_device.append(row)

    top: dict[str, dict] = {}
    unstable: dict[str, dict] = {}
    for h in recent:
        label = h.get("label") or h.get("item_id") or "?"
        pid = str(h.get("provider") or "1")
        dlabel = _history_device_label(h)
        started = int(h.get("started_at", 0) or 0)
        if h.get("seconds", 0) >= 20:
            entry = top.setdefault(label, {
                "label": label, "kind": h.get("kind"), "count": 0, "seconds": 0,
                "last_at": 0, "_providers": set(), "_devices": set(),
            })
            entry["count"] += 1
            entry["seconds"] += h.get("seconds", 0)
            entry["last_at"] = max(entry["last_at"], started)
            entry["_providers"].add(pid)
            entry["_devices"].add(dlabel)
        if h.get("switches"):
            entry = unstable.setdefault(label, {
                "label": label, "count": 0, "switches": 0,
                "last_at": 0, "_providers": set(), "_devices": set(),
            })
            entry["count"] += 1
            entry["switches"] += h["switches"]
            entry["last_at"] = max(entry["last_at"], started)
            entry["_providers"].add(pid)
            entry["_devices"].add(dlabel)

    def _finalize(rows: list[dict]) -> list[dict]:
        out = []
        for r in rows:
            provs = sorted(r.pop("_providers"), key=lambda x: int(x) if x.isdigit() else 99)
            devs = sorted(r.pop("_devices"), key=str.lower)
            r["providers"] = [{"id": p, "name": prov_label(p)} for p in provs]
            r["devices"] = devs
            out.append(r)
        return out

    if sort == "count":
        top_key = lambda e: (-e["count"], -e["seconds"], e["label"])
    elif sort == "recent":
        top_key = lambda e: (-e["last_at"], -e["seconds"], e["label"])
    else:
        top_key = lambda e: (-e["seconds"], -e["count"], e["label"])

    enriched_entries = []
    for h in history[:100]:
        pid = str(h.get("provider") or "1")
        prof = str(h.get("profile") or pid)
        enriched_entries.append({
            **h,
            "provider": pid,
            "provider_name": prov_label(pid),
            "device_key": _history_device_key(h),
            "device_label": _history_device_label(h),
            "backup": bool(h.get("profile") and prof != pid),
        })

    return {
        "entries": enriched_entries,
        "top": _finalize(sorted(top.values(), key=top_key)[:15]),
        "unstable": _finalize(sorted(unstable.values(), key=lambda e: (-e["switches"], -e["last_at"], e["label"]))[:15]),
        "by_provider": by_provider,
        "by_device": by_device,
        "total": len(recent),
    }


def make_web_server(config: Config, api: XtreamAPI, store: PlaylistStore, *, host: str = "0.0.0.0",
                    port: int | None = None, epg: EpgCache | None = None,
                    series: SeriesCache | None = None, streams: StreamManager | None = None,
                    devices: DeviceStore | None = None) -> ThreadingHTTPServer:
    devices = devices if devices is not None else DeviceStore(config.data_dir)
    handler = type("ConfiguredWebHandler", (WebHandler,),
                   {"config": config, "api": api, "store": store, "epg": epg, "series": series,
                    "streams": streams, "devices": devices, "backup_manager": backups.BackupManager(config.data_dir),
                    "guard": access.FailureGuard()})
    server = ThreadingHTTPServer((host, config.web_port if port is None else port), handler)
    server.daemon_threads = True
    return server

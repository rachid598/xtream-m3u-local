"""Serveur Xtream Codes local (``player_api.php``) pour les lecteurs en mode « Xtream ».

Un appareil (voir :mod:`app.devices`) se connecte avec l'adresse ``http://IP:7777`` et ses
identifiants locaux. Il voit uniquement la sélection de sa playlist (ou tout le catalogue si
aucune playlist n'est associée), avec les noms, numéros et l'ordre personnalisés, dans les
rubriques natives du lecteur (Direct, Films, Séries, guide, replay). Les identifiants du
fournisseur restent sur le serveur : toutes les URL de lecture pointent vers ce serveur.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import zlib
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from .builder import CUSTOM_PREFIX, GROUP_PREFIX, display_logo, select_items
from .custom import UNCATEGORIZED
from .devices import order_by_quality_profile
from .providers import from_public, to_public

LOG = logging.getLogger("xtream-m3u-local.xtream")
EMPTY_AUTH = {"user_info": {"auth": 0, "status": "Disabled", "message": "Identifiants invalides"}}
EXPOSED_KINDS = ("live", "vod", "series")
VOD_INFO_TTL = 24 * 3600
SHORT_EPG_TTL = 5 * 60


def everything(profile: str = "") -> dict:
    """Playlist virtuelle « tout le catalogue » (appareil sans playlist associée)."""
    data = {"slug": "", "name": "Tout le catalogue",
            "rules": [{"kind": k, "match": "contains", "value": ""} for k in EXPOSED_KINDS],
            "group_order": [], "group_names": {}, "live_format": "ts", "catchup": True}
    if profile:
        data["provider"] = profile
    return data


# Copies d'une chaîne rangée dans plusieurs groupes : 2 000 000 000 – 2 099 999 999 (sous 2³¹, au-delà des
# identifiants courts des abonnements 2 à 9 qui s'arrêtent à 1 799 999 999).
VIRTUAL_BASE = 2_000_000_000
VIRTUAL_SPAN = 100_000_000


def public_category_id(group_key: str, kind: str) -> str:
    if group_key.startswith(CUSTOM_PREFIX):
        # Groupe personnalisé : identifiant numérique stable (les lecteurs attendent des nombres).
        return str(900_000_000 + zlib.crc32(group_key.encode()) % 99_000_000)
    cid = group_key[len(GROUP_PREFIX[kind]):]
    return "0" if cid == UNCATEGORIZED else cid


def as_int(value: str) -> int | str:
    return int(value) if str(value).isdigit() else value


class XtreamEmulator:
    def __init__(self, api, store, config, streams=None, redact=None):
        self._virtual: dict[int, str] = {}   # identifiant virtuel d'une copie → identifiant interne
        self.api = api
        self.store = store
        self.config = config
        self.streams = streams
        self._redact = redact or (lambda value: value)
        self._cache: dict[tuple, tuple] = {}
        self._computing = threading.Lock()
        self._renewing: set[tuple] = set()
        self._meta_lock = threading.Lock()
        self._vod_cache: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._epg_cache: OrderedDict[tuple[str, str, str], tuple[float, object]] = OrderedDict()
        data_dir = getattr(config, "data_dir", "") if config is not None else ""
        self._vod_dir = (Path(data_dir) / "cache" / "vod_info") if data_dir else None

    # ------------------------------------------------------------ sélection
    def saved_for(self, device: dict) -> dict:
        slug = device.get("playlist") or ""
        profile = str(device.get("profile") or "")
        if not slug:
            return everything(profile)
        try:
            saved = self.store.get(slug)
        except RuntimeError:
            saved = None
        if saved is None:
            LOG.warning("Appareil %s : playlist « %s » introuvable", device.get("username"), slug)
            return {"slug": slug, "name": slug, "provider": profile, "group_order": [], "group_names": {}}
        return saved

    def entries(self, device: dict, kind: str) -> tuple[list[tuple[dict, str]], dict[str, str], dict]:
        """Éléments d'un type pour cet appareil, ordonnés comme dans la playlist."""
        from .server import order_entries  # import local : évite une dépendance circulaire
        saved = self.saved_for(device)
        key, signature = self._cache_key(saved, kind)
        cached = self._cache.get(key)
        if cached is not None and cached[0] == self._catalog_key(kind) and cached[1] == signature:
            return cached[2]
        # Le résultat n'est réutilisé que pour le même catalogue chargé (même objet, pas seulement la même
        # date) et la même playlist : un abonnement ajouté ou modifié dans l'interface peut charger une copie
        # plus ancienne que celle du principal ; la date fusionnée ne change alors pas et une liste vide
        # calculée trop tôt resterait servie à l'appareil.
        with self._computing:                     # une seule fois, même si plusieurs TV demandent en même temps
            catalog = self._catalog_key(kind)
            cached = self._cache.get(key)
            if cached is not None and cached[0] == catalog and cached[1] == signature:
                return cached[2]
            selected, groups = select_items(self.api, saved, kind)
            ordered = order_entries(selected, groups, saved.get("group_order"))
            result = (ordered, groups, saved)
            index: dict[str, dict] = {}
            for item, _ in ordered:
                index.setdefault(item["stream_id"], item)
            if len(self._cache) > 200:
                self._cache.clear()
            self._cache[key] = (catalog, signature, result, index)
            return result

    def _catalog_key(self, kind: str) -> tuple:
        finder = getattr(self.api, "catalog_key", None)
        if finder is not None:
            return finder(kind)
        return (id(self.api), (id(self.api.kind_state(kind).items), 0))

    @staticmethod
    def _cache_key(saved: dict, kind: str) -> tuple[tuple, tuple]:
        from . import settings
        signature = (json.dumps(saved, sort_keys=True, default=str), settings.mix_signature())
        return (kind, saved.get("slug") or "", str(saved.get("provider") or "")), signature

    def playable(self, device: dict, kind: str) -> tuple[dict[str, dict], dict]:
        """``({identifiant: élément}, playlist)`` pour lancer une lecture, sans jamais attendre un recalcul.

        Après une mise à jour du catalogue, la liste précédente sert encore pendant que la nouvelle se prépare :
        le zapping n'attend plus. Une playlist modifiée ou un abonnement changé sont pris en compte tout de suite.
        """
        saved = self.saved_for(device)
        key, signature = self._cache_key(saved, kind)
        cached = self._cache.get(key)
        catalog = self._catalog_key(kind)
        if cached is None or cached[1] != signature or cached[0][0] != catalog[0]:
            self.entries(device, kind)
            return self._cache[key][3], saved
        if cached[0] != catalog:
            self._renew(device, kind, key)
        return cached[3], saved

    def _find(self, device: dict, kind: str, item_id: str) -> tuple[dict | None, dict]:
        index, saved = self.playable(device, kind)
        item = index.get(item_id)
        if item is None:                              # peut-être ajouté par la dernière mise à jour
            self.entries(device, kind)
            item = self.playable(device, kind)[0].get(item_id)
        return item, saved

    def _renew(self, device: dict, kind: str, key: tuple) -> None:
        with self._meta_lock:
            if key in self._renewing:
                return
            self._renewing.add(key)

        def job() -> None:
            try:
                self.entries(device, kind)
            except Exception:
                LOG.debug("Liste de l'appareil non recalculée", exc_info=True)
            finally:
                with self._meta_lock:
                    self._renewing.discard(key)

        threading.Thread(target=job, name=f"renew-{kind}", daemon=True).start()

    def prepare(self, devices: list[dict]) -> None:
        """Calcule d'avance la liste des chaînes de chaque appareil : le premier zapping n'attend pas."""
        for device in devices:
            try:
                self.entries(device, "live")
            except Exception:
                LOG.debug("Liste de l'appareil non préparée", exc_info=True)

    def allows(self, device: dict, kind: str, item_id: str) -> bool:
        try:
            return self._find(device, kind, item_id)[0] is not None
        except Exception:
            return False

    def allows_episode(self, device: dict, episode_id: str, series_cache) -> bool:
        """Un épisode est permis s'il appartient à une série de la playlist de l'appareil (épisodes connus)."""
        if series_cache is None:
            return False
        try:
            allowed = self.playable(device, "series")[0].keys()
        except Exception:
            return False
        if not allowed:
            return False
        if hasattr(series_cache, "owners_of") and (series_cache.owners_of(episode_id) & allowed):
            return True
        for sid in allowed:
            known = series_cache.known(sid, allow_stale=True) if hasattr(series_cache, "owners_of") else series_cache.known(sid)
            if any(str(ep.get("id")) == episode_id for ep in known or []):
                return True
        return False

    def alternates(self, device: dict, item_id: str) -> list[str]:
        """Versions de secours d'une chaîne si la playlist de l'appareil a la bascule automatique."""
        try:
            item, saved = self._find(device, "live", item_id)
        except Exception:
            return []
        if item is None or not saved.get("failover"):
            return []
        return list(item.get("alternates") or [])

    def stream_plan(self, device: dict, item_id: str, *, accept_pin: bool = False) -> tuple[list[str], bool]:
        """Ordre de lecture d'une chaîne (version épinglée en tête + secours) et option adaptive_failover."""
        missing = [] if device.get("playlist") or device.get("profile") else [item_id]
        try:
            item, saved = self._find(device, "live", item_id)
            if item is None and accept_pin:
                # L'export M3U peut porter l'identifiant épinglé. Une ancienne épingle ou
                # un simple secours n'autorise jamais la lecture par son propre identifiant.
                index, saved = self.playable(device, "live")
                item = next((index[sid] for sid, target in (saved.get("item_pinned") or {}).items()
                             if target == item_id and index.get(sid, {}).get("pinned_stream") == target), None)
        except Exception:
            return missing, False
        if item is None:
            return missing, False
        primary = item.get("pinned_stream") or item_id
        alts = list(item.get("alternates") or []) if saved.get("failover") else []
        ordered = list(dict.fromkeys([primary, *alts]))
        q_prof = str(device.get("quality_profile") or "").strip().lower()
        if q_prof and len(ordered) > 1 and not item.get("pinned_stream"):
            names = {sid: (self.api.lookup("live", sid) or {}).get("name", "") for sid in ordered}
            ordered = order_by_quality_profile(ordered, names, q_prof)
        from .foyer import filter_plan
        return filter_plan(device, ordered, saved, self.api, item), bool(saved.get("adaptive_failover"))

    def response_signature(self, device: dict, kind: str, *, base: str = "", api_epg_ids: bool = False) -> tuple:
        """Signature d'invalidation pour le cache RAM pré-compressé de ``player_api.php``."""
        from . import logos, settings
        saved = self.saved_for(device)
        st = self.api.kind_state(kind)
        library = logos.current() if kind == "live" else None
        logos_sig = (
            (id(library), round(float(getattr(library, "_built_at", 0) or 0), 3),
             len(getattr(library, "_logos", ())))
            if library is not None else None
        )
        return (
            id(st.items),
            getattr(st, "load_seq", 0),
            round(float(getattr(st, "updated_at", 0) or 0), 3),
            tuple(getattr(self.api, "indices", ()) or ()),
            settings.mix_signature(),
            tuple(sorted(settings.aux_providers() or ())),
            json.dumps(saved, sort_keys=True, default=str),
            base,
            bool(api_epg_ids),
            settings.logo_proxy(),
            logos_sig,
        )

    # --------------------------------------------------------------- réponses
    def categories(self, device: dict, kind: str) -> list[dict]:
        entries, groups, saved = self.entries(device, kind)
        names = saved.get("group_names") or {}
        seen: dict[str, dict] = {}
        for _, group in entries:
            if group not in seen:
                seen[group] = {"category_id": self.public(public_category_id(group, kind)),
                               "category_name": names.get(group) or groups.get(group) or "Sans catégorie",
                               "parent_id": 0}
        return list(seen.values())

    # ------------------------------------------------ identifiants courts
    def _multi(self) -> bool:
        return len(getattr(self.api, "apis", ()) or ()) > 1

    def public(self, item_id: object) -> str:
        """Identifiant donné au lecteur (court, entier 32 bits) ; inchangé avec un seul abonnement."""
        return to_public(item_id) if self._multi() else str(item_id)

    def internal(self, item_id: object, device: dict | None = None) -> str:
        """Identifiant reçu d'un lecteur → identifiant interne (accepte aussi l'identifiant interne).

        Copie d'une chaîne rangée dans plusieurs groupes : identifiant virtuel (voir :meth:`copy_id`),
        retrouvé dans le registre ; après un redémarrage, la liste de l'appareil le reconstruit.
        """
        text = str(item_id)
        if text.isdigit() and VIRTUAL_BASE <= int(text) < VIRTUAL_BASE + VIRTUAL_SPAN:
            found = self._virtual.get(int(text))
            if found is None and device is not None:
                for kind in ("live",):
                    self.items(device, kind)
                found = self._virtual.get(int(text))
            return found or text
        return from_public(item_id) if self._multi() else text

    def copy_id(self, internal_id: str, group: str) -> int:
        """Identifiant distinct pour la 2e, 3e… apparition d'une chaîne (option « plusieurs groupes ») : TiviMate
        et beaucoup de lecteurs Xtream ne gardent qu'une chaîne par identifiant, donc un seul groupe sinon.
        Stable (même chaîne + même groupe = même numéro), au-delà des identifiants courts, sous 2³¹."""
        number = VIRTUAL_BASE + zlib.crc32(f"{internal_id}|{group}".encode()) % VIRTUAL_SPAN
        self._virtual[number] = internal_id
        return number

    def public_series_info(self, data: object) -> object:
        """Fiche série relayée : identifiants d'épisodes courts."""
        if not self._multi() or not isinstance(data, dict):
            return data
        episodes = data.get("episodes")
        groups = episodes.values() if isinstance(episodes, dict) else episodes if isinstance(episodes, list) else []
        for group in groups:
            for ep in group if isinstance(group, list) else [group]:
                if isinstance(ep, dict) and ep.get("id") is not None:
                    ep["id"] = self.public(ep["id"])
        return data

    def public_vod_info(self, data: object) -> object:
        if self._multi() and isinstance(data, dict) and isinstance(data.get("movie_data"), dict):
            movie = data["movie_data"]
            if movie.get("stream_id") is not None:
                movie["stream_id"] = as_int(self.public(movie["stream_id"]))
        return data

    def raw(self, kind: str, item_id: str) -> dict:
        raw = self.api.kind_state(kind).raw_by_id.get(item_id)
        return dict(self._redact(raw)) if isinstance(raw, dict) else {}

    def items(self, device: dict, kind: str, category_id: str | None = None, *, api_epg_ids: bool = False,
              base: str = "") -> list[dict]:
        entries, _, _ = self.entries(device, kind)
        result = []
        seen: set[str] = set()
        for position, (item, group) in enumerate(entries, start=1):
            cid = self.public(public_category_id(group, kind))
            sid = as_int(self.public(item["stream_id"]))
            if item["stream_id"] in seen:
                sid = self.copy_id(item["stream_id"], group)   # même chaîne dans un autre groupe
            seen.add(item["stream_id"])
            if category_id not in (None, "", "*") and cid != category_id:
                continue
            num = int(item["num"]) if item.get("custom_num") else position
            if kind == "live":
                result.append({
                    "num": num, "name": item["name"], "stream_type": "live", "stream_id": sid,
                    "stream_icon": display_logo(item, base),
                    "epg_channel_id": item.get("epg_id") or (f"xtream-{item['stream_id']}" if api_epg_ids else ""),
                    "added": str(self.raw("live", item["stream_id"]).get("added") or "0"), "is_adult": 0,
                    "category_id": cid, "category_ids": [as_int(cid)], "custom_sid": "",
                    "tv_archive": 1 if item.get("archive") else 0, "direct_source": "",
                    "tv_archive_duration": item.get("archive", 0), "thumbnail": "",
                })
                continue
            entry = self.raw(kind, item["stream_id"])
            entry.update({"num": num, "name": item["name"], "category_id": cid, "category_ids": [as_int(cid)]})
            if kind == "vod":
                entry.update({"stream_type": "movie", "stream_id": sid,
                              "stream_icon": item.get("logo") or entry.get("stream_icon", ""),
                              "container_extension": item.get("ext", "mp4"), "direct_source": "", "custom_sid": ""})
            else:
                entry.update({"series_id": sid, "cover": item.get("logo") or entry.get("cover", "")})
            result.append(entry)
        return result

    def account(self, device: dict, host: str, port: str, scheme: str = "http") -> dict:
        # Profils : l'appareil voit l'abonnement de sa playlist (expiration, connexions), pas celui d'un autre.
        profile = str(self.saved_for(device).get("provider") or "1")
        # Numéro fixe de l'abonnement (1 à 9), même s'il y a des trous (abonnement supprimé dans l'interface).
        by_index = dict(zip(getattr(self.api, "indices", None) or [], getattr(self.api, "apis", None) or []))
        source = by_index.get(int(profile), self.api) if profile.isdigit() else self.api
        provider = source.account() or {}
        tz = source.provider_timezone()
        now = datetime.now(tz if tz is not None else timezone.utc)
        limit = self.streams.limit(profile) if self.streams is not None else 0
        active = self.streams.count(profile) if self.streams is not None else 0
        try:
            prov_cap = int(limit or provider.get("max_connections") or 1)
        except (TypeError, ValueError):
            prov_cap = 1
        dev_cap = int(device.get("max_connections") or 0)
        seats = self.streams.seats(profile) if self.streams is not None else None
        if seats and device.get("id") in seats[0]:
            prov_cap = 1    # une connexion attribuée à cette personne
        reported_cap = min(prov_cap, dev_cap) if dev_cap > 0 else prov_cap
        return {
            "user_info": {
                "username": device["username"], "password": device["password"],
                "message": "Xtream M3U Local", "auth": 1, "status": provider.get("status") or "Active",
                "exp_date": str(provider.get("exp_date") or ""), "is_trial": "0",
                "active_cons": str(active),
                "created_at": str(device.get("created_at") or ""),
                "max_connections": str(reported_cap),
                # L'application de lecture reste libre de demander explicitement .m3u8 ou .ts.
                "allowed_output_formats": ["ts", "m3u8"] if device.get("preferred_format") == "ts" else ["m3u8", "ts"],
            },
            "server_info": {
                # Derrière un reverse proxy HTTPS (PUBLIC_BASE_URL=https://…), les lecteurs doivent construire
                # des adresses https : sinon ils appellent http://domaine:80.
                "url": host, "port": port if scheme == "http" else "80",
                "https_port": port if scheme == "https" else "", "server_protocol": scheme, "rtmp_port": "",
                "timezone": getattr(tz, "key", "UTC"), "timestamp_now": int(time.time()),
                "time_now": now.strftime("%Y-%m-%d %H:%M:%S"), "process": True,
            },
        }

    def passthrough(self, action: str, **params: str):
        """Actions détaillées relayées au fournisseur (fiche film/série, guide court), sans identifiants."""
        return self._redact(self.api.raw_action(action, **params))

    def cached_vod_info(self, sid: str) -> object:
        """Fiche détaillée d'un film mise en cache local (RAM + disque 24 h, déjà expurgée des secrets)."""
        key = str(sid)
        now = time.time()
        with self._meta_lock:
            hit = self._vod_cache.get(key)
            if hit is not None and hit[0] > now:
                self._vod_cache.move_to_end(key)
                return hit[1]
        disk_path = None
        if self._vod_dir is not None:
            safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in key)[:64]
            disk_path = self._vod_dir / f"{safe}.json"
            try:
                st = disk_path.stat()
                if now - st.st_mtime < VOD_INFO_TTL:
                    data = json.loads(disk_path.read_text(encoding="utf-8"))
                    with self._meta_lock:
                        self._vod_cache[key] = (st.st_mtime + VOD_INFO_TTL, data)
                        self._vod_cache.move_to_end(key)
                        while len(self._vod_cache) > 1000:
                            self._vod_cache.popitem(last=False)
                    return data
            except (OSError, ValueError):
                pass
        data = self.public_vod_info(self.passthrough("get_vod_info", vod_id=key))
        with self._meta_lock:
            self._vod_cache[key] = (now + VOD_INFO_TTL, data)
            self._vod_cache.move_to_end(key)
            while len(self._vod_cache) > 1000:
                self._vod_cache.popitem(last=False)
        if disk_path is not None and isinstance(data, dict) and data:
            try:
                self._vod_dir.mkdir(parents=True, exist_ok=True)
                tmp = disk_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, disk_path)
            except OSError:
                pass
        return data

    def cached_short_epg(self, action: str, sid: str, limit: str = "") -> object:
        """Mini-EPG d'une chaîne mis en cache 5 min en RAM pour éviter de solliciter le fournisseur au zapping."""
        key = (action, str(sid), str(limit))
        now = time.monotonic()
        with self._meta_lock:
            hit = self._epg_cache.get(key)
            if hit is not None and hit[0] > now:
                self._epg_cache.move_to_end(key)
                return hit[1]
        params = {"stream_id": str(sid)}
        if limit:
            params["limit"] = str(limit)
        data = self.passthrough(action, **params)
        with self._meta_lock:
            self._epg_cache[key] = (now + SHORT_EPG_TTL, data)
            self._epg_cache.move_to_end(key)
            while len(self._epg_cache) > 500:
                self._epg_cache.popitem(last=False)
        return data

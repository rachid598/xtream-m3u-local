"""Mise à jour de nuit (``NIGHTLY_REFRESH``, 3 h–6 h par défaut, heure locale du conteneur).

En journée, les gros contenus (catalogues films et séries, épisodes des séries) sont servis depuis leur
copie en cache : aucune rafale de requêtes quand quelqu'un regarde la télé. La nuit, une fois par jour :

1. catalogues films et séries rafraîchis s'ils ont plus de 20 h ;
2. épisodes remis à jour, **un par un, très lentement** (une demande toutes les ``NIGHT_INTERVAL`` s), et
   seulement pour les séries déjà ouvertes (copie en cache périmée), les plus anciennes d'abord, au plus
   ``NIGHT_MAX`` par nuit. Les séries jamais ouvertes ne sont pas demandées en masse : elles le sont à leur
   ouverture. Au premier refus (429…) ou à la fin de la fenêtre, la passe s'arrête et reprend la nuit
   suivante. Retour réel : 30 587 séries planifiées d'un coup, 429 au bout de 8 s (compte à 1 connexion).
3. **nouvelles séries** (arrivées dans les playlists depuis la nuit précédente) : leurs épisodes sont
   téléchargés en premier, dans la même file lente. La liste des séries connues est gardée dans
   ``DATA_DIR/cache/series_known.json`` ; la première nuit l'enregistre seulement (rien n'est « nouveau »).
   Une nouvelle série non traitée (arrêt, refus) reste « nouvelle » pour la nuit suivante.

Les films n'ont rien de tel : leur liste complète arrive en une demande (catalogue rafraîchi la nuit).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

LOG = logging.getLogger("xtream-m3u-local.nightly")
CHECK_EVERY = 600       # vérification toutes les 10 minutes
CATALOG_MAX_AGE = 20 * 3600
NIGHT_INTERVAL = 5.0    # une demande d'épisodes toutes les 5 s la nuit (fournisseurs très sensibles)
NIGHT_MAX = 600         # séries remises à jour au plus par nuit (≈ 50 min)


def playlists_series_ids(api, store) -> list[str]:
    """Séries retenues par l'ensemble des playlists (dans l'ordre, sans doublon)."""
    from .builder import select_items
    from .custom import uses
    ids: list[str] = []
    try:
        playlists = store.list()
    except RuntimeError:
        return []
    for saved in playlists:
        if not uses(saved, "series"):
            continue
        try:
            entries, _ = select_items(api, saved, "series")
        except Exception:
            continue
        ids.extend(item["stream_id"] for item, _ in entries)
    return list(dict.fromkeys(ids))


AUDIT_MAX_CHANNELS = 60
AUDIT_DELAY = 1.5
_AUDIT_LOCK = threading.Lock()


def audit_path(data_dir: str) -> Path:
    return Path(data_dir) / "channel-audit.json"


def read_audit(data_dir: str) -> dict | None:
    try:
        data = json.loads(audit_path(data_dir).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _probe_stream(url: str, *, timeout: float = 6.0) -> tuple[bool, str]:
    """Vérifie brièvement qu'un flux répond (statut 200 et au moins un octet) puis ferme aussitôt."""
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; xtream-m3u-local)"})
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URL fournisseur configurée)
            chunk = resp.read(512)
            if not chunk:
                return False, "flux vide"
            return True, f"HTTP {resp.status}"
    except HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (URLError, TimeoutError, OSError):
        return False, "injoignable"


def run_channel_audit(api, store, streams, config, *, max_channels: int = AUDIT_MAX_CHANNELS,
                      delay: float = AUDIT_DELAY, sleep=time.sleep, alerts_mgr=None,
                      probe_fn=_probe_stream, force: bool = False) -> dict:
    """Audit doux des chaînes de tes groupes personnalisés : 1 flux à la fois, arrêt dès qu'une TV regarde."""
    from .builder import CUSTOM_PREFIX, select_items
    from .server import last_429

    if not _AUDIT_LOCK.acquire(blocking=False):
        return read_audit(config.data_dir) or {"running": True, "tested": 0, "ok": 0, "dead": []}
    try:
        started = int(time.time())
        if not force and last_429(api) and time.time() - last_429(api) < 3600:
            return {"checked_at": started, "tested": 0, "ok": 0, "dead": [], "stopped_reason": "pause 429 récente"}
        if streams is not None and streams.busy() > 0:
            return {"checked_at": started, "tested": 0, "ok": 0, "dead": [], "stopped_reason": "lecture en cours"}
        candidates: list[dict] = []
        seen_ids: set[str] = set()
        try:
            playlists = store.list() if store is not None else []
        except RuntimeError:
            playlists = []
        for saved in playlists:
            if not saved.get("custom_groups"):
                continue
            try:
                entries, groups = select_items(api, saved, "live")
            except Exception:
                continue
            for item, gkey in entries:
                if not str(gkey).startswith(CUSTOM_PREFIX):
                    continue
                sid = str(item.get("stream_id") or "")
                if not sid or sid in seen_ids:
                    continue
                seen_ids.add(sid)
                candidates.append({
                    "stream_id": sid,
                    "name": item.get("name") or f"Flux {sid}",
                    "group": groups.get(gkey, ""),
                    "playlist": saved.get("slug") or "",
                    "alternates": [str(a) for a in (item.get("alternates") or [])[:2]],
                })
                if len(candidates) >= max_channels:
                    break
            if len(candidates) >= max_channels:
                break

        tested, ok_count = 0, 0
        dead: list[dict] = []
        stopped_reason = ""
        lookup = getattr(api, "lookup", None)
        for idx, cand in enumerate(candidates):
            if streams is not None and streams.busy() > 0:
                stopped_reason = "interrompu : une lecture vient de démarrer"
                break
            if not force and last_429(api) and time.time() - last_429(api) < 3600:
                stopped_reason = "interrompu : limite fournisseur (429)"
                break
            sid = cand["stream_id"]
            try:
                url = api.direct_stream(sid)
            except Exception:
                continue
            ok, detail = probe_fn(url)
            tested += 1
            if ok:
                ok_count += 1
            else:
                entry = {
                    "stream_id": sid, "name": cand["name"], "group": cand["group"],
                    "playlist": cand["playlist"], "status": detail,
                    "backup_id": "", "backup_name": "",
                }
                for alt_id in cand["alternates"]:
                    if streams is not None and streams.busy() > 0:
                        break
                    try:
                        alt_ok, _ = probe_fn(api.direct_stream(alt_id))
                    except Exception:
                        alt_ok = False
                    if alt_ok:
                        alt_item = lookup("live", alt_id) if lookup is not None else None
                        entry["backup_id"] = alt_id
                        entry["backup_name"] = (alt_item.get("name") if isinstance(alt_item, dict) else "") or f"Version #{alt_id}"
                        break
                dead.append(entry)
            if idx + 1 < len(candidates) and delay > 0:
                sleep(delay)

        report = {
            "checked_at": started, "tested": tested, "ok": ok_count,
            "dead": dead, "stopped_reason": stopped_reason,
        }
        try:
            dest = audit_path(config.data_dir)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, dest)
        except OSError:
            pass
        if dead and alerts_mgr is not None:
            sample = ", ".join(d["name"] for d in dead[:5])
            extra = f" (+{len(dead) - 5})" if len(dead) > 5 else ""
            alerts_mgr.notify(
                "unstable", f"audit:{time.strftime('%Y-%m-%d')}",
                f"🩺 Contrôle des chaînes : {len(dead)}/{tested} chaîne(s) principale(s) indisponible(s) ({sample}{extra}).",
                cooldown=20 * 3600,
            )
        LOG.info("Contrôle des chaînes : %d/%d OK, %d indisponible(s)%s",
                 ok_count, tested, len(dead), f" ({stopped_reason})" if stopped_reason else "")
        return report
    finally:
        _AUDIT_LOCK.release()


def cleanup_disk_cache(data_dir: str | Path, *, store=None, max_vod_age_days: int = 14,
                       max_logo_mb: int = 80) -> dict:
    """Nettoyage doux du cache disque Unraid : vieilles fiches VOD, guides EPG orphelins, excédent de logos."""
    root = Path(data_dir)
    removed = {"vod_info": 0, "epg_orphans": 0, "logos": 0, "freed_bytes": 0}
    now = time.time()

    # 1) Fiches VOD périmées (> 14 jours)
    vod_dir = root / "cache" / "vod_info"
    if vod_dir.is_dir():
        cutoff = now - max(1, int(max_vod_age_days)) * 86400
        try:
            for p in vod_dir.iterdir():
                if not p.is_file():
                    continue
                try:
                    st = p.stat()
                    if st.st_mtime < cutoff:
                        p.unlink()
                        removed["vod_info"] += 1
                        removed["freed_bytes"] += st.st_size
                except OSError:
                    pass
        except OSError:
            pass

    # 2) Guides EPG filtrés de playlists supprimées (p-<slug>.xml / .xml.gz / .sig, hors _all)
    epg_dir = root / "epg"
    if store is not None and epg_dir.is_dir():
        try:
            valid_slugs = {str(p.get("slug") or "") for p in store.list() if isinstance(p, dict)} | {"_all"}
        except Exception:
            valid_slugs = None
        if valid_slugs is not None:
            try:
                for p in epg_dir.iterdir():
                    name = p.name
                    if not name.startswith("p-"):
                        continue
                    slug = name[2:]
                    for suffix in (".xml.gz", ".xml", ".sig"):
                        if slug.endswith(suffix):
                            slug = slug[:-len(suffix)]
                            break
                    else:
                        continue
                    if slug not in valid_slugs:
                        try:
                            sz = p.stat().st_size
                            p.unlink()
                            removed["epg_orphans"] += 1
                            removed["freed_bytes"] += sz
                        except OSError:
                            pass
            except OSError:
                pass

    # 3) Plafonnement du cache d'images de logos (éviction des plus anciens fichiers)
    logo_dir = root / "cache" / "logos" / "img"
    max_logo_bytes = max(1, int(max_logo_mb)) * 1024 * 1024
    if logo_dir.is_dir():
        files: list[tuple[float, int, Path]] = []
        total_logo = 0
        try:
            for p in logo_dir.iterdir():
                if not p.is_file():
                    continue
                try:
                    st = p.stat()
                    files.append((st.st_mtime, st.st_size, p))
                    total_logo += st.st_size
                except OSError:
                    pass
        except OSError:
            pass
        if total_logo > max_logo_bytes:
            files.sort(key=lambda item: item[0])  # plus anciens d'abord
            for _, sz, p in files:
                if total_logo <= max_logo_bytes:
                    break
                try:
                    p.unlink()
                    total_logo -= sz
                    removed["logos"] += 1
                    removed["freed_bytes"] += sz
                except OSError:
                    pass
    if removed["vod_info"] or removed["epg_orphans"] or removed["logos"]:
        LOG.info("Ménage cache disque : %d VOD, %d EPG orphelin(s), %d logo(s) supprimé(s) (%.1f Mo libérés)",
                 removed["vod_info"], removed["epg_orphans"], removed["logos"],
                 removed["freed_bytes"] / (1024 * 1024))
    return removed


def _maybe_weekly_cleanup(data_dir: str | Path, store) -> None:
    stamp = Path(data_dir) / "cache" / ".last_cleanup"
    now = time.time()
    try:
        if stamp.is_file() and now - stamp.stat().st_mtime < 7 * 86400:
            return
    except OSError:
        pass
    cleanup_disk_cache(data_dir, store=store)
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(int(now)), encoding="utf-8")
    except OSError:
        pass


def run_once(api, series, store, config, *, streams=None, alerts_mgr=None) -> dict:
    """Une passe de mise à jour (appelée la nuit). Retourne un petit bilan pour le journal."""
    from . import settings
    from .server import UpstreamError, last_429
    done: dict = {"catalogs": [], "series": 0}
    if last_429(api) and time.time() - last_429(api) < 3600:
        LOG.info("Mise à jour de nuit reportée : le fournisseur a limité les requêtes il y a moins d'une heure")
        return done
    for kind in ("vod", "series"):
        st = api.kind_state(kind)
        if st.items is not None and time.time() - float(st.updated_at or 0) < CATALOG_MAX_AGE:
            continue
        try:
            api.catalog(kind=kind, refresh=True)
            done["catalogs"].append(kind)
        except UpstreamError as exc:
            LOG.warning("Mise à jour de nuit du catalogue %s impossible : %s", kind, exc)
    LOG.info("Mise à jour de nuit : catalogues %s", ", ".join(done["catalogs"]) or "déjà récents")
    if series is not None:
        done["series"] = refresh_series(api, series, playlists_series_ids(api, store), config,
                                        known_path=Path(config.data_dir) / "cache" / "series_known.json")
    if settings.nightly_probe():
        done["audit"] = run_channel_audit(api, store, streams, config, alerts_mgr=alerts_mgr)
    _maybe_weekly_cleanup(config.data_dir, store)
    return done


def _read_known(path: Path | None) -> set[str] | None:
    if path is None:
        return None
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def _write_known(path: Path, ids: set[str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(ids)), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        LOG.warning("Liste des séries connues non enregistrée (%s)", path)


def refresh_series(api, series, ids: list[str], config, *, interval: float | None = None,
                   limit: int | None = None, sleep=time.sleep, known_path: Path | None = None) -> int:
    """Épisodes des nouvelles séries puis des séries en cache périmées, un par un ; arrêt au premier refus.

    Retourne le nombre de séries mises à jour.
    """
    from .server import in_nightly_window, last_429
    interval = NIGHT_INTERVAL if interval is None else interval
    limit = NIGHT_MAX if limit is None else limit
    now = time.time()
    stale, never = [], 0
    for sid in ids:
        at = series.fetched_at(sid)
        if at is None:
            never += 1
        elif now - at >= series.max_age:
            stale.append((at, sid))
    stale.sort()                                        # les plus anciennes d'abord
    known = _read_known(known_path)
    first_night = known_path is not None and known is None
    new = [] if known is None else [sid for sid in ids if sid not in known and series.fetched_at(sid) is None]
    todo = (new + [sid for _, sid in stale])[:limit]
    never -= len(new)
    LOG.info("Mise à jour de nuit des séries : %d nouvelle(s), %d copie(s) périmée(s), %d traitée(s) cette nuit, "
             "une toutes les %g s ; %d série(s) jamais ouvertes demandées seulement à leur ouverture%s",
             len(new), len(stale), len(todo), interval, never,
             " (première nuit : liste des séries enregistrée, les suivantes y seront comparées)" if first_night else "")
    done, stop = 0, ""
    fetched: set[str] = set()
    for index, sid in enumerate(todo):
        if not in_nightly_window(config):
            stop = "fin de la fenêtre de nuit"
            break
        if last_429(api) and time.time() - last_429(api) < 3600:
            stop = "le fournisseur limite les requêtes (429)"
            break
        if not series.refresh_now(sid):
            stop = "refus du fournisseur"
            break
        fetched.add(sid)
        done += 1
        if index + 1 < len(todo):
            sleep(interval)
    if known_path is not None:
        # Les nouvelles séries non traitées restent « nouvelles » pour la nuit suivante.
        _write_known(known_path, (set(ids) - set(new)) | (set(new) & fetched))
    LOG.info("Mise à jour de nuit des séries : %d/%d faite(s)%s", done, len(todo),
             f" ; arrêt : {stop}, reprise la nuit suivante" if stop else "")
    return done


def start(api, series, store, config, *, streams=None, alerts_mgr=None) -> threading.Thread | None:
    """Tâche de fond : une passe par nuit, pendant la fenêtre ``NIGHTLY_REFRESH``."""
    if not config.nightly_refresh:
        return None
    from .server import in_nightly_window

    def loop() -> None:
        last_day = None
        while True:
            time.sleep(CHECK_EVERY)
            today = time.strftime("%Y-%m-%d")
            if today != last_day and in_nightly_window(config):
                last_day = today
                try:
                    run_once(api, series, store, config, streams=streams, alerts_mgr=alerts_mgr)
                except Exception:  # la tâche de nuit ne doit jamais s'arrêter
                    LOG.exception("Mise à jour de nuit interrompue")

    thread = threading.Thread(target=loop, name="nightly", daemon=True)
    thread.start()
    return thread

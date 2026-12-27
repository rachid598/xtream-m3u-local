"""Vue foyer facultative. L'appartenance visuelle ne déplace aucune réservation."""
from __future__ import annotations

import threading
from . import settings
from .builder import playlist_providers
from .providers import decode

_LOCK = threading.RLock()


def current():
    store = settings.current()
    return (store.get().get("foyer") or {}) if store else {}


def enabled():
    return current().get("enabled") is True


def individual(saved):
    """Source activée TV par TV, jamais ajoutée au catalogue partagé."""
    if not (saved.get("mix") and saved.get("failover") and saved.get("dedupe")
            and saved.get("failover_any_category")):
        return set()
    return set(map(str, current().get("individual", [])))


def register(index, allow):
    """Un numéro réutilisé ne doit jamais hériter des choix de l'ancien compte."""
    with _LOCK:
        data = current()
        if not data and not allow:
            return
        ids = set(data.get("individual", []))
        ids.discard(index)
        if allow:
            ids.add(index)
        data = {**data, "labels": data.get("labels", {}), "individual": sorted(ids),
                "revision": data.get("revision", 0) + 1,
                "routes": {k: {"playlist": r["playlist"], "order": [s for s in r["order"] if s != str(index)]}
                           for k, r in data.get("routes", {}).items()}}
        settings.current().update({"foyer": data})


def options(saved, sources):
    """Intersection avec le périmètre déjà autorisé par la playlist."""
    if not saved:
        return []
    main = str(saved.get("provider") or "1")
    pool = playlist_providers(saved)
    extra = individual(saved)
    others = [s for s in sources if s != main and (pool is None or s in pool or s in extra)]
    return ([main] if main in sources else []) + (others if saved.get("failover") else [])


def route(device):
    if not device or not device.get("id"):
        return None
    rule = current().get("routes", {}).get(device["id"])
    if rule and rule.get("playlist") == device.get("playlist"):
        return rule["order"]
    return None


def source(sid):
    return str(decode(sid)[0])


def _supplements(api, saved, order):
    from .builder import is_adult_item
    pool = playlist_providers(saved)
    extra = (set(order) & individual(saved)) - (pool or set())
    if not extra or pool is None or api is None:
        return None
    items, categories = api.catalog(kind="live")
    eligible = [it for it in items if source(it["stream_id"]) in extra
                and not (saved.get("hide_adult") and is_adult_item(it, categories))]
    return eligible, categories, set(saved.get("excluded_stream_ids") or ())


def _extend(api, item, saved, catalog):
    # Même moteur que la playlist, nom d'origine uniquement. Les alias personnels
    # et numéros de chaînes ne peuvent pas servir à obtenir d'autres contenus.
    from .builder import MAX_ALTERNATES, extend_alternates_from_catalog
    from .secours import same_edition
    if not catalog or item.get("_regional_group"):
        return []
    items, categories, excluded = catalog
    original = api.lookup("live", item.get("pinned_stream") or item["stream_id"])
    if not original:
        return []
    rows = extend_alternates_from_catalog([({**original, "alternates": []}, "")],
                                          items, saved.get("uhd", "backup"), excluded, categories, limit=None)
    ids = rows[0][0].get("alternates", [])
    return same_edition(original, ids, lambda sid: api.lookup("live", sid), categories)[:MAX_ALTERNATES]


def filter_plan(device, ids, saved, api=None, item=None):
    order = route(device)
    if order is None:
        return ids
    pool = playlist_providers(saved)
    allowed = [sid for sid in ids if source(sid) in order and (pool is None or source(sid) in pool)]
    if item is not None and ids:
        try:
            catalog = _supplements(api, saved, order)
            allowed.extend(s for s in _extend(api, item, saved, catalog) if s not in allowed)
        except (RuntimeError, ValueError, OSError, KeyError):
            pass
    return sorted(allowed, key=lambda sid: order.index(source(sid)))


def _check_routes(api, store, config, changes):
    """Vérifier sur le catalogue actuel qu'aucune chaîne ne perd sa dernière version."""
    from .xtream_emu import XtreamEmulator
    emu = XtreamEmulator(api, store, config)
    checked = set()
    for slug, order in changes:
        key = slug, tuple(order)
        if key in checked:
            continue
        checked.add(key)
        entries, _, saved = emu.entries({"playlist": slug}, "live")
        if not entries:
            raise ValueError("Catalogue vide. Actualise les chaînes avant de modifier les sources.")
        missing, found = [], set()
        catalog = _supplements(api, saved, order)
        for item, _ in entries:
            ids = [item.get("pinned_stream") or item["stream_id"]]
            if saved.get("failover"):
                ids.extend(item.get("alternates") or [])
            ids.extend(_extend(api, item, saved, catalog))
            found.update(source(sid) for sid in ids)
            if not any(source(sid) in order for sid in ids):
                missing.append(item["name"])
        if missing:
            raise ValueError(f"{len(missing)} chaîne(s) perdraient leur source, dont " +
                             ", ".join(missing[:3]) + ". Conserve les sources nécessaires.")
        if order[0] not in found or (set(order) & individual(saved)) - found:
            raise ValueError("Aucune version compatible sur cette source. Vérifie le chargement du catalogue.")


def write(body, devices, store, api, config, sources):
    """Un seul remplacement atomique de settings.json pour classer les TV existantes."""
    with _LOCK:
        db = settings.current()
        if db is None or devices is None:
            raise ValueError("Configuration indisponible")
        old = current()
        if body.get("revision") != old.get("revision", 0):
            raise ValueError("La configuration a changé. Recharge la page avant de continuer.")
        labels, routes = dict(old.get("labels", {})), dict(old.get("routes", {}))
        by_id = {d["id"]: d for d in devices.list()}
        rows = body.get("assign", [])
        enabled_flag = body.get("enabled", old.get("enabled", False))
        if not isinstance(rows, list) or type(enabled_flag) is not bool:
            raise ValueError("Attributions invalides")
        pending, validate, seen = None, [], set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Fiche invalide")
            key = row.get("id")
            if not isinstance(key, str) or key in seen:
                raise ValueError("Appareil absent ou en double")
            seen.add(key)
            slug = row.get("playlist")
            name = row.get("name")
            if name is not None:
                if not isinstance(name, str) or len(name) > 40:
                    raise ValueError("Prénom invalide")
                labels[key] = " ".join(name.split())
            if key == "new":
                if not labels.get(key) or not slug or not isinstance(slug, str) or not store.get(slug):
                    raise ValueError("Choisis un prénom et une playlist existante")
                pending = row
            elif key not in by_id or by_id[key].get("playlist") != slug:
                raise ValueError("Appareil ou playlist modifiés. Recharge la page.")
            if "order" not in row:
                continue
            order = row["order"]
            if order is None:
                routes.pop(key, None)
                continue
            saved = store.get(slug) if slug else None
            eligible = options(saved, sources)
            if (not isinstance(order, list) or not order or any(x not in eligible for x in order)
                    or len(order) != len(set(order))):
                raise ValueError("Ces sources ne sont pas autorisées pour cette playlist.")
            routes[key] = {"playlist": slug, "order": order}
            validate.append((slug, order))
        if validate:
            _check_routes(api, store, config, validate)
        created = None
        if pending:
            created = devices.create(pending.get("tv"), pending["playlist"])
            key = created["id"]
            labels[key] = labels.pop("new")
            if "new" in routes:
                routes[key] = routes.pop("new")
        updated = dict(labels=labels, routes=routes, revision=old.get("revision", 0) + 1,
                       individual=old.get("individual", []), enabled=enabled_flag)
        try:
            db.update({"foyer": updated})
        except Exception:
            if created:
                devices.delete(created["id"])
            raise
        return {"revision": updated["revision"], "created": created and created["id"]}

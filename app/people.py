"""Personnes : un prénom, ses appareils et, si on veut, une connexion réservée.

Aucun nouveau fichier : ``settings.json`` garde la liste ``people`` (prénom, appareils) à côté des connexions
attribuées ``seats`` (3.46.0). Une personne qui a une connexion y a les mêmes appareils : les deux interfaces
montrent donc toujours la même chose, et les personnes déjà créées apparaissent sans rien convertir.
"""
from __future__ import annotations

import threading
from typing import Callable

from . import settings

# Réglages d'une personne appliqués à tous ses appareils.
DEVICE_KEYS = ("playlist", "quality_profile", "schedule_start", "schedule_end", "paused")
RECENT = 40
_LOCK = threading.RLock()


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def listing() -> list[dict]:
    """``[{"name", "devices", "reserved": [abonnements où une connexion lui est réservée]}]``."""
    seats = settings.seats()
    return [{**p, "reserved": [k for k, rows in sorted(seats.items()) if any(_same(r["name"], p["name"]) for r in rows)]}
            for p in settings.people()]


def find(name: str) -> dict | None:
    return next((p for p in listing() if _same(p["name"], name)), None)


def owner(device_id: str) -> dict | None:
    return next((p for p in listing() if device_id in p["devices"]), None)


def _clean_name(raw: object, taken: list[str]) -> str:
    name = " ".join(str(raw or "").split())
    if not name:
        raise ValueError("Écris un prénom")
    if len(name) > 40:
        raise ValueError("Prénom trop long (40 caractères au plus)")
    if any(_same(name, other) for other in taken):
        raise ValueError(f"« {name} » existe déjà")
    return name


def save(current: str | None, body: dict, *, known: dict[str, str], home: Callable[[list[str]], str],
         new_home: str = "", capacity: Callable[[int], int]) -> tuple[dict, list[int]]:
    """Crée (``current`` vide) ou modifie une personne. Tout est vérifié avant la première écriture.

    ``home`` donne l'abonnement principal d'une liste d'appareils, ``new_home`` celui de la playlist en train d'être
    choisie. Retourne la personne et les abonnements où une connexion vient de lui être réservée."""
    store = settings.current()
    if store is None:
        raise RuntimeError("Réglages non modifiables dans ce mode de démarrage")
    with _LOCK:
        before = find(current) if current else None
        if current and before is None:
            raise KeyError(current)
        everyone = listing()
        others = [p for p in everyone if before is None or not _same(p["name"], before["name"])]
        if before is None and len(everyone) >= settings.MAX_PEOPLE:
            raise ValueError(f"Maximum de {settings.MAX_PEOPLE} personnes")
        old_name = before["name"] if before else ""
        name = _clean_name(body["name"], [p["name"] for p in others]) if before is None or "name" in body else old_name
        raw = body.get("devices", before["devices"] if before else [])
        if not isinstance(raw, list):
            raise ValueError("Liste d'appareils invalide")
        devices = [d for d in dict.fromkeys(map(str, raw)) if d in known]
        had = list(before["reserved"]) if before else []
        reserved = bool(body.get("reserved", bool(had)))
        if reserved and not devices:
            if body.get("reserved"):
                raise ValueError(f"Ajoute d'abord un appareil à {name}")
            reserved = False
        targets: set[str] = set()
        if reserved:
            old_home, now = home(devices), new_home or home(devices)
            targets = set(had) or {now}
            if new_home and now != old_home and old_home in targets:   # autre playlist, autre abonnement : la place suit
                targets = targets - {old_home} | {now}
        seats = settings.seats()
        for key in list(seats):
            rows = [{**r, "devices": [d for d in r["devices"] if d not in devices]} for r in seats[key]
                    if not _same(r["name"], old_name)]
            position = next((i for i, r in enumerate(seats[key]) if _same(r["name"], old_name)), len(rows))
            rows = [r for r in rows if r["devices"]]
            if key in targets:
                rows.insert(position, {"name": name, "devices": devices})
            seats[key] = rows
        fresh = sorted(int(t) for t in targets - set(had))
        for index in fresh:
            rows = seats.setdefault(str(index), [])
            if not any(_same(r["name"], name) for r in rows):
                rows.append({"name": name, "devices": devices})
            limit = capacity(index)
            if not limit:
                raise ValueError("Nombre de connexions de l'abonnement inconnu : réessaie plus tard")
            if limit < 2:
                raise ValueError("Cet abonnement n'a qu'une connexion : elle ne peut pas être réservée")
            if len(rows) > limit:
                raise ValueError(f"Les {limit} connexions de cet abonnement sont déjà réservées")
        people = []
        for p in everyone:
            if before is not None and _same(p["name"], old_name):
                people.append({"name": name, "devices": devices})
            else:
                people.append({"name": p["name"], "devices": [d for d in p["devices"] if d not in devices]})
        if before is None:
            people.append({"name": name, "devices": devices})
        store.update({"seats": seats, "people": people})
        for index in fresh:
            settings.set_reservation(index, None, 0)          # l'une remplace l'autre, comme dans les Réglages
            if len(seats[str(index)]) < capacity(index):
                settings.set_mixable(index, True)             # le reste dépanne les autres abonnements
        return find(name) or {"name": name, "devices": devices, "reserved": []}, fresh


def delete(name: str) -> bool:
    """Oublie une personne et rend sa connexion. Ses appareils et leurs codes restent."""
    store = settings.current()
    with _LOCK:
        if store is None or find(name) is None:
            return False
        store.update({
            "seats": {k: [r for r in rows if not _same(r["name"], name)] for k, rows in settings.seats().items()},
            "people": [p for p in settings.people() if not _same(p["name"], name)]})
        return True


def recent(history: list[dict], devices: dict[str, str]) -> list[dict]:
    """Dernières lectures d'une personne (``devices`` : identifiant → nom), sans le zapping (moins de 20 s).

    Avant la 4.0, l'historique ne retenait que le nom de l'appareil."""
    names = set(devices.values())
    rows = []
    for h in history:
        if h.get("device_id") in devices if h.get("device_id") else h.get("device") in names:
            seconds = int(h.get("seconds") or 0)
            if seconds >= 20:
                rows.append({"label": h.get("label") or "", "kind": h.get("kind") or "", "item_id": str(h.get("item_id") or ""),
                             "started_at": int(h.get("started_at") or 0), "seconds": seconds})
                if len(rows) >= RECENT:
                    break
    return rows

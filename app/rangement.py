"""Préparation de la 5.0 : lit la configuration actuelle et propose le nouveau rangement, sans rien modifier.

Nouveau rangement : une personne regarde ses chaînes, avec un abonnement ; si ça bloque, un autre prend le relais.
``preview`` décrit ce que deviendrait chacun et pose une question dès qu'il y a un doute. ``snapshot`` et ``compare``
servent de preuve : les chaînes de chaque TV doivent être identiques avant et après, sinon tout est annulé.
"""
from __future__ import annotations

from . import people
from .builder import playlist_providers

SAMPLE = 5


def _home(saved: dict | None, device: dict) -> str:
    return str((saved or {}).get("provider") or device.get("profile") or "1")


def _guess(device: dict, names: list[str], provider_name: str) -> str:
    """Prénom probable du propriétaire : écrit dans le nom de l'appareil, ou nom de l'abonnement séparé."""
    words = f" {device.get('name', '')} ".casefold()
    found = [n for n in names if f" {n.casefold()} " in words]
    if len(found) == 1:
        return found[0]
    return provider_name if f" {provider_name.casefold()} " in words else ""


def _relay(home: str, saved: dict | None, entries: list) -> tuple[list[dict], int]:
    """Abonnements qui prennent aujourd'hui le relais, et nombre de chaînes sans aucun secours."""
    covered: dict[str, int] = {}
    alone = 0
    allowed = playlist_providers(saved) if saved else None
    for item, _ in entries:
        others = {_provider(sid) for sid in item.get("alternates") or []} if saved and saved.get("failover") else set()
        others = {p for p in others if allowed is None or p in allowed}
        alone += not others
        for provider in others:
            covered[provider] = covered.get(provider, 0) + 1
    rows = [{"provider": p, "same": p == home, "channels": n} for p, n in covered.items()]
    return sorted(rows, key=lambda r: (r["same"], -r["channels"], r["provider"])), alone


def _provider(sid: object) -> str:
    from .providers import decode
    return str(decode(sid)[0])


def preview(emulator, devices: list[dict], provider_names: dict[str, str]) -> dict:
    """``{"people": [...], "questions": [...], "ready": bool}`` : rien n'est écrit."""
    by_id = {d["id"]: d for d in devices}
    known = people.listing()
    names = [p["name"] for p in known]
    rows, questions, owned = [], [], set()
    for person in known:
        mine = [by_id[d] for d in person["devices"] if d in by_id]
        owned.update(d["id"] for d in mine)
        row = {"name": person["name"], "devices": [{"id": d["id"], "name": d["name"]} for d in mine],
               "playlist": "", "channels": 0, "provider": "", "reserved": False, "relay": "", "alone": 0}
        rows.append(row)
        if not mine:
            continue
        lists = list(dict.fromkeys(d.get("playlist") or "" for d in mine))
        if len(lists) > 1:
            questions.append({"kind": "playlist", "person": person["name"], "choices": lists,
                              "text": f"{person['name']} a des chaînes différentes selon ses appareils : lesquelles garder ?"})
        entries, _, saved = emulator.entries(mine[0], "live")
        playlist = saved if lists[0] else None
        home = _home(playlist, mine[0])
        relay, row["alone"] = _relay(home, playlist, entries)
        row.update(playlist=lists[0], channels=len(entries), provider=home, reserved=home in person["reserved"])
        others = [r for r in relay if not r["same"]]
        row["relay"] = others[0]["provider"] if others else home if relay else ""
        if len(others) > 1:
            questions.append({"kind": "relay", "person": person["name"], "choices": [r["provider"] for r in others],
                              "text": f"Si ça bloque pour {person['name']}, quel abonnement prend le relais ?"})
        elsewhere = [p for p in person["reserved"] if p != home]
        if elsewhere:
            questions.append({"kind": "provider", "person": person["name"], "choices": [home, *elsewhere],
                              "text": f"{person['name']} a une connexion réservée sur un autre abonnement que celui de "
                                      f"ses chaînes : lequel garder ?"})
    for device in devices:
        if device["id"] in owned:
            continue
        saved = emulator.saved_for(device)
        home = _home(saved if device.get("playlist") else None, device)
        questions.append({"kind": "owner", "device": device["id"], "choices": names,
                          "guess": _guess(device, names, provider_names.get(home, "")),
                          "text": f"À qui est « {device['name']} » ?"})
    return {"people": rows, "questions": questions, "ready": not questions}


def snapshot(emulator, devices: list[dict]) -> dict[str, dict]:
    """Ce que reçoit chaque TV : adresse, code et chaînes dans l'ordre, avec leurs groupes et leurs numéros."""
    out = {}
    for device in devices:
        lists = {}
        for kind in ("live", "vod", "series"):
            entries, groups, saved = emulator.entries(device, kind)
            titles = {**groups, **(saved.get("group_names") or {})}
            lists[kind] = [(item["stream_id"], item["name"], titles.get(group, group), str(item.get("num") or ""),
                            str(item.get("epg_id") or "")) for item, group in entries]
        out[device["id"]] = {"name": device["name"], "username": device["username"], "password": device["password"],
                             "lists": lists}
    return out


def compare(before: dict[str, dict], after: dict[str, dict]) -> list[dict]:
    """Différences par TV (vide = tout est identique). Le secours peut changer, pas ce que la TV affiche."""
    found = []
    for device, old in before.items():
        new = after.get(device)
        if new is None:
            found.append({"device": device, "name": old["name"], "what": "appareil disparu", "missing": [], "added": []})
            continue
        if (old["username"], old["password"]) != (new["username"], new["password"]):
            found.append({"device": device, "name": old["name"], "what": "codes changés", "missing": [], "added": []})
        for kind, rows in old["lists"].items():
            now = new["lists"].get(kind, [])
            if rows == now:
                continue
            had, has = set(rows), set(now)
            missing, added = [r[1] for r in rows if r not in has], [r[1] for r in now if r not in had]
            found.append({"device": device, "name": old["name"], "kind": kind,
                          "what": "contenu différent" if missing or added else "ordre différent",
                          "missing": missing[:SAMPLE], "added": added[:SAMPLE],
                          "missing_count": len(missing), "added_count": len(added)})
    return found

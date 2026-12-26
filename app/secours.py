"""Choix de secours dans un ensemble déjà autorisé par la playlist. Aucun accès aux autres listes."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .providers import decode


# Orthographes équivalentes uniquement pour le secours. Le dédoublonnage, les
# numéros et les groupes continuent d'utiliser le nom historique de la chaîne.
_NAMES = {
    "c star": ("cstar", "cstar.fr"),
    "france info": ("franceinfo", "franceinfo.fr"),
    "nrj 12": ("nrj12", "nrj12.fr"),
    "be 1": ("be1", "be1.be"),
}
_NAMES.update({other: (name, guide) for name, (other, guide) in _NAMES.items()})
_SPORT = re.compile(r"(play sports|dazn pro league) ([1-9]) fr$")
_FRENCH = re.compile(r"^(?:fr|france|be|belgique|belgium)\b", re.I)
_BE_FR = re.compile(r"^(?:belgique|be)\W+fr\b", re.I)
_OTHER = re.compile(r"\b(?:nl|vlaanderen|flanders|dutch|caribbean|antilles|reunion)\b", re.I)


def equivalent(core: str, item: dict, categories: dict) -> tuple[str, str] | None:
    """Autre orthographe exacte et identifiant de guide à exiger sur la cible."""
    match = _SPORT.fullmatch(core)
    pair = _NAMES.get(core)
    if not match and not pair:
        return None
    category = categories.get(item.get("category_id"), "").strip(" |")
    if not _FRENCH.match(category) or _OTHER.search(category + " " + item["name"]):
        return None
    if match:
        family, number = match.groups()
        guide = f"playsports{number}.be" if family == "play sports" else f"elevenproleague{number}fr.be"
        pair = (f"{family} {number}", guide)
    other, guide = pair
    if guide.endswith(".be") and not category.lower().startswith("be"):
        return None
    eid = str(item.get("epg_id") or "").strip().lower()
    return None if eid and eid != guide else (other, guide)


def confirmed(candidate: dict, guide: str, categories: dict) -> bool:
    """Refuse notamment le +1, un numéro contradictoire ou une autre édition linguistique."""
    if str(candidate.get("epg_id") or "").strip().lower() != guide:
        return False
    category = categories.get(candidate.get("category_id"), "").strip(" |")
    if _OTHER.search(category + " " + candidate["name"]):
        return False
    return bool((_BE_FR if guide.endswith(".be") else _FRENCH).match(category))


def provider_hosts(api) -> dict[str, str]:
    """Deux abonnements au même serveur ne sont pas deux fournisseurs indépendants."""
    hosts = {}
    clients = getattr(api, "apis", ())
    for index, client in zip(getattr(api, "indices", range(1, len(clients) + 1)), clients):
        try:
            host = urlsplit(getattr(getattr(client, "config", None), "xtream_url", "")).hostname
        except ValueError:
            continue
        if host:
            hosts[str(index)] = host.rstrip(".")
    return hosts


def prioritize(primary, candidates, hosts, *, last=(), cooled=()):
    """Tri stable, uniquement sur les identifiants fournis. Le dernier recours reste en fin de liste."""
    ids = list(dict.fromkeys(sid for sid in candidates if sid != primary))
    if len(ids) < 2:
        return ids
    index, raw = decode(primary)
    origin = hosts.get(str(index))

    def rank(sid):
        other, number = decode(sid)
        same_host = origin and hosts.get(str(other)) == origin
        # À fournisseur distinct, le même numéro brut est un indice possible de catalogue miroir.
        distance = 3 if other == index else 2 if same_host else 1 if number == raw else 0
        return sid in cooled, sid in last, distance

    return sorted(ids, key=rank)

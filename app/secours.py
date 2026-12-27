"""Choix de secours dans un ensemble déjà autorisé par la playlist. Aucun accès aux autres listes."""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlsplit

from .providers import decode


# Ne pas appliquer match_name ici. Il enlève justement le pays pour permettre
# le rangement d'une chaîne dans plusieurs groupes portant le même nom.
_PREFIX = re.compile(r"^\W*(?:(?:vip|raw|u?hd|fhd|[48]k|hevc)\s*[:|\-]\W*)*"
                     r"(?:bein\s+)?([a-z]{2,3})(?:[-/](?:vip|hd|ott|raw|fhd|uhd|4k))?\s*[:|\-\])●•»◉]", re.I)
_CATEGORY = re.compile(r"^\W*([a-z]+)\b", re.I)
ARAB_COUNTRIES = frozenset("ar ma dz tn ly mr eg sa ksa ae uae qa kw om bh iq jo lb sy ps sd ye".split())
_REGIONS = {"ar": "AR", "arab": "AR", "arabic": "AR", "ksa": "SA", "uae": "AE",
            "poland": "PL", "netherlands": "NL", "bulgaria": "BG", "czech": "CZ",
            "allemagne": "DE", "espagne": "ES", "italie": "IT", "turquie": "TR",
            "mk": "MK", "rus": "RU", "pol": "PL", "sw": "CH", "la": "LATAM",
            "nz": "NZ", "au": "AU", "is": "IS", "lt": "LT", "lv": "LV", "ee": "EE",
            "si": "SI", "cy": "CY", "ba": "BA", "mt": "MT", "me": "ME"}


@lru_cache(maxsize=32768)
def _edition(name: str, category: str) -> str:
    # Import local, logos utilise le constructeur de playlists. On ne cherche
    # que le premier mot de la catégorie (« BE | Sport FR » reste belge).
    from .logos import country_hint
    prefix = _PREFIX.match(name)
    if "oqee arabic" in category.lower() and (not prefix or prefix[1].lower() == "fr"):
        # Ici FR désigne le distributeur du bouquet arabe, comme dans regional_group_key.
        return "AR"
    for token in (prefix, _CATEGORY.match(category)):
        if token:
            word = token[1].lower()
            if word == "sd":  # résolution
                continue
            code = _REGIONS.get(word) or (word.upper() if word in ARAB_COUNTRIES else country_hint("", word))
            if code:
                return code
    return ""


def edition(item, categories):
    """Le préfixe de la chaîne prime sur un bouquet pouvant mélanger plusieurs pays."""
    return _edition(item.get("name") or "", categories.get(item.get("category_id")) or "")


def same_edition(primary, candidates, lookup, categories, *, regional_ar=False):
    """Retirer les pays contradictoires sans déduire un droit de lecture du seul pays."""
    origin = edition(primary, categories)
    tagged = []
    for sid in candidates:
        target = lookup(sid)
        if target is not None:
            tagged.append((sid, edition(target, categories)))
    # Sans repère sur la source, ne pas choisir arbitrairement parmi plusieurs pays.
    ambiguous = not origin and len({code for _, code in tagged if code}) > 1

    def compatible(code):
        if not code or code == origin or (not origin and not ambiguous):
            return True
        # Dans les groupes arabophones déjà vérifiés par nom et région, AR est
        # une langue générique. Deux pays précis restent distincts.
        if regional_ar and "AR" in (origin, code):
            return origin.lower() in ARAB_COUNTRIES and code.lower() in ARAB_COUNTRIES
        return False

    return [sid for sid, code in tagged if compatible(code)]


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

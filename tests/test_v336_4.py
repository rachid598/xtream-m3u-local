"""Tests v3.36.4 : séparation 2M classique / 2M National / 2M Live TNT et option keep_in_original."""
from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlencode

from app.builder import CUSTOM_PREFIX, regional_group_key, select_items
from app.custom import validate_playlist

from .helpers import StackTestCase

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def _maroc_patterns() -> list[str]:
    js = APP_JS.read_text(encoding="utf-8")
    match = re.search(r"\{\s*name:\s*'Maroc'[^\[]*patterns:\s*\[(.*?)\]\s*\}", js, re.S)
    assert match, "Modèle Maroc introuvable dans app.js"
    return [ast.literal_eval(s) for s in re.findall(r"'(?:\\'|[^'])*'", match.group(1))]


class _StubApi:
    def __init__(self, items, categories):
        self._items = items
        self._categories = categories

    def catalog(self, refresh=False, kind="live"):
        return self._items, self._categories


class Maroc2mSeparationTests(unittest.TestCase):
    """2M (MAGHREB | OTT) et 2M National (AR| MOROCCO) sont deux flux distincts : jamais fusionnés."""

    def test_2m_classic_not_swallowed_by_2m_national(self):
        categories = {
            "1": "AR| MOROCCO ᴿᴬᵂ ▶ المغرب",
            "2": "MAGHREB (MA-DZ-TN) | OTT",
            "3": "MAROC | OTT",
        }
        channels = [
            {"stream_id": "3130", "name": "AR: 2M Natioanl ◉", "category_id": "1", "category_ids": ["1"]},
            {"stream_id": "4277", "name": "AR: 2M Monde", "category_id": "1", "category_ids": ["1"]},
            {"stream_id": "200000028155", "name": "2M", "category_id": "2", "category_ids": ["2"]},
            {"stream_id": "200000028154", "name": "AL MAGHREBYA", "category_id": "2", "category_ids": ["2"]},
            {"stream_id": "200000028153", "name": "MEDI1 ARABE", "category_id": "2", "category_ids": ["2"]},
            {"stream_id": "200000140293", "name": "MA| 2M MAROC", "category_id": "3", "category_ids": ["3"]},
            {"stream_id": "200000140294", "name": "MA| 2M LIVE TNT", "category_id": "3", "category_ids": ["3"]},
            {"stream_id": "200000140319", "name": "MA| AFLAM TV 7 HD", "category_id": "3", "category_ids": ["3"]},
        ]
        # Clés régionales distinctes : 2m ≠ 2m national
        self.assertEqual(regional_group_key("2M", categories["2"]), ("ar", "2m"))
        self.assertEqual(regional_group_key("AR: 2M Natioanl ◉", categories["1"]), ("ar", "2m national"))
        self.assertEqual(regional_group_key("AL MAGHREBYA", categories["2"]), ("ar", "al maghribia"))
        self.assertEqual(regional_group_key("MEDI1 ARABE", categories["2"]), ("ar", "medi 1 tv"))
        self.assertEqual(regional_group_key("MA| AFLAM TV 7 HD", categories["3"]), ("ar", "aflam 7"))

        saved = validate_playlist({
            "slug": "maman",
            "name": "Maman",
            "category_ids": ["1", "2", "3"],
            "dedupe": True,
            "clean_names": True,
            "custom_groups": [{"id": "maroc", "name": "Maroc", "match": "exact", "region": "ar",
                               "patterns": _maroc_patterns()}],
        })
        entries, _ = select_items(_StubApi(channels, categories), saved, "live")
        maroc = [(c["stream_id"], c["name"]) for c, g in entries if g == CUSTOM_PREFIX + "maroc"]
        ids = {sid for sid, _ in maroc}
        names = dict(maroc)

        # Les 5 variantes 2M sont toutes présentes dans Maroc, aucune n'avale 2M classique !
        self.assertIn("200000028155", ids)
        self.assertEqual(names["200000028155"], "2M")
        self.assertIn("3130", ids)
        self.assertEqual(names["3130"], "2M National")
        self.assertIn("4277", ids)
        self.assertEqual(names["4277"], "2M Monde")
        self.assertIn("200000140293", ids)
        self.assertEqual(names["200000140293"], "2M Maroc")
        self.assertIn("200000140294", ids)
        self.assertEqual(names["200000140294"], "2M Live TNT")
        # Variantes orthographiques OTT reconnues
        self.assertEqual(names["200000028154"], "Al Maghribia")
        self.assertEqual(names["200000028153"], "Medi 1 TV")
        self.assertEqual(names["200000140319"], "Aflam 7")

    def test_keep_in_original_preserves_2m_in_maghreb_and_maroc(self):
        categories = {"1": "AR| MOROCCO ᴿᴬᵂ ▶ المغرب", "2": "MAGHREB (MA-DZ-TN) | OTT"}
        channels = [
            {"stream_id": "3130", "name": "AR: 2M Natioanl ◉", "category_id": "1", "category_ids": ["1"]},
            {"stream_id": "200000028155", "name": "2M", "category_id": "2", "category_ids": ["2"]},
        ]
        base = {
            "slug": "maman", "name": "Maman", "category_ids": ["1", "2"], "dedupe": True, "clean_names": True,
            "custom_groups": [{"id": "maroc", "name": "Maroc", "match": "exact", "region": "ar",
                               "patterns": _maroc_patterns()}],
        }
        # Par défaut (keep_in_original=False) : déplacée dans Maroc
        entries_default, _ = select_items(_StubApi(channels, categories), validate_playlist(base), "live")
        self.assertEqual([g for c, g in entries_default if c["stream_id"] == "200000028155"], [CUSTOM_PREFIX + "maroc"])

        # Avec keep_in_original=True : présente dans Maroc ET conservée dans MAGHREB (catégorie "2")
        entries_keep, _ = select_items(_StubApi(channels, categories),
                                       validate_playlist({**base, "keep_in_original": True}), "live")
        groups_2m = [g for c, g in entries_keep if c["stream_id"] == "200000028155"]
        self.assertEqual(groups_2m, [CUSTOM_PREFIX + "maroc", "2"])


class KeepInOriginalStackTests(StackTestCase):
    """keep_in_original dans M3U et émulation Xtream (TiviMate) : copie avec identifiant virtuel dédié."""

    def test_keep_in_original_m3u_and_xtream(self):
        groups = [{"id": "ott", "name": "OTT", "match": "exact", "patterns": ["France Info"]}]
        base = {"slug": "maman", "name": "Maman", "category_ids": ["1"], "custom_groups": groups}
        self.create({**base, "keep_in_original": True})

        m3u = self.get(self.stack.proxy_base + "/p/maman.m3u")[1].decode()
        self.assertIn('group-title="OTT",France Info', m3u)
        self.assertIn('group-title="Actualités",France Info', m3u)
        self.assertEqual(m3u.count("/stream/42.ts"), 2)

        device = self.send(self.stack.web_base + "/api/devices", "POST", {"name": "TV Maman", "playlist": "maman"})[1]
        q = {"username": device["username"], "password": device["password"]}
        cats = {c["category_name"]: c["category_id"] for c in json.loads(self.get(
            self.stack.proxy_base + "/player_api.php?" + urlencode({**q, "action": "get_live_categories"}))[1])}
        live = json.loads(self.get(
            self.stack.proxy_base + "/player_api.php?" + urlencode({**q, "action": "get_live_streams"}))[1])
        fi = [c for c in live if c["name"] == "France Info HD"]
        self.assertEqual(sorted(c["category_id"] for c in fi), sorted([cats["OTT"], cats["Actualités"]]))
        ids = [c["stream_id"] for c in fi]
        self.assertEqual(len(set(ids)), 2)
        copy = next(i for i in ids if i != 42)
        self.assertTrue(2_000_000_000 <= copy < 2 ** 31)
        status, body, _ = self.get(f"{self.stack.proxy_base}/live/{device['username']}/{device['password']}/{copy}.ts")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"TS DATA 12345678")

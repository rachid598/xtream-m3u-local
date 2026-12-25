"""Tests v3.47.0 : nouvelle interface par défaut, police embarquée, logos de l'accueil et des playlists."""
from __future__ import annotations

import json
import re
import time
import unittest
from pathlib import Path
from unittest import mock

from app import logos, web

from .helpers import StackTestCase

STATIC = Path(web.__file__).parent / "static"


def channel(sid: str, category: str, logo: str = "") -> dict:
    return {"stream_id": sid, "name": f"Chaîne {sid}", "category_id": category, "category_ids": [category], "logo": logo}


class CoverLogosTests(unittest.TestCase):
    ITEMS = [channel("1", "10", "http://l/a.png"), channel("2", "10", "http://l/a.png"), channel("3", "20", "http://l/c.png"),
             channel("4", "10"), channel("5", "30", "http://l/e.png"), channel("6", "10", "http://l/f.png")]
    NAMES = {"10": "FR | Infos", "20": "FR | Films", "30": "UK | Sport"}

    def covers(self, count: int = 5, **saved) -> list[str]:
        with mock.patch.object(logos, "current", return_value=None):
            return web.cover_logos(saved, self.ITEMS, {c["stream_id"]: c for c in self.ITEMS}, self.NAMES, count)

    def test_favorites_first_then_categories_without_duplicates(self):
        self.assertEqual(self.covers(category_ids=["10"], favorites=["5", "disparue"]),
                         ["http://l/e.png", "http://l/a.png", "http://l/f.png"])
        self.assertEqual(self.covers(1, category_ids=["10"]), ["http://l/a.png"])
        self.assertEqual(self.covers(), [])

    def test_rules_exclusions_and_own_logos_are_followed(self):
        rules = [{"kind": "live", "match": "prefix", "value": "UK"}, {"kind": "vod", "match": "prefix", "value": "FR"}]
        self.assertEqual(self.covers(rules=rules), ["http://l/e.png"])
        self.assertEqual(self.covers(category_ids=["10"], excluded_stream_ids=["1", "2"], item_logos={"4": "http://moi/4.png"}),
                         ["http://moi/4.png", "http://l/f.png"])


class HomeDataTests(StackTestCase):
    def read(self, path: str) -> dict:
        status, body, _ = self.get(self.stack.web_base + path)
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_covers_status_and_airing_programmes(self):
        self.read("/api/catalog")  # le catalogue est en mémoire
        self.create({"slug": "salon", "name": "Salon", "category_ids": ["1", "2", "10"]})
        covers = self.read("/api/covers")
        self.assertEqual(list(covers), ["salon"])
        self.assertIn("https://logo.invalid/franceinfo.png", covers["salon"])
        self.assertFalse([url for url in covers["salon"] if not re.match(r"https?://|/logo/", url)])
        self.assertIsInstance(self.read("/api/status?account=1")["seats"], dict)
        # Le guide se complète en arrière-plan : comparer deux réponses entre lesquelles rien n'a changé.
        for _ in range(50):
            everything = self.read("/api/now?slug=salon")
            airing = self.read("/api/now?slug=salon&airing=2")
            if everything["channels"] == self.read("/api/now?slug=salon")["channels"]:
                break
            time.sleep(0.1)
        self.assertEqual(airing["channels"], [c for c in everything["channels"] if c["now"]][:2])
        self.assertEqual(airing["total"], everything["total"])


class LookTests(StackTestCase):
    def test_font_and_mark_come_from_this_server(self):
        css = (STATIC / "nouvelle.css").read_text("utf-8")
        page = (STATIC / "nouvelle.html").read_text("utf-8")
        self.assertNotRegex(css, r"@import|url\(\"?(?:https?:)?//")
        for path in set(re.findall(r'"(/static/[^"]+)"', css + page)):
            status, body, headers = self.get(self.stack.web_base + path)
            self.assertEqual(status, 200, path)
            self.assertTrue(body)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("font-src 'self'", self.get(self.stack.web_base + "/")[2]["Content-Security-Policy"])
        self.assertIn("SIL OPEN FONT LICENSE", (STATIC / "vendor" / "figtree-LICENSE.txt").read_text("utf-8").upper())

    def test_both_dark_themes_are_identical(self):
        css = (STATIC / "nouvelle.css").read_text("utf-8")
        auto = css.split(':root:not([data-theme="light"]) {')[1].split("color-scheme")[0]
        chosen = css.split(':root[data-theme="dark"] {')[1].split("color-scheme")[0]
        self.assertEqual(auto.split(), chosen.split())

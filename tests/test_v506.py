"""Les éditions de deux pays distincts ne sont pas interchangeables."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import builder, foyer, secours, settings
from app.xtream_emu import XtreamEmulator
from .test_secours import Catalog


class Editions(unittest.TestCase):
    def setUp(self):
        self.api = Catalog()
        self.api.lookup = lambda _, sid: next((x for x in self.api.items if x["stream_id"] == sid), None)
        self.device = {"id": "tv", "playlist": "test"}
        self.saved = dict(slug="test", provider="1", mix=True, dedupe=True, failover=True,
                          failover_any_category=True, category_ids=["1"], hq_logos=False)
        self.emu = XtreamEmulator(self.api, SimpleNamespace(get=lambda slug: self.saved), None)
        self.mix = patch.object(settings, "mixable", return_value={"2", "5"}).start()
        self.addCleanup(patch.stopall)

    def plan(self, sid="10"):
        return self.emu.stream_plan(self.device, sid, accept_pin=True)[0]

    def test_sport_before_limit(self):
        self.api.add(1, 10, "|FR| Eurosport 1 HD")
        for i, country in enumerate("NL IT ES UK TR DE PT PL CZ AR BG".split(), 11):
            self.api.add(2, i, f"|{country}| Eurosport 1 FHD", "eurosport1.fr")
        fr = self.api.add(2, 31, "|FR| Eurosport 1 SD")
        self.api.add(3, 32, "|FR| Eurosport 1 FHD")
        self.api.add(2, 33, "|FR| Eurosport 2 HD")
        self.assertEqual(self.plan(), ["10", fr])
        self.saved.update(excluded_stream_ids=[fr])
        self.assertEqual(self.plan(), ["10"])

    def test_selected_group_alias_and_multi_group_do_not_bypass_filter(self):
        self.api.add(1, 10, "FR: Exemple FHD")
        self.api.add(1, 11, "DE: Exemple HD")
        self.api.add(1, 12, "FR: Exemple HD")
        self.saved.update(failover_any_category=False, item_names={"10": "DE: Démo"},
                          multi_groups=True, custom_groups=[
                              dict(id=k, name=k.upper(), match="exact", patterns=["Exemple"]) for k in ("a", "b")])
        entries, _ = builder.select_items(self.api, self.saved, "live")
        self.assertEqual([(g, x["stream_id"], x["name"], x["alternates"]) for x, g in entries],
                         [("g:a", "10", "DE: Démo", ["12"]), ("g:b", "10", "DE: Démo", ["12"])])
        self.assertEqual(self.plan(), ["10", "12"])

    def test_tag_precedes_mixed_category_and_guide(self):
        self.api.add(1, 10, "VIP: C STAR HD", "cstar.fr", category="FR| Bouquet")
        self.api.add(2, 11, "|DE| CSTAR FHD", "cstar.fr")
        other = self.api.add(2, 12, "|FR| CSTAR HD", "cstar.fr")
        self.assertEqual(self.plan(), ["10", other])

    def test_category_countries_and_quality_prefixes(self):
        self.api.add(1, 10, "VIP: Sport 2 HD", category="FRANCE HD | OTT")
        self.api.add(2, 11, "|4K| DE| Sport 2 HD")
        self.api.add(2, 12, "Sport 2 HD", category="SPAIN | OTT", cid=2)
        fr = self.api.add(2, 13, "[FR] Sport 2 SD", category="INTERNATIONAL", cid=3)
        self.assertEqual(self.plan(), ["10", fr])

    def test_ambiguous_origin(self):
        self.api.add(1, 10, "Sport 3 HD", category="International")
        self.api.add(2, 11, "FR: Sport 3 HD")
        self.api.add(2, 12, "TR: Sport 3 HD")
        self.assertEqual(self.plan(), ["10"])

    def test_explicit_pin_is_kept_and_defines_edition(self):
        self.api.add(1, 10, "FR: Sport 4 HD")
        pin = self.api.add(2, 11, "DE: Sport 4 FHD")
        de = self.api.add(2, 12, "DE: Sport 4 SD")
        self.api.add(2, 13, "FR: Sport 4 FHD")
        self.saved.update(item_pinned={"10": pin})
        self.assertEqual(self.plan(), [pin, de])
        self.assertEqual(self.plan(pin), [pin, de])
        self.assertEqual(self.plan(de), [])

    def test_individual_supplements_filtered_before_limit(self):
        self.api.add(1, 10, "FR: Sport 1 HD")
        for i in range(11, 23):
            self.api.add(2, i, "DE: Sport 1 FHD")
        fr = self.api.add(2, 30, "FR: Sport 1 HD")
        self.mix.return_value = set()
        rule = {"individual": [2], "routes": {"tv": {"playlist": "test", "order": ["2", "1"]}}}
        with patch.object(foyer, "current", return_value=rule):
            self.assertEqual(self.plan(), [fr, "10"])
            self.device["id"] = "autre"
            self.assertEqual(self.plan(), ["10"])

    def test_regional_arabic_bouquet_is_not_a_french_edition(self):
        items = {"1": dict(name="|FR| Exemple", category_id="1"),
                 "2": dict(name="MA| Exemple"), "3": dict(name="FR: Exemple"),
                 "4": dict(name="EG| Exemple")}
        categories = {"1": "FR| OQEE ARABIC"}
        self.assertEqual(secours.same_edition(items["1"], ["2", "3"], items.get, categories, regional_ar=True), ["2"])
        self.assertEqual(secours.same_edition(items["2"], ["3", "4"], items.get, categories, regional_ar=True), [])

    def test_unchanged_countryless_and_equivalent_prefixes(self):
        self.assertEqual(secours.edition({"name": "GB: News"}, {}), secours.edition({"name": "|UK| News"}, {}))
        self.assertEqual(secours.edition({"name": "|BEIN AR| Sport"}, {}), "AR")
        self.assertEqual(secours.edition({"name": "SD: Nom", "category_id": "a"}, {"a": "Belgique FR"}), "BE")
        self.assertEqual(secours.same_edition({}, ["1", "2"], {"1": {}}.get, {}), ["1"])

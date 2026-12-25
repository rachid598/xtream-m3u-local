"""Préparation de la 5.0 : aperçu du nouveau rangement (sans rien écrire) et preuve « mêmes chaînes »."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import rangement, settings


def channel(sid, name, *alternates):
    return {"stream_id": sid, "name": name, "num": "", "epg_id": "", "alternates": list(alternates)}


class FakeEmulator:
    def __init__(self, playlists, channels):
        self.playlists, self.channels = playlists, channels

    def saved_for(self, device):
        return self.playlists.get(device["playlist"], {"slug": "", "provider": device.get("profile", "")})

    def entries(self, device, kind):
        rows = self.channels.get(device["playlist"], []) if kind == "live" else []
        return [(row, "g1") for row in rows], {"g1": "Groupe"}, self.saved_for(device)


def device(key, name, playlist, profile=""):
    return {"id": key, "name": name, "username": key, "password": "code-" + key, "playlist": playlist, "profile": profile}


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(settings.install, settings.current())
        settings.install(settings.Settings(self.tmp.name))
        self.emulator = FakeEmulator(
            {"salon": {"slug": "salon", "provider": "1", "mix": True, "failover": True},
             "maroc": {"slug": "maroc", "provider": "1", "failover": True},
             "voyage": {"slug": "voyage", "provider": "2"}},
            {"salon": [channel("5", "Une", "200000000007"), channel("6", "Deux", "8")],
             "maroc": [channel("9", "Trois", "10"), channel("11", "Quatre")],
             "voyage": [channel("200000000003", "Cinq")]})
        self.devices = [device("a", "Salon", "salon"), device("b", "Sony", "maroc"), device("c", "TV Ana", "voyage")]

    def preview(self, people, seats=None, mixable=(1, 2)):
        settings.current().update({"people": people, "seats": seats or {}, "mixable": list(mixable)})
        before = {p.name: p.read_bytes() for p in Path(self.tmp.name).rglob("*") if p.is_file()}
        found = rangement.preview(self.emulator, self.devices, {"1": "Principal", "2": "Ana"})
        self.assertEqual(before, {p.name: p.read_bytes() for p in Path(self.tmp.name).rglob("*") if p.is_file()})
        return found

    def test_everyone_known_needs_no_question(self):
        rows = [{"name": "Tom", "devices": ["a"]}, {"name": "Léa", "devices": ["b"]}, {"name": "Ana", "devices": ["c"]}]
        found = self.preview(rows, {"1": rows[:2]})
        self.assertTrue(found["ready"], found["questions"])
        self.assertEqual([(p["name"], p["provider"], p["reserved"], p["relay"], p["channels"], p["alone"])
                          for p in found["people"]],
                         [("Tom", "1", True, "2", 2, 0), ("Léa", "1", True, "1", 2, 1), ("Ana", "2", False, "", 1, 1)])

    def test_relay_must_be_allowed_today(self):
        found = self.preview([{"name": "Tom", "devices": ["a", "b", "c"]}], mixable=())
        self.assertEqual(found["people"][0]["relay"], "1")       # l'abonnement 2 n'est pas prêté : pas de relais inventé

    def test_doubts_become_questions(self):
        found = self.preview([{"name": "Tom", "devices": ["a", "b"]}])
        self.assertFalse(found["ready"])
        self.assertEqual([(q["kind"], q.get("person") or q.get("device"), q["choices"]) for q in found["questions"]],
                         [("playlist", "Tom", ["salon", "maroc"]), ("owner", "c", ["Tom"])])
        self.assertEqual(found["questions"][1]["guess"], "Ana")


class ProofTests(unittest.TestCase):
    def snap(self, rows, password="x"):
        emulator = FakeEmulator({"p": {"slug": "p"}}, {"p": rows})
        return rangement.snapshot(emulator, [{**device("a", "Salon", "p"), "password": password}])

    def test_same_channels(self):
        self.assertEqual(rangement.compare(self.snap([channel("1", "Une", "2")]), self.snap([channel("1", "Une", "3")])), [])

    def test_slightest_difference_is_found(self):
        before = self.snap([channel("1", "Une"), channel("2", "Deux")])
        for rows, what in (([channel("2", "Deux"), channel("1", "Une")], "ordre différent"),
                           ([channel("1", "Une")], "contenu différent"),
                           ([channel("1", "Une"), channel("2", "Deux HD")], "contenu différent")):
            self.assertEqual([d["what"] for d in rangement.compare(before, self.snap(rows))], [what])
        self.assertEqual(rangement.compare(before, self.snap([channel("1", "Une"), channel("2", "Deux")], "y"))[0]["what"],
                         "codes changés")
        self.assertEqual(rangement.compare(before, {})[0]["what"], "appareil disparu")
        self.assertEqual(rangement.compare(before, self.snap([channel("1", "Une")]))[0]["missing"], ["Deux"])

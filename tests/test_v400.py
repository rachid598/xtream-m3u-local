"""Tests v4.0.0 : écran « Personnes » (prénom, appareils, connexion réservée, réglages communs)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from app import people, settings

from .helpers import StackTestCase


class PeopleStoreTests(unittest.TestCase):
    """Le partage par personne de la 3.46 et la liste des personnes restent toujours d'accord."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(settings.install, settings.current())
        self.known = {k: k for k in ("tv", "tel", "sony", "box")}
        self.limits = {1: 3, 2: 1}

    def install(self, data=None):
        path = Path(self.tmp.name) / "settings.json"
        if data is not None:
            path.write_text(json.dumps(data), encoding="utf-8")
        settings.install(settings.Settings(self.tmp.name))

    def save(self, who, home="1", new_home="", **body):
        return people.save(who, body, known=self.known, home=lambda d: home, new_home=new_home,
                           capacity=lambda i: self.limits.get(i, 0))[0]

    def seats(self, provider="1"):
        return [(p["name"], p["devices"]) for p in settings.seats_for(provider)]

    def test_people_of_the_previous_version_appear_without_conversion(self):
        self.install({"seats": {"1": [{"name": "Léa", "devices": ["tv"]}, {"name": "Tom", "devices": ["sony"]}]}})
        self.assertEqual(people.listing(), [{"name": "Léa", "devices": ["tv"], "reserved": ["1"]},
                                            {"name": "Tom", "devices": ["sony"], "reserved": ["1"]}])
        settings.set_seats(1, [{"name": "Tom", "devices": ["sony", "tv"]}])      # modifié dans les Réglages
        self.assertEqual(people.listing(), [{"name": "Léa", "devices": [], "reserved": []},
                                            {"name": "Tom", "devices": ["sony", "tv"], "reserved": ["1"]}])

    def test_reserve_then_share_again(self):
        self.install()
        self.save("", name=" Léa ", devices=["tv", "inconnu", "tv"])
        self.assertEqual(people.find("léa"), {"name": "Léa", "devices": ["tv"], "reserved": []})
        self.save("Léa", reserved=True)
        self.assertEqual(self.seats(), [("Léa", ["tv"])])
        self.save("Léa", devices=["tv", "tel"])
        self.assertEqual(self.seats(), [("Léa", ["tv", "tel"])])
        self.save("Léa", name="Zoé")
        self.assertEqual((self.seats(), [p["name"] for p in people.listing()]), ([("Zoé", ["tv", "tel"])], ["Zoé"]))
        self.save("Zoé", reserved=False)
        self.assertEqual((self.seats(), people.find("Zoé")["devices"]), ([], ["tv", "tel"]))

    def test_a_device_moves_and_the_last_one_frees_the_connection(self):
        self.install()
        self.save("", name="Léa", devices=["tv"], reserved=True)
        self.save("", name="Tom", devices=["tv"])
        self.assertEqual(people.listing(), [{"name": "Léa", "devices": [], "reserved": []},
                                            {"name": "Tom", "devices": ["tv"], "reserved": []}])
        self.save("Tom", reserved=True)
        self.save("Tom", devices=[])
        self.assertEqual((self.seats(), people.find("Tom")["reserved"]), ([], []))
        settings.forget_device("tv")

    def test_deleted_device_leaves_its_person(self):
        self.install()
        self.save("", name="Léa", devices=["tv", "tel"], reserved=True)
        settings.forget_device("tv")
        self.assertEqual((self.seats(), people.find("Léa")["devices"]), ([("Léa", ["tel"])], ["tel"]))
        settings.forget_device("tel")
        self.assertEqual(people.listing(), [{"name": "Léa", "devices": [], "reserved": []}])

    def test_refusals_change_nothing(self):
        self.install()
        for name, device in (("Léa", "tv"), ("Tom", "sony"), ("Zoé", "tel")):
            self.save("", name=name, devices=[device], reserved=True)
        self.save("", name="Max", devices=["box"])
        before = Path(self.tmp.name, "settings.json").read_bytes()
        for args, text in ((("Max",), "déjà réservées"), (("Max", "2"), "une connexion"), (("Max", "4"), "inconnu")):
            with self.assertRaisesRegex(ValueError, text):
                self.save(*args, reserved=True)
        for body, text in (({"name": "LÉA"}, "existe déjà"), ({"name": "  "}, "prénom"), ({"name": "x" * 41}, "trop long"),
                           ({"devices": [], "reserved": True}, "Ajoute d'abord")):
            with self.assertRaisesRegex(ValueError, text):
                self.save("Max", **body)
        with self.assertRaises(KeyError):
            self.save("Inconnu", name="Ana")
        self.assertEqual(Path(self.tmp.name, "settings.json").read_bytes(), before)

    def test_connection_follows_a_playlist_of_another_subscription(self):
        self.install()
        self.limits[2] = 2
        self.save("", name="Léa", devices=["tv"], reserved=True)
        self.save("Léa", new_home="2", playlist="autre")
        self.assertEqual((self.seats("1"), self.seats("2")), ([], [("Léa", ["tv"])]))
        self.save("Léa", home="2", new_home="2", playlist="encore")
        self.assertEqual(self.seats("2"), [("Léa", ["tv"])])

    def test_delete_keeps_devices_and_frees_the_connection(self):
        self.install()
        self.save("", name="Léa", devices=["tv"], reserved=True)
        self.assertTrue(people.delete("léa"))
        self.assertEqual((people.listing(), self.seats()), ([], []))
        self.assertFalse(people.delete("Léa"))

    def test_reservation_for_a_space_is_replaced(self):
        self.install()
        settings.set_reservation(1, "1", 2)
        self.save("", name="Léa", devices=["tv"], reserved=True)
        self.assertIsNone(settings.reservation_for(1))

    def test_recent_ignores_zapping_and_reads_the_old_history(self):
        history = [{"device_id": "tv", "device": "Ancien nom", "label": "Arte", "seconds": 60, "started_at": 5},
                   {"device": "Salon", "label": "Avant 4.0", "seconds": 90}, {"device_id": "tv", "label": "Zap", "seconds": 5},
                   {"device_id": "autre", "device": "Salon", "label": "Autre personne", "seconds": 90}]
        self.assertEqual([r["label"] for r in people.recent(history, {"tv": "Salon"})], ["Arte", "Avant 4.0"])


class PeopleApiTests(StackTestCase):
    overrides = {"max_connections": 3}

    def setUp(self):
        super().setUp()
        self.addCleanup(settings.install, settings.current())
        settings.install(settings.Settings(self.tmp.name))
        self.web = self.stack.web_base

    def device(self, name, **more):
        status, made = self.send(self.web + "/api/devices", "POST", {"name": name, **more})
        self.assertEqual(status, 201, made)
        return made

    def person(self, name):
        rows = json.loads(self.get(self.web + "/api/people")[1])["people"]
        return next((p for p in rows if p["name"] == name), None)

    def put(self, who, **body):
        return self.send(f"{self.web}/api/people/{quote(who, safe='')}", "PUT", body)

    def devices(self):
        return {d["name"]: d for d in json.loads(self.get(self.web + "/api/devices")[1])["devices"]}

    def test_common_settings_go_to_every_device_and_to_the_next_one(self):
        self.assertEqual(self.send(self.web + "/api/people", "POST", {"name": "Léa"})[0], 201)
        self.device("TV", person="Léa")
        self.device("Téléphone", person="Léa")
        self.device("Autre")
        self.assertEqual(self.put("Léa", schedule_start="08:00", schedule_end="20:00", quality_profile="hd", paused=True)[0], 200)
        self.device("Tablette", person="Léa")
        devices = self.devices()
        for name in ("TV", "Téléphone", "Tablette"):
            self.assertEqual([devices[name][k] for k in people.DEVICE_KEYS[1:]], ["hd", "08:00", "20:00", True], name)
        self.assertFalse(devices["Autre"]["paused"])
        self.assertEqual(len(self.person("Léa")["devices"]), 3)

    def test_a_refused_setting_changes_nothing(self):
        device = self.device("TV")
        self.send(self.web + "/api/people", "POST", {"name": "Léa", "devices": [device["id"]]})
        status, answer = self.put("Léa", name="Zoé", schedule_start="25:00")
        self.assertEqual((status, "Horaire" in answer["error"]), (400, True))
        self.assertIsNotNone(self.person("Léa"))

    def test_reserved_connection_name_with_slash_and_delete(self):
        tv = self.device("TV")
        self.assertEqual(self.send(self.web + "/api/people", "POST", {"name": "A/B & C", "devices": [tv["id"]]})[0], 201)
        self.assertEqual(self.put("A/B & C", reserved=True)[0], 200)
        self.assertEqual(self.person("A/B & C")["reserved"], ["1"])
        status = json.loads(self.get(self.web + "/api/status?account=1")[1])
        self.assertEqual((status["connections"], status["seats"]["1"][0]["name"]), ({"1": 3}, "A/B & C"))
        self.assertEqual(self.send(f"{self.web}/api/people/{quote('A/B & C', safe='')}", "DELETE")[0], 200)
        self.assertIsNone(self.person("A/B & C"))
        self.assertIn("TV", self.devices())
        self.assertEqual(self.put("A/B & C", reserved=True)[0], 404)

    def test_writes_need_the_interface_header(self):
        for method, path in (("POST", "/api/people"), ("PUT", "/api/people/L"), ("DELETE", "/api/people/L")):
            self.assertEqual(self.send(self.web + path, method, {"name": "Léa"}, headers={"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.send(self.web + "/api/devices", "POST", {"name": "TV", "person": "Personne"})[0], 404)
        self.assertEqual(self.devices(), {})

    def test_history_remembers_the_device_after_a_rename(self):
        tv = self.device("TV")
        self.send(self.web + "/api/people", "POST", {"name": "Léa", "devices": [tv["id"]]})
        session = self.stack.streams.acquire(kind="live", item_id="42", client="ip", label="Arte", device="TV", device_id=tv["id"])
        session.started -= 60
        self.stack.streams.release(session)
        self.send(f"{self.web}/api/devices/{tv['id']}", "PUT", {"name": "Salon"})
        self.assertEqual([(r["label"], r["seconds"] >= 60) for r in self.person("Léa")["recent"]], [("Arte", True)])


if __name__ == "__main__":
    unittest.main()

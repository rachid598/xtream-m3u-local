"""Tests v3.46.0 : une connexion par personne, le reste en secours."""
from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path

from app import settings
from app.streams import EvictedRecently, LimitReached, StreamManager, _without_seat

from .helpers import StackTestCase

PEOPLE = [{"name": "Léa", "devices": ["lea1", "lea2"]}, {"name": "Tom", "devices": ["tom1", "tom2"]}]


class SeatStreamsTests(unittest.TestCase):
    """3 connexions : Léa, Tom, et une de secours."""

    def setUp(self):
        self.limit, self.people = 3, PEOPLE
        self.mgr = self.manager()
        self.n = 0

    def manager(self, takeover=True):
        return StreamManager(lambda p: self.limit if p == "1" else 1, takeover=takeover, reservation_for=lambda p: None,
                             seats_for=lambda p: self.people if p == "1" else [])

    def play(self, device, mgr=None, **more):
        self.n += 1
        session = (mgr or self.mgr).acquire(**{"kind": "live", "item_id": str(self.n), "client": f"ip-{device}", "provider": "1",
                                               "device": device, "device_id": device, **more})
        session.closed.set()
        session.started = self.n
        return session

    def alive(self, *sessions):
        return [self.mgr.is_active(s) for s in sessions]

    def test_second_screen_replaces_only_the_same_person(self):
        guest, tom, lea = self.play("tablette"), self.play("tom1"), self.play("lea1")
        self.assertEqual(self.alive(guest, tom, lea), [True] * 3)
        lea2 = self.play("lea2")
        self.assertEqual(self.alive(guest, tom, lea, lea2), [True, True, False, True])

    def test_a_person_never_takes_the_free_backup(self):
        lea, lea2 = self.play("lea1"), self.play("lea2")
        self.assertEqual(self.alive(lea, lea2), [False, True])
        self.assertEqual(self.mgr.count("1"), 1)

    def test_others_share_only_the_backup(self):
        first = self.play("tablette", priority="low")
        second = self.play("", client="ip-x", priority="high")          # appareil inconnu, même prioritaire
        self.assertEqual(self.alive(first, second), [False, True])
        lea, tom = self.play("lea1", priority="low"), self.play("tom1", priority="low")
        self.play("autre", priority="high")
        self.assertEqual(self.alive(lea, tom), [True, True])

    def test_zapping_and_device_priority(self):
        tv = self.play("lea1", priority="high")
        tv = self.play("lea1", priority="high")
        with self.assertRaises(LimitReached) as ctx:
            self.play("lea2")                                           # la TV « jamais coupée » le reste
        self.assertEqual((ctx.exception.person, ctx.exception.holder), ("Léa", tv))

    def test_without_takeover_nobody_is_cut(self):
        mgr = self.manager(takeover=False)
        self.play("lea1", mgr)
        self.play("lea1", mgr)                                          # zapping : toujours permis
        for device in ("lea2",):
            with self.assertRaises(LimitReached):
                self.play(device, mgr)
        self.play("tablette", mgr)
        with self.assertRaises(LimitReached) as ctx:
            self.play("autre", mgr)
        self.assertEqual(ctx.exception.args[0], 1)
        self.play("tom1", mgr)

    def test_no_backup_left(self):
        self.limit = 2
        with self.assertRaises(LimitReached) as ctx:
            self.play("tablette")
        self.assertTrue(ctx.exception.reserved_profile)
        self.assertEqual(self.alive(self.play("lea1"), self.play("tom1")), [True, True])

    def test_fewer_connections_than_people_goes_back_to_sharing(self):
        self.limit = 1
        self.assertIsNone(self.mgr.seats("1"))
        lea, tom = self.play("lea1"), self.play("tom1")
        self.assertEqual(self.alive(lea, tom), [False, True])

    def test_shared_channel_uses_one_connection(self):
        shared = self.play("lea1")
        shared.add_viewer(client="a", device="lea1", device_id="lea1")
        shared.add_viewer(client="b", device="tom1", device_id="tom1")
        lea2 = self.play("lea2")                                        # Tom garde la chaîne partagée
        self.assertEqual(self.alive(shared, lea2), [True, True])
        guest = self.play("tablette")
        self.assertEqual(self.alive(shared, lea2, guest), [True] * 3)

    def test_failover_to_this_subscription_respects_the_seats(self):
        lea = self.play("lea1")
        other = self.play("lea2", provider="2")
        self.assertFalse(self.mgr.move(other, "1"))
        guest = self.play("tablette", provider="3")
        self.assertTrue(self.mgr.move(guest, "1"))
        late = self.play("autre", provider="4")
        self.assertFalse(self.mgr.move(late, "1"))
        self.assertEqual(self.alive(lea, guest), [True, True])

    def test_new_sharing_applies_to_running_streams(self):
        self.people = []
        a, b, c = self.play("lea1"), self.play("lea2"), self.play("tablette")
        self.people = PEOPLE
        self.assertEqual(self.mgr.enforce_seats("1"), 1)
        self.assertEqual(self.alive(a, b, c), [False, True, True])
        self.assertEqual(self.mgr.enforce_seats("1"), 0)

    def test_random_use_always_respects_the_rule(self):
        """Une personne passe toujours, n'est jamais coupée par une autre, et la limite n'est jamais dépassée."""
        rnd = random.Random(7)
        owner = {d: p["name"] for p in PEOPLE for d in p["devices"]}
        for _ in range(1500):
            device = rnd.choice(["lea1", "lea2", "tom1", "tom2", "x", "y", ""])
            before = list(self.mgr._sessions.values())
            try:
                self.play(device)
            except (LimitReached, EvictedRecently):
                self.fail(f"refusé : {device}")
            cut = [owner.get(s.device_id, "") for s in before if s.cancelled.is_set()]
            self.assertLessEqual(set(cut), {owner.get(device, "")})
            now = [owner.get(s.device_id, "") for s in self.mgr._sessions.values()]
            self.assertEqual(len(now), len(set(now)))
            if rnd.random() < .3:
                self.mgr.release(rnd.choice(list(self.mgr._sessions.values())))

    def test_matching(self):
        self.assertEqual(_without_seat([{"A", "B"}, {"A"}, {""}], 1), 0)
        self.assertEqual(_without_seat([{"A", "B"}, {"A"}, {"B"}], 1), 1)
        self.assertEqual(_without_seat([{"A", ""}, {"A"}, {""}], 1), 1)


class SeatSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = settings.Settings(self.tmp.name)
        settings.install(self.store)
        self.addCleanup(settings.install, None)

    def test_saved_cleaned_and_forgotten(self):
        self.assertEqual(settings.seats(), {})
        settings.set_seats(2, [{"name": " Léa  B ", "devices": ["a", "a", "b", "../x"]}, {"name": "léa b", "devices": ["c"]},
                               {"name": "Tom", "devices": ["b", "d"]}, {"name": "Vide", "devices": []}])
        self.assertEqual(settings.seats_for("2"), [{"name": "Léa B", "devices": ["a", "b"]}, {"name": "Tom", "devices": ["d"]}])
        self.store.update({"tailscale_local": True})
        self.assertEqual(len(settings.Settings(self.tmp.name).get()["seats"]["2"]), 2)
        settings.forget_device("d")
        self.assertEqual([p["name"] for p in settings.seats_for(2)], ["Léa B"])
        settings.clear_reservations_for(2)
        self.assertEqual(settings.seats(), {})

    def test_damaged_file(self):
        for bad in ([], "x", {"2": "x"}, {"99": PEOPLE}, {"2": [1, {"name": "A"}, {"name": 3, "devices": "ab"}]}):
            (Path(self.tmp.name) / "settings.json").write_text(json.dumps({"seats": bad}), "utf-8")
            self.assertEqual(settings.Settings(self.tmp.name).get()["seats"], {})


class SeatApiTests(StackTestCase):
    def setUp(self):
        super().setUp()
        previous = settings.current()
        settings.install(settings.Settings(self.stack.config.data_dir))
        self.addCleanup(settings.install, previous)
        self.stack.streams._limit_for = lambda p: 3
        from unittest import mock
        patcher = mock.patch("app.web.WebHandler._provider_max_connections", return_value=3)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, **body):
        return self.send(self.stack.web_base + "/api/providers/1/mix", "PUT", body)

    def device(self, name):
        status, data = self.send(self.stack.web_base + "/api/devices", "POST", {"name": name, "playlist": ""})
        self.assertEqual(status, 201)
        return data

    def test_save_and_read(self):
        tv, phone = self.device("TV Léa"), self.device("TV Tom")
        people = [{"name": "Léa", "devices": [tv["id"]]}, {"name": "Tom", "devices": [phone["id"]]}]
        status, data = self.put(seats=people)
        self.assertEqual((status, data["seats"], data["reservation"], data["mixable"]), (200, people, None, True))
        _, raw, _ = self.get(self.stack.web_base + "/api/providers")
        self.assertEqual(json.loads(raw)["providers"][0]["seats"], people)
        # ancien formulaire : sans réservation il ne touche à rien, avec une réservation il remplace
        self.assertEqual(self.put(reservation=None)[1]["seats"], people)
        # appareil supprimé : la personne rend sa connexion
        self.send(f"{self.stack.web_base}/api/devices/{phone['id']}", "DELETE")
        self.assertEqual([p["name"] for p in settings.seats_for(1)], ["Léa"])
        _, data = self.put(reservation={"profile": "1", "count": 2})
        self.assertEqual((data["seats"], data["reservation"]), ([], {"profile": "1", "count": 2}))
        _, data = self.put(seats=people[:1], reservation=None)
        self.assertEqual((data["seats"], data["reservation"]), (people[:1], None))
        self.assertEqual(self.put(seats=[], reservation=None)[1]["seats"], [])

    def test_player_api_announces_one_connection(self):
        tv = self.device("TV Léa")
        url = f"{self.stack.proxy_base}/player_api.php?username={tv['username']}&password={tv['password']}"
        self.assertEqual(json.loads(self.get(url)[1])["user_info"]["max_connections"], "3")
        self.put(seats=[{"name": "Léa", "devices": [tv["id"]]}])
        self.assertEqual(json.loads(self.get(url)[1])["user_info"]["max_connections"], "1")

    def test_real_playback(self):
        """Vraies lectures HTTP : la 2ᵉ TV de Léa arrête sa 1ʳᵉ, Tom continue ; le 2ᵉ invité prend la place du 1ᵉʳ."""
        from urllib.request import urlopen
        tvs = {n: self.device(n) for n in ("Léa salon", "Léa chambre", "TV Tom")}
        self.put(seats=[{"name": "Léa", "devices": [tvs["Léa salon"]["id"], tvs["Léa chambre"]["id"]]},
                        {"name": "Tom", "devices": [tvs["TV Tom"]["id"]]}])

        def play(name, sid):
            d = tvs[name]
            response = urlopen(f"{self.stack.proxy_base}/live/{d['username']}/{d['password']}/{sid}.ts", timeout=10)
            self.addCleanup(response.close)
            self.assertTrue(response.read(512))
            return response

        play("TV Tom", 51)
        first = play("Léa salon", 50)
        self.assertEqual({s["device"] for s in self.stack.streams.list()}, {"TV Tom", "Léa salon"})
        play("Léa chambre", 60)
        self.assertEqual({s["device"] for s in self.stack.streams.list()}, {"TV Tom", "Léa chambre"})
        while first.read(65536):      # le flux de la 1ʳᵉ TV se termine vraiment
            pass

    def test_mistakes_are_explained_and_change_nothing(self):
        ids = [self.device(f"D{i}")["id"] for i in range(4)]
        cases = [([{"name": "", "devices": ids[:1]}], "prénom"), ([{"name": "A", "devices": []}], "appareil pour A"),
                 ([{"name": "A", "devices": ["inconnu"]}], "appareil pour A"), ("x", "invalide"), ([{"name": "A"}], "invalide"),
                 ([{"name": "A", "devices": ids[:1]}, {"name": "a", "devices": ids[1:2]}], "deux fois"),
                 ([{"name": "A", "devices": ids[:1]}, {"name": "B", "devices": ids[:1]}], "déjà à A"),
                 ([{"name": n, "devices": [d]} for n, d in zip("ABCD", ids)], "pas assez")]
        for seats, words in cases:
            status, data = self.put(seats=seats, mixable=True, aux=False)
            self.assertEqual(status, 400, seats)
            self.assertIn(words, data["error"])
        self.assertEqual((settings.seats(), settings.mixable()), ({}, set()))


if __name__ == "__main__":
    unittest.main()

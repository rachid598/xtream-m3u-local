"""Tests v4.1.0 : copies complètes, retour en arrière, copie avant mise à jour."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import backups, people, provider_store, restoration, settings
from app.backups import BackupManager
from app.custom import InvalidPlaylist, PlaylistStore
from app.devices import DeviceStore
from app.restoration import RestoreConflict, recover, restore

from .helpers import StackTestCase

FILES = ("playlists.json", "devices.json", "settings.json", "providers.json")
SECRET = "code-fournisseur-1"


class CompleteCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(settings.install, settings.current())
        self.addCleanup(provider_store.install, provider_store.current())
        self.root = Path(tmp.name)
        settings.install(settings.Settings(tmp.name))
        provider_store.install(provider_store.ProviderStore(tmp.name))
        self.store, self.devices, self.manager = PlaylistStore(tmp.name), DeviceStore(tmp.name), BackupManager(tmp.name)
        self.store.save({"name": "Salon", "slug": "salon", "category_ids": ["1"]})
        self.tv = self.devices.create("TV", "salon")
        self.add_provider("Deux", "http://deux.invalid")
        settings.current().update({"seats": {"1": [{"name": "Léa", "devices": [self.tv["id"]]}]}, "mixable": [1, 2],
                                   "public_hosts": ["tv.exemple.fr"], "epg_sources": ["https://exemple.fr/guide.xml"]})
        self.copy = self.manager.create(self.store, self.devices, reason="manual")["name"]
        self.before = self.state()

    def add_provider(self, name, url):
        return provider_store.current().add(name=name, url=url, username="moi", password=SECRET, reserved={1})

    def state(self):
        return {n: json.loads((self.root / n).read_text("utf-8")) if (self.root / n).exists() else None for n in FILES}

    def change_everything(self):
        self.store.save({"name": "Autre", "slug": "autre", "category_ids": ["2"]})
        self.store.delete("salon")
        self.devices.delete(self.tv["id"])
        self.devices.create("Nouvelle TV", "autre")
        people.delete("Léa")
        settings.current().update({"mixable": [], "public_hosts": [], "people": [{"name": "Tom", "devices": []}]})
        provider_store.current().delete(2)
        self.add_provider("Trois", "http://trois.invalid")

    def go_back(self, name=None, **kw):
        return restore(self.manager, self.store, self.devices, {"name": name or self.copy, "exact": True, **kw}, local=True)

    def test_everything_comes_back_and_the_return_itself_can_be_undone(self):
        self.change_everything()
        changed = self.state()
        plan = self.go_back(dry_run=True)
        self.assertEqual(self.state(), changed)
        self.assertNotIn(SECRET, json.dumps(plan))
        self.assertEqual([(r["name"], r["action"]) for r in plan["people"]], [("Léa", "added"), ("Tom", "removed")])
        self.assertEqual([(r["name"], r["action"]) for r in plan["providers"]], [("Deux", "updated")])
        with self.assertRaises(RestoreConflict):
            self.go_back()                                       # sans la confirmation du plan : rien
        self.go_back(revision=plan["revision"])
        self.assertEqual(self.state(), self.before)
        self.assertEqual(people.listing()[0]["name"], "Léa")     # relu sans redémarrer
        self.assertEqual(provider_store.current().list()[0]["name"], "Deux")
        self.assertTrue(self.go_back(dry_run=True)["same"])
        undo = next(b["name"] for b in self.manager.list() if b["reason"] == "pre-restore")
        self.go_back(undo, revision=self.go_back(undo, dry_run=True)["revision"])
        self.assertEqual(self.state(), changed)

    def test_a_file_absent_from_the_copy_is_removed(self):
        for name in ("settings.json", "providers.json"):
            (self.root / name).unlink()
        empty = self.manager.create(self.store, self.devices)["name"]
        self.add_provider("Deux", "http://deux.invalid")
        settings.current().update({"mixable": [1]})
        self.go_back(empty, revision=self.go_back(empty, dry_run=True)["revision"])
        self.assertFalse((self.root / "settings.json").exists() or (self.root / "providers.json").exists())
        self.assertEqual((settings.people(), provider_store.current().list()), ([], []))

    def test_any_change_after_the_plan_is_noticed(self):
        self.change_everything()
        revision = self.go_back(dry_run=True)["revision"]
        settings.current().update({"people": [{"name": "Zoé", "devices": []}]})
        with self.assertRaises(RestoreConflict):
            self.go_back(revision=revision)

    def test_a_cut_at_any_moment_never_leaves_a_mix(self):
        self.change_everything()
        changed = self.state()
        revision = self.go_back(dry_run=True)["revision"]
        real = os.replace
        for stop in range(1, 6):
            calls = []

            def cut(src, dst):
                if ".restore-pending" in str(src) or ".restore-pending" in str(dst):
                    calls.append(dst)
                    if len(calls) == stop:
                        raise KeyboardInterrupt
                return real(src, dst)
            with self.subTest(stop=stop), mock.patch.object(restoration.os, "replace", cut):
                with self.assertRaises(KeyboardInterrupt):
                    self.go_back(revision=revision)
            recover(self.root)
            self.assertIn(self.state(), (changed, self.before))
            self.assertEqual(self.state(), changed)

    def test_secrets_stay_private(self):
        path = self.manager.root / self.copy
        self.assertIn(SECRET, path.read_text("utf-8"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(SECRET, json.dumps(self.manager.list()))
        self.change_everything()
        self.go_back(revision=self.go_back(dry_run=True)["revision"])
        self.assertEqual((self.root / "providers.json").stat().st_mode & 0o777, 0o600)

    def test_old_or_damaged_copies(self):
        path = self.manager.root / self.copy
        data = json.loads(path.read_text("utf-8"))
        for private in (None, {"settings.json": None}, {"settings.json": [], "providers.json": None},
                        {"settings.json": None, "providers.json": {"providers": ["x"]}}):
            data["private"] = private
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(InvalidPlaylist):
                self.go_back(dry_run=True)
        self.assertEqual(self.state(), self.before)
        self.assertFalse(next(b for b in self.manager.list() if b["name"] == self.copy)["complete"] is True and private is None)
        restore(self.manager, self.store, self.devices, {"name": self.copy, "mode": "merge"}, local=True)  # partie connue : reprise possible

    def test_damaged_settings_do_not_stop_playlist_copies(self):
        (self.root / "settings.json").write_text("{", encoding="utf-8")
        with self.assertLogs("xtream-m3u-local.backups", "WARNING"):
            meta = self.manager.create(self.store, self.devices)
        self.assertEqual((meta["playlists"], meta["complete"]), (1, False))
        with self.assertRaises(RuntimeError):
            self.go_back(dry_run=True)

    def test_automatic_copies_do_not_push_out_the_others(self):
        for _ in range(10):
            self.manager.create(self.store, self.devices, reason="auto")
        self.manager.create(self.store, self.devices, reason="update")
        rows = [b["reason"] for b in self.manager.list()]
        self.assertEqual((rows.count("auto"), rows.count("update"), rows.count("manual")), (7, 1, 1))

    def test_one_copy_per_new_version(self):
        self.assertEqual(self.manager.before_update(self.store, self.devices)["reason"], "update")
        self.assertIsNone(self.manager.before_update(self.store, self.devices))
        with mock.patch.object(backups, "__version__", "9.0.0"):
            self.assertEqual(self.manager.before_update(self.store, self.devices)["version"], "9.0.0")
        with tempfile.TemporaryDirectory() as fresh:
            self.assertIsNone(BackupManager(fresh).before_update(PlaylistStore(fresh), DeviceStore(fresh)))
            self.assertFalse((Path(fresh) / "backups").exists())

    def test_the_state_before_a_series_of_changes_is_kept(self):
        self.assertIsNone(self.manager.before_change(self.store, self.devices))     # déjà dans la dernière copie
        people.delete("Léa")
        now = self.state()
        name = self.manager.before_change(self.store, self.devices)["name"]
        self.assertIsNone(self.manager.before_change(self.store, self.devices))     # au plus une par heure
        self.change_everything()
        self.go_back(name, revision=self.go_back(name, dry_run=True)["revision"])
        self.assertEqual(self.state(), now)

    def test_downloaded_file_brings_people_back_on_request(self):
        file = {"playlists": self.store.list(), "devices": self.devices.export(), "sharing": restoration.sharing(self.root)}
        self.assertEqual(set(file["sharing"]), set(restoration.SHARING))
        self.change_everything()
        body = {"backup": file, "mode": "replace", "device_mode": "replace"}
        kept = restore(self.manager, self.store, self.devices, {**body, "dry_run": True})
        self.assertNotIn("people", kept)
        body["sharing_mode"] = "replace"
        revision = restore(self.manager, self.store, self.devices, {**body, "dry_run": True})["revision"]
        restore(self.manager, self.store, self.devices, {**body, "revision": revision})
        self.assertEqual(people.listing(), [{"name": "Léa", "devices": [self.tv["id"]], "reserved": ["1"]}])
        self.assertEqual(provider_store.current().list()[0]["name"], "Trois")   # les abonnements restent ceux d'ici
        self.assertEqual(settings.public_hosts(), [])                             # l'accès à distance aussi


class CompleteCopyApiTests(StackTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(settings.install, settings.current())
        settings.install(settings.Settings(self.tmp.name))
        self.web = self.stack.web_base

    def test_download_never_contains_the_private_part(self):
        self.send(self.web + "/api/people", "POST", {"name": "Léa"})
        data = json.loads(self.get(self.web + "/api/backup")[1])
        self.assertEqual(data["sharing"]["people"], [{"name": "Léa", "devices": []}])
        self.assertNotIn("private", data)

    def test_a_mistaken_deletion_can_always_be_undone(self):
        self.send(self.web + "/api/people", "POST", {"name": "Léa"})
        self.send(self.web + "/api/people", "POST", {"name": "Tom"})                 # après la copie de l'heure
        manager = backups.BackupManager(self.tmp.name)                               # le lendemain
        old = backups.current()
        self.addCleanup(backups.install, old)
        backups.install(manager)
        self.send(self.web + "/api/playlists/preview", "POST", {"category_ids": ["1"]})
        count = len(manager.list())
        self.send(self.web + "/api/people/Tom", "DELETE")
        self.assertEqual(len(manager.list()), count + 1)
        self.assertEqual([p["name"] for p in manager.read(manager.list()[0]["name"])["private"]["settings.json"]["people"]],
                         ["Léa", "Tom"])

    def test_going_back_stops_a_device_that_no_longer_exists(self):
        self.send(self.web + "/api/backups", "POST", {})
        name = json.loads(self.get(self.web + "/api/backups")[1])["backups"][0]["name"]
        device = self.send(self.web + "/api/devices", "POST", {"name": "TV"})[1]
        self.send(self.web + "/api/people", "POST", {"name": "Léa", "devices": [device["id"]]})
        session = self.stack.streams.acquire(kind="live", item_id="42", client="ip", device="TV", device_id=device["id"])
        url = self.web + "/api/backups/restore"
        plan = self.send(url, "POST", {"name": name, "exact": True, "dry_run": True})[1]
        self.assertEqual(self.stack.streams.list()[0]["id"], session.id)
        self.assertEqual(self.send(url, "POST", {"name": name, "exact": True})[0], 409)
        self.assertEqual(self.send(url, "POST", {"name": name, "exact": True, "revision": plan["revision"]})[0], 200)
        self.assertEqual(self.stack.streams.list(), [])
        self.assertEqual(json.loads(self.get(self.web + "/api/people")[1])["people"], [])


if __name__ == "__main__":
    unittest.main()

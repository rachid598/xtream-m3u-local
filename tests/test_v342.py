"""Régressions 3.42.0. Aucun accès à un abonnement réel."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.backups import BackupManager
from app.builder import add_favorites
from app.custom import PlaylistStore, InvalidPlaylist
from app.devices import DeviceStore
from app.restoration import RestoreConflict, recover, restore
from app.web import WebHandler
from .helpers import StackTestCase
from .test_builder import StubAPI, ch

SALON = {"name": "Salon", "slug": "salon", "category_ids": ["1"]}
BED = {"name": "Chambre", "slug": "chambre", "category_ids": ["2"]}
TV = {"name": "TV Chambre", "playlist": "chambre", "username": "chambre", "password": "test_only_1"}
FILE = {"format": 1, "playlists": [BED], "devices": {"devices": [TV]}}


class Restoration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = PlaylistStore(tmp.name)
        self.devices = DeviceStore(tmp.name)
        self.manager = BackupManager(tmp.name)
        self.store.save(SALON)
        self.salon = self.devices.create("TV Salon", "salon")
        self.devices.set_require_token(True)

    def run_import(self, **kw):
        return restore(self.manager, self.store, self.devices, {"backup": FILE, **kw})

    def test_merge_legacy_keeps_local_settings_and_urls(self):
        self.devices.update(self.salon["id"], {"paused": True, "priority": "high"})
        before = self.devices.list()[0]
        self.run_import(include_devices=True)
        self.assertEqual(self.devices.list()[0], before)
        self.assertEqual(self.devices.list()[1]["password"], TV["password"])
        self.assertTrue(self.devices.require_token)
        self.assertEqual([p["slug"] for p in self.store.list()], ["salon", "chambre"])

    def test_conflicts_keep_current_codes(self):
        for field in ("username", "password", "id"):
            with self.subTest(field=field):
                raw = {**FILE, "devices": {"devices": [{**TV, field: self.salon[field]}]}}
                preview = self.run_import(backup=raw, include_devices=True, dry_run=True)
                self.assertEqual(preview["conflicts"], [TV["name"]])
                self.run_import(backup=raw, include_devices=True)
                self.assertEqual(self.devices.list(), [self.salon])

    def test_simulation_is_read_only_and_redacted(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        p = self.run_import(mode="replace", device_mode="replace", dry_run=True)
        self.assertEqual(p["devices"][1]["action"], "removed")
        self.assertEqual(p["playlists"][0]["action"], "added")
        self.assertTrue(p["token_changed"])
        for secret in (self.salon["password"], TV["password"], "username", "password"):
            self.assertNotIn(secret, json.dumps(p))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})
        with self.assertRaises(RestoreConflict):
            self.run_import(mode="replace", device_mode="replace")
        self.run_import(mode="replace", device_mode="replace", revision=p["revision"])
        self.assertEqual([d["name"] for d in self.devices.list()], ["TV Chambre"])

    def test_missing_reference_must_be_resolved(self):
        p = self.run_import(mode="replace", dry_run=True)
        self.assertEqual(p["detached"], [0])
        with self.assertRaises(RestoreConflict):
            self.run_import(mode="replace", revision=p["revision"])
        args = {"mode": "replace", "assignments": {"0": "chambre"}}
        p = self.run_import(**args, dry_run=True)
        self.assertFalse(p["detached"])
        self.run_import(**args, revision=p["revision"])
        self.assertEqual(self.devices.list(), [{**self.salon, "playlist": "chambre"}])

    def test_stale_preview_cannot_overwrite_an_edit(self):
        p = self.run_import(dry_run=True)
        self.store.save({**SALON, "name": "Nouveau"}, update_slug="salon")
        with self.assertRaises(RestoreConflict):
            self.run_import(revision=p["revision"])
        self.assertEqual(self.store.list()[0]["name"], "Nouveau")
        self.assertFalse(self.manager.list())

    def test_missing_list_and_empty_replace(self):
        self.manager.root.mkdir()
        name = "backup-20260101-010203.json"
        (self.manager.root / name).write_text('{"format": 1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            restore(self.manager, self.store, self.devices, {"name": name}, local=True)
        for value in (None, {}, "", 0):
            with self.assertRaises(InvalidPlaylist):
                self.run_import(backup={"playlists": value}, mode="replace")
        args = {"mode": "replace", "device_mode": "replace",
                "backup": {"playlists": [], "devices": {"devices": []}}}
        with self.assertRaises(RestoreConflict):
            self.run_import(**args)
        self.assertEqual(len(self.store.list()), 1)
        p = self.run_import(**args, dry_run=True)
        self.run_import(**args, revision=p["revision"])
        self.assertFalse(self.store.list())
        self.assertFalse(self.devices.list())

    def test_no_copy_no_import(self):
        for value in (None, {"name": "backup-20260101-112233.json"}, OSError("simulé")):
            with patch.object(self.manager, "create", side_effect=[value]), self.assertRaises(RuntimeError):
                self.run_import()
            self.assertEqual(len(self.store.list()), 1)
        with patch.object(self.manager, "read", return_value={"playlists": []}), self.assertRaises(RuntimeError):
            self.run_import()
        self.assertEqual(len(self.store.list()), 1)

    def test_stage_write_error_does_not_change_live_files(self):
        with patch.object(DeviceStore, "_write", side_effect=RuntimeError("simulé")), self.assertRaises(RuntimeError):
            self.run_import(device_mode="merge")
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.devices.list(), [self.salon])

    def interrupt(self, error):
        rename = os.replace

        def fail_second(source, target):
            if Path(target) == self.root / "devices.json" and Path(source).name == "devices.json":
                self.assertEqual(len(self.store.list()), 2)
                raise error
            return rename(source, target)

        with patch("os.replace", side_effect=fail_second), self.assertRaises(type(error)):
            self.run_import(device_mode="merge")

    def test_rollback_after_second_rename_failure(self):
        self.interrupt(OSError("simulé"))
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.devices.list(), [self.salon])
        self.assertFalse((self.root / ".restore-pending").exists())

    def test_recover_after_process_interruption(self):
        self.interrupt(SystemExit())
        self.assertTrue((self.root / ".restore-pending").exists())
        recover(self.root)
        recover(self.root)
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.devices.list(), [self.salon])

    def test_last_valid_backup_survives(self):
        self.store.save(BED)
        self.store.path.write_text("{", encoding="utf-8")
        self.store.save({**SALON, "name": "Nouveau"}, update_slug="salon")
        self.assertEqual(self.store.list()[0]["name"], "Nouveau")
        self.assertEqual(self.store._read(self.root / "playlists.json.bak")[0]["name"], "Salon")

    def test_rotation_same_second(self):
        with patch("app.backups.time.time", return_value=1767265200):
            for i in range(1, 13):
                self.manager.create(self.store, reason=str(i))
        self.assertEqual([r["reason"] for r in self.manager.list()], list(map(str, range(12, 5, -1))))


class Preview(unittest.TestCase):
    def preview(self, items, **options):
        handler = object.__new__(WebHandler)
        cats = {r["category_id"]: "Groupe " + r["category_id"] for r in items}
        handler.api = StubAPI(items, cats)
        handler.read_payload = lambda: {**SALON, "category_ids": list(cats), **options}
        handler.json = lambda code, data: (code, data)
        code, result = handler.playlist_preview()
        self.assertEqual(code, 200, result)
        return result

    def test_search_and_page_after_limits(self):
        items = [ch(i, f"Chaîne {i:04d}", str((i - 1) // 121 + 1)) for i in range(1, 1599)]
        data = self.preview(items)
        self.assertEqual(sum(len(g["items"]) for g in data["groups"]), 1500)
        self.assertEqual(len(data["groups"][0]["items"]), 120)
        for number in (121, 1598):
            result = self.preview(items, preview_query=f"chaine {number:04d}", preview_kind="live")
            self.assertEqual(result["matches"], 1)
            self.assertEqual(result["groups"][0]["items"][0]["id"], str(number))
        page = self.preview(items, preview_group="1", preview_offset=120)
        self.assertEqual([r["id"] for r in page["groups"][0]["items"]], ["121"])
        self.assertEqual(self.preview(items, preview_kind="vod")["matches"], 0)

    def test_one_favorite_per_stream_and_distinct_episodes(self):
        groups = [{"id": name, "name": name, "match": "exact", "patterns": ["Sport 1"]}
                  for name in ("sport", "match")]
        data = self.preview([ch(44, "Sport 1")], favorites=["44"], custom_groups=groups, multi_groups=True)
        self.assertEqual([g["total"] for g in data["groups"]], [1, 1, 1])
        episodes = [({"kind": "episode", "series_id": "8", "stream_id": n}, "g") for n in ("1", "2")]
        self.assertEqual(len(add_favorites(episodes, {}, {"favorites": ["series:8"]})), 4)


class RestoreHttp(StackTestCase):
    def test_legacy_and_snapshot_from_http(self):
        self.create(SALON)
        device = self.stack.devices.create("TV Salon", "salon")
        url = self.stack.web_base
        address = self.stack.proxy_base + "/p/salon.m3u"
        expected = self.get(address)[1]
        self.assertIn(b"#EXTM3U", expected)
        status, snap = self.send(url + "/api/backups", "POST")
        self.assertEqual(status, 201)
        for path, body in (("/api/restore", {"backup": FILE, "include_devices": True}),
                           ("/api/backups/restore", {"name": snap["created"]["name"], "mode": "merge"})):
            status, plan = self.send(url + path, "POST", {**body, "dry_run": True})
            self.assertEqual(status, 200, plan)
            status, res = self.send(url + path, "POST", {**body, "revision": plan["revision"]})
            self.assertEqual(status, 200, res)
            self.assertEqual(self.get(address)[1], expected)
            self.assertEqual(self.stack.devices.find_by_token(device["password"])["id"], device["id"])

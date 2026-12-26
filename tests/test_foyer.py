"""Le classement des appareils, les listes et les places restent indépendants."""
from __future__ import annotations

import json
from unittest.mock import patch

from app import foyer, settings
from app.providers import encode
from app.xtream_emu import XtreamEmulator
from .helpers import StackTestCase


class FoyerTests(StackTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(settings.install, settings.current())
        settings.install(settings.Settings(self.tmp.name))
        self.base = self.stack.web_base
        self.endpoint = self.base + "/api/foyer"

    def post(self, **body):
        return self.send(self.endpoint, "POST", {"revision": 0, **body})

    def test_explicit_opt_in_and_return(self):
        def html(path):
            return self.get(self.base + path)[1]
        self.assertNotIn(b"foyer.js", html("/"))
        self.assertIn(b"foyer.js", html("/?ui=5"))
        self.assertEqual(self.post(enabled=True)[0], 200)
        self.assertIn(b"foyer.js", html("/"))
        self.assertNotIn(b"foyer.js", html("/?ui=2"))
        self.assertEqual(self.post(enabled=False)[0], 400)
        self.assertEqual(self.post(revision=1, enabled=False)[0], 200)
        self.assertNotIn(b"foyer.js", html("/"))

    def test_no_write_without_header(self):
        self.assertEqual(self.send(self.endpoint, "POST", {"enabled": True, "revision": 0}, headers={})[0], 403)
        self.assertFalse(foyer.enabled())

    def test_separate_reservations_and_playlists_under_one_name(self):
        for slug in ("clair", "matin"):
            self.create({"name": slug, "slug": slug, "category_ids": ["1"]})
        a, b = [self.stack.devices.create("Écran " + s, s) for s in ("clair", "matin")]
        seat = [{"name": "Ancienne fiche", "devices": [a["id"]]}]
        settings.set_seats(1, seat)
        devices, lists = self.stack.devices.export(), self.stack.store.list()
        rows = [dict(id=d["id"], playlist=d["playlist"], name="Alex") for d in (a, b)]
        self.assertEqual(self.post(assign=rows)[0], 200)
        self.assertEqual(settings.seats_for(1), seat)
        self.assertEqual(self.stack.devices.export(), devices)
        self.assertEqual(self.stack.store.list(), lists)
        settings.current().update({"logo_proxy": True})
        cfg = json.loads(self.get(self.endpoint)[1])
        self.assertEqual(cfg["labels"], {a["id"]: "Alex", b["id"]: "Alex"})
        self.assertEqual(cfg["routes"], {})
        self.assertNotIn(a["password"], str(cfg))

    def test_no_downgrade_on_incomplete_or_invalid_order(self):
        self.create(dict(name="Clair", slug="clair", category_ids=["1"], provider="1"))
        d = self.stack.devices.create("Écran", "clair")
        row = dict(id=d["id"], playlist="clair", name="Alex")
        for bad in (dict(order=[]), dict(order=["2"]), dict(order=["1", "1"]), dict(playlist="absent")):
            self.assertEqual(self.post(assign=[{**row, **bad}])[0], 400)
        self.assertEqual(self.post(assign=[row, row])[0], 400)
        self.assertEqual(foyer.current(), {})

    def test_lost_channel_prevents_all_writes(self):
        self.create(dict(name="Clair", slug="clair", category_ids=["1"], provider="1"))
        row = dict(id="new", name="Alex", tv="Télé", playlist="clair", order=["1"])
        items = [({"name": "Actualité", "stream_id": encode(2, 1)}, "g")]
        with patch.object(XtreamEmulator, "entries", return_value=(items, {}, {})):
            status, body = self.post(assign=[row])
        self.assertEqual(status, 400)
        self.assertIn("Actualité", body["error"])
        self.assertFalse(self.stack.devices.list())
        self.assertEqual(foyer.current(), {})

    def test_rollback_new_tv(self):
        self.create(dict(name="Clair", slug="clair", category_ids=["1"]))
        with patch.object(settings.current(), "update", side_effect=OSError):
            status, _ = self.post(assign=[dict(id="new", name="Alex", tv="Télé", playlist="clair")])
        self.assertEqual(status, 500)
        self.assertFalse(self.stack.devices.list())

    def test_recheck_device_and_playlist_for_every_plan(self):
        ids = ["9", encode(2, 32), encode(3, 32)]
        settings.set_mixable(2, True)
        settings.current().update({"foyer": {"labels": {}, "routes": {"tv": {"order": ["2", "1"], "playlist": "clair"}}}})
        d = {"id": "tv", "playlist": "clair"}
        saved = {"provider": "1", "mix": True, "failover": True}
        self.assertEqual(foyer.filter_plan(d, ids, saved), [ids[1], ids[0]])
        self.assertEqual(foyer.filter_plan({**d, "id": "autre"}, ids, saved), ids)
        settings.set_mixable(2, False)
        self.assertEqual(foyer.filter_plan(d, ids, saved), ["9"])

    def test_supplement_never_appears_on_another_screen(self):
        class Api:
            def catalog(self, **kwargs):
                return ([dict(name="News HD", stream_id=encode(2, i), category_id="1") for i in [3, 4]] +
                        [dict(name="Film", stream_id=encode(2, 8), category_id="1")], {})
            def lookup(self, *args):
                return dict(stream_id="7", name="News HD", category_id="1")
        saved = dict(mix=True, provider="1", failover=True, dedupe=True, failover_any_category=True,
                     excluded_stream_ids=[encode(2, 4)])
        settings.current().update({"foyer": {"labels": {}, "individual": [2], "routes": {
            "tv": {"order": ["2", "1"], "playlist": "clair"}}}})
        def result(key):
            return foyer.filter_plan(dict(id=key, playlist="clair"), ["7"], saved, Api(), dict(stream_id="7"))
        self.assertEqual(result("tv"), [encode(2, 3), "7"])
        self.assertEqual(result("autre"), ["7"])
        saved["mix"] = False
        self.assertEqual(result("tv"), ["7"])
        saved["mix"] = True
        foyer.register(2, False)
        self.assertEqual(result("tv"), ["7"])

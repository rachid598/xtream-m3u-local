"""Scénarios locaux. Aucun appel à un abonnement réel."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import builder, settings, secours
from app.providers import decode, encode
from app.streams import LiveHub, StreamManager
from app.xtream_emu import XtreamEmulator
from .helpers import StackTestCase
from .test_playback_audit import Blocks


class Catalog:
    indices = [1, 2, 3, 5]
    apis = [SimpleNamespace(config=SimpleNamespace(xtream_url="http://localhost:" + str(i)))
            for i in indices]

    def __init__(self):
        self.items, self.cats = [], {}

    def add(self, provider, sid, name, epg="", category="FRANCE HD", cid=1):
        key = encode(provider, cid)
        self.cats[key] = category
        sid = encode(provider, sid)
        self.items.append(dict(stream_id=sid, category_id=key, category_ids=[key],
                               name=name, epg_id=epg, logo=""))
        return sid

    def catalog(self, **kw):
        return self.items, self.cats

    def catalog_key(self, kind):
        return (id(self), 1)

    def provider_of(self, sid):
        return str(decode(sid)[0])


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.api = Catalog()
        self.saved = dict(slug="test", provider="1", mix=True, dedupe=True, failover=True,
                          failover_any_category=True, category_ids=["1"], hq_logos=False)
        self.device = {"playlist": "test"}
        self.emu = XtreamEmulator(self.api, SimpleNamespace(get=lambda slug: self.saved), None)
        self.grants = patch.object(settings, "mixable", return_value={"2", "5"}).start()
        self.addCleanup(patch.stopall)

    def plan(self, sid="10"):
        return self.emu.stream_plan(self.device, sid, accept_pin=True)[0]

    def test_limit_is_applied_after_provider_priority_and_respects_pins(self):
        self.api.add(1, 10, "Sport 1 FHD")
        for i in range(11, 23):
            self.api.add(1, i, "Sport 1 HD")
        candidate = self.api.add(2, 25, "Sport 1 SD")
        self.api.add(3, 26, "Sport 1 FHD")
        plan = self.plan()
        self.assertEqual(len(plan), 9)
        self.assertEqual(plan[:2], ["10", candidate])
        self.assertNotIn(encode(3, 26), plan)
        self.saved.update(item_pinned={"10": "18"}, item_names={"10": "Ma chaîne"}, item_numbers={"10": "7"})
        row = self.emu.entries(self.device, "live")[0][0][0]
        self.assertEqual((row["stream_id"], row["name"], row["num"], row["pinned_stream"]),
                         ("10", "Ma chaîne", "7", "18"))
        self.assertEqual(self.plan("18"), self.plan())
        self.assertIn(candidate, self.plan())
        self.assertEqual(self.plan("19"), [])

    def test_mix_and_exclusions_are_rechecked_even_when_playlist_is_cached(self):
        self.api.add(1, 10, "C STAR HD")
        alt = self.api.add(2, 11, "CSTAR FHD", "CStar.fr")
        forbidden = self.api.add(3, 12, "CSTAR FHD", "CStar.fr")
        self.api.add(5, 13, "CSTAR HITS HD", "CStar.fr")
        self.api.add(2, 14, "CSTAR +1 HD", "CStar.fr")
        self.api.add(2, 15, "CSTAR SD", "Autre.fr")
        self.assertEqual(self.plan(), ["10", alt])
        self.assertEqual(self.plan(forbidden), [])
        self.saved.update(mix=False)
        self.assertEqual(self.plan(), ["10"])
        self.saved.update(mix=True, excluded_stream_ids=[alt], item_pinned={"10": alt})
        self.assertEqual(self.plan(), ["10"])
        self.assertEqual(self.plan(alt), [])
        self.saved.update(excluded_stream_ids=[], item_pinned={})
        self.grants.return_value = None
        self.assertIn(forbidden, self.plan())
        self.grants.return_value = set()
        self.assertEqual(self.plan(), ["10"])

    def test_no_expansion_without_permission(self):
        self.api.add(1, 10, "FranceInfo HD")
        self.api.add(1, 11, "France Info SD", "franceinfo.fr", cid=2)
        self.api.add(2, 12, "France Info HD", "franceinfo.fr")
        self.saved.update(failover_any_category=False)
        self.assertEqual(self.plan(), ["10"])
        self.api.add(1, 13, "France Info HD", "franceinfo.fr")
        self.saved.update(item_numbers={"10": "4"})
        self.assertEqual(self.plan(), ["10", "13"])
        for flag in ("failover", "dedupe"):
            self.saved.update(dedupe=True, failover=True, failover_any_category=True)
            self.saved[flag] = False
            self.assertEqual(self.plan(), ["10"])

    def test_language_number_guide_and_uhd(self):
        self.api.add(1, 10, "BE: PLAY SPORTS 2 (WALLONIE)", category="BE| SPORT")
        def sport(sid, name="PLAY SPORTS 2 HD", guide="playsports2.be", **kw):
            return self.api.add(2, sid, name, guide, kw.get("category", "BELGIQUE FR | OTT"), cid=sid)
        sport(11, guide="playsports3.be")
        sport(12, category="BELGIQUE NL")
        sport(13, "BE-NL|PLAY SPORTS 2 HD")
        sport(14, "PLAY SPORTS 1 HD")
        sport(15, "PLAY SPORTS 2 4K")
        sport(16, guide="")
        correct = sport(17)
        self.saved["uhd"] = "never"
        self.assertEqual(self.plan(), ["10", correct])

    def test_same_server_and_mirror_after_independent_provider(self):
        mirrored, independent, same_host = encode(2, 42), encode(5, 9), encode(3, 10)
        hosts = {"1": "a", "2": "b", "3": "a", "5": "c"}
        ids = ["42", same_host, "43", mirrored, independent, independent]
        self.assertEqual(secours.prioritize("42", ids, hosts), [independent, mirrored, same_host, "43"])
        self.assertEqual(secours.prioritize("42", ids, hosts, cooled={independent}, last={mirrored}),
                         [same_host, "43", mirrored, independent])

    def test_ts_and_hls_share_only_the_same_plan(self):
        manager = StreamManager(lambda p: 8)
        hub = LiveHub(manager)
        wide = ("a", "1", "42", ("42", "43"))
        narrow = ("b", "1", "42", ("42",))
        for scope in (wide, narrow):
            session = manager.acquire(kind="live", item_id="42", client=scope[0], playback_scope=scope)
            hub.register("42", Blocks([]), session, client=scope[0])
        for scope in (wide, narrow):
            pump, _ = hub.try_join("42", client="third", playback_scope=scope)
            self.assertEqual(pump.session.playback_scope, scope)
        self.assertIsNone(hub.try_join("42", client="fourth"))
        args = dict(kind="hls", item_id="42", client="viewer", virtual=True)
        s = manager.acquire(**args, playback_scope=wide)
        self.assertIsNone(manager.try_join_hls("42", client="other", playback_scope=narrow))
        self.assertIs(s, manager.try_join_hls("42", client="other", playback_scope=wide))
        self.assertIsNot(s, manager.acquire(**args, playback_scope=narrow))


class ScopedTests(StackTestCase):
    def viewer(self, slug, sid):
        self.stack.store.save(dict(name=slug, slug=slug, provider="1", included_stream_ids=[sid],
                                   dedupe=True, failover=True))
        return self.stack.devices.create(slug, playlist=slug)

    def test_scoped_urls_do_not_add_alternates_and_old_handles_expire(self):
        a, b = self.viewer("first", "42"), self.viewer("second", "43")
        def fetch(path, device):
            return self.get(self.stack.proxy_base + path + "?token=" + device["password"])
        status, body, _ = fetch("/hls/42,43.m3u8", a)
        self.assertEqual(status, 200)
        self.assertEqual(self.stack.streams.list()[0]["playback"]["total"], 1)
        variant = next(line for line in body.decode().splitlines() if line.startswith("/hls/v/")).split("?")[0]
        self.assertEqual(fetch(variant, a)[0], 200)
        self.assertEqual(fetch(variant, b)[0], 404)
        self.assertEqual(fetch("/hls/42.m3u8", b)[0], 404)
        self.assertEqual(fetch("/hls/43,42.m3u8", b)[0], 502)
        self.assertEqual(fetch("/stream/42.ts", b)[0], 404)
        self.assertNotEqual(self.get(self.stack.proxy_base + "/stream/43.ts?alt=42&token=" + b["password"])[0], 200)
        self.stack.devices.update(a["id"], {"playlist": "second"})
        self.assertEqual(fetch(variant, a)[0], 404)

    def test_changed_rights_checked_on_reopen_and_xtream(self):
        dev = self.viewer("first", "42")
        self.viewer("second", "43")
        handler = self.stack.proxy.RequestHandlerClass
        relay = object.__new__(handler)
        relay.request_device = dev
        ids, _ = relay._live_plan(dev, "42")
        self.assertEqual(ids, ["42"])
        s = self.stack.streams.acquire(kind="live", item_id="42", client="tv", device_id=dev["id"],
                                       playback_scope=relay.playback_scope)
        self.assertTrue(relay._still_allowed(s, "42"))
        self.assertFalse(relay._still_allowed(s, "43"))
        self.stack.devices.update(dev["id"], {"playlist": "second"})
        self.assertFalse(relay._still_allowed(s, "42"))
        for ext in ("ts", "m3u8"):
            url = self.stack.proxy_base + "/live/{username}/{password}/42.".format(**dev) + ext
            self.assertEqual(self.get(url)[0], 404)

    def test_scoped_recovery_follows_the_playlist_for_both_transports(self):
        catalog = Catalog()
        catalog.add(1, 43, "FranceInfo FHD")
        catalog.add(1, 42, "France Info HD", "franceinfo.fr", cid=2)
        draft = dict(name="Test", slug="test", category_ids=["1"], provider="1",
                     dedupe=True, failover=True, failover_any_category=True)
        self.stack.store.save(draft)
        dev = self.stack.devices.create("Test", playlist="test")
        base = self.stack.proxy_base
        token = "?token=" + dev["password"]
        with patch.object(self.stack.api, "catalog", catalog.catalog):
            # La première version ne fonctionne pas chez le fournisseur de test.
            status, body, _ = self.get(base + "/hls/43,99.m3u8" + token)
            self.assertEqual(status, 200)
            self.assertIn(b"/hls/v/", body)
            self.assertEqual(self.stack.streams.list()[0]["playback"]["version"], 2)
            self.assertEqual(self.get(base + "/stream/43.ts" + token + "&alt=99")[1], b"TS DATA 12345678")
            self.stack.store.save(dict(draft, excluded_stream_ids=["42"]), update_slug="test")
            self.assertEqual(self.get(base + "/hls/43,42.m3u8" + token)[0], 502)
            # La chaîne 43 reste autorisée mais indisponible chez le fournisseur. Le relais renvoie 502.
            self.assertEqual(self.get(base + "/stream/43.ts" + token + "&alt=42")[0], 502)
            self.assertEqual(self.get(base + "/stream/42.ts?token=obsolete")[0], 403)

    def test_filter_runs_before_preview_limit_and_does_not_store_draft(self):
        api = Catalog()
        for i in range(1, 125):
            api.add(1, i, f"Info {i} HD")
            if i < 124:
                api.add(1, 1000+i, f"Info {i} SD")
        draft = dict(slug="test", name="Test", provider="1", category_ids=["1"], dedupe=True, failover=True,
                     preview_sources=True, preview_coverage="missing")
        with patch.object(self.stack.api, "catalog", api.catalog), patch.object(self.stack.api, "lookup", return_value={}):
            status, data = self.send(self.stack.web_base + "/api/playlists/preview", "POST", draft)
        self.assertEqual(status, 200)
        self.assertEqual(data["coverage"], dict(custom=False, total=124, same=123, other=0, missing=1))
        self.assertEqual(data["groups"][0]["items"][0]["id"], "124")
        self.assertEqual(self.stack.store.list(), [])

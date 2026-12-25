"""Tests v3.45.0 : la nouvelle interface contient tous ses écrans ; groupes tout prêts et numérotation."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from app import builder, web
from app.custom import validate_playlist

from .helpers import StackTestCase

STATIC = Path(web.__file__).parent / "static"
SCRIPTS = {path.name: path.read_text("utf-8") for path in STATIC.glob("nouvelle*.js")}


class NoMixedInterfacesTests(unittest.TestCase):
    def test_only_one_button_leaves_the_new_interface(self):
        whole = "\n".join(SCRIPTS.values())
        self.assertNotRegex(whole, r"ui=1\b|location\.href\s*=")
        self.assertEqual(whole.count("xtream-m3u-ui="), 1)
        self.assertEqual(len(re.findall(r"/#systeme", whole)), 1)  # leaveNew()
        self.assertEqual(whole.count("leaveNew"), 2)               # sa définition et son bouton

    def test_every_settings_link_has_its_screen(self):
        whole = "\n".join(SCRIPTS.values())
        block = SCRIPTS["nouvelle-reglages.js"].split("const SCREENS = {")[1].split("};")[0]
        screens = set(re.findall(r"^    (\w+): \[", block, re.M))
        self.assertEqual(screens, {"abonnements", "alertes", "acces", "guides", "sauvegardes", "diagnostic", "historique"})
        self.assertLessEqual(set(re.findall(r"#reglages/(\w+)", whole)), screens)

    def test_page_loads_every_script_and_the_server_serves_them(self):
        page = (STATIC / "nouvelle.html").read_text("utf-8")
        for name in SCRIPTS:
            self.assertIn(f'src="/static/{name}"', page)
            self.assertIn(f"/static/{name}", web.STATIC_FILES)

    def test_scripts_never_insert_raw_html(self):
        for name, script in SCRIPTS.items():
            self.assertLessEqual(script.count("innerHTML"), 1 if name == "nouvelle.js" else 0, name)


class ReadyGroupsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node absent")
    def test_same_ready_groups_as_the_previous_interface(self):
        code = r"""
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const start = src.lastIndexOf('\n', src.indexOf('const LIVES = ')) + 1;
const end = src.indexOf('/** Groupes perso par priorité');
console.log(JSON.stringify(new Function(src.slice(start, end) + '\nreturn PRESETS;')()));
"""
        out = subprocess.check_output(["node", "-e", code, str(STATIC / "app.js")], text=True)
        self.assertEqual(json.loads((STATIC / "modeles.json").read_text("utf-8")), json.loads(out))

    def test_ready_groups_are_accepted_by_the_server(self):
        for i, preset in enumerate(json.loads((STATIC / "modeles.json").read_text("utf-8"))):
            group = {"id": f"g{i}", **{k: preset[k] for k in ("name", "match", "patterns", "region") if k in preset}}
            saved = validate_playlist({"slug": "a", "name": "A", "custom_groups": [group]})
            self.assertTrue(saved["custom_groups"][0]["patterns"])


class FakeApi:
    apis = ()

    def __init__(self, rows, categories):
        self.rows = [{"stream_id": sid, "name": name, "category_id": cid, "category_ids": [cid]} for sid, name, cid in rows]
        self.categories = categories

    def catalog(self, refresh=False, kind="live"):
        return self.rows, self.categories


class MissingGroupChannelsTests(unittest.TestCase):
    api = FakeApi([("1", "FR: Une HD", "10"), ("2", "FR: Une FHD", "11"), ("3", "FR: Une 4K", "11"), ("4", "FR: Deux HD", "10"),
                   ("5", "FR: Trois SD", "11"), ("6", "FR: Trois FHD", "11"), ("7", "FR: Autre", "11")],
                  {"10": "FR| TNT", "11": "FR| DIVERS"})

    def missing(self, **more):
        base = {"slug": "a", "name": "A", "custom_groups": [{"id": "g", "name": "G", "match": "exact", "patterns": ["Une", "Deux", "Trois"]}]}
        return builder.missing_group_channels(self.api, validate_playlist({**base, **more}), "g")

    def test_best_version_of_each_missing_channel(self):
        self.assertEqual(self.missing(), ["2", "4", "6"])                      # 4K seulement si demandé
        self.assertEqual(self.missing(uhd="normal"), ["3", "4", "6"])

    def test_channels_already_there_or_removed_by_hand_are_respected(self):
        self.assertEqual(self.missing(category_ids=["10"]), ["6"])
        self.assertEqual(self.missing(included_stream_ids=["5"], excluded_stream_ids=["2", "4"]), ["1"])
        self.assertEqual(self.missing(rules=[{"kind": "live", "match": "contains", "value": "divers"}]), ["4"])

    def test_region_and_unknown_group(self):
        region = [{"id": "g", "name": "G", "match": "exact", "region": "ar", "patterns": ["Une"]}]
        self.assertEqual(self.missing(custom_groups=region), [])
        self.assertEqual(self.missing(custom_groups=[]), [])


class PlaylistToolsApiTests(StackTestCase):
    def test_group_channels_route(self):
        channels, _ = self.stack.api.catalog()
        name = channels[0]["name"]
        body = {"name": "A", "group": "g", "custom_groups": [{"id": "g", "name": "G", "match": "exact", "patterns": [name]}]}
        status, data = self.send(self.stack.web_base + "/api/playlists/group-channels", "POST", body)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["add"]), 1)
        status, _ = self.send(self.stack.web_base + "/api/playlists/group-channels", "POST", {**body, "custom_groups": "x"})
        self.assertEqual(status, 400)

    def test_live_ids_follow_the_order_of_the_television(self):
        channels, _ = self.stack.api.catalog()
        ids = [c["stream_id"] for c in channels][:3]
        body = {"name": "A", "included_stream_ids": ids, "favorites": [ids[2]], "item_numbers": {ids[1]: 1}}
        _, plain = self.send(self.stack.web_base + "/api/playlists/preview", "POST", body)
        self.assertNotIn("live_ids", plain)
        _, data = self.send(self.stack.web_base + "/api/playlists/preview", "POST", {**body, "preview_live_ids": True})
        shown = data
        order = [item["id"] for group in shown["groups"] if group["kind"] != "favorites" for item in group["items"]]
        self.assertEqual(shown["live_ids"], order)
        self.assertEqual(sorted(order), sorted(ids))


if __name__ == "__main__":
    unittest.main()

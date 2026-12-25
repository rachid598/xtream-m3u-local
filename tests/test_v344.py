"""Tests v3.44.0 : choix de l'interface, catalogue par abonnement et préparation en arrière-plan."""
from __future__ import annotations

import gzip
import json
import re
import shutil
import subprocess
import threading
import unicodedata
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from app import builder, web
from app.server import make_api

from .fake_xtream import PASSWORD, USERNAME
from .helpers import StackTestCase

STATIC = Path(web.__file__).parent / "static"


class InterfaceChoiceTests(StackTestCase):
    def page(self, path: str = "/", cookie: str = "") -> str:
        status, body, headers = self.get(self.stack.web_base + path, {"Cookie": cookie} if cookie else None)
        self.assertEqual(status, 200)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        return "nouvelle" if b"/static/nouvelle.js" in body else "ancienne"

    def test_current_interface_stays_the_default(self):
        self.assertEqual(self.page(), "ancienne")
        self.assertEqual(self.page(cookie="xtream-m3u-ui=1"), "ancienne")
        self.assertEqual(self.page(cookie="autre-xtream-m3u-ui=2"), "ancienne")

    def test_cookie_selects_the_new_interface_and_address_overrides_it(self):
        self.assertEqual(self.page(cookie="a=b; xtream-m3u-ui=2"), "nouvelle")
        self.assertEqual(self.page("/?ui=1", "xtream-m3u-ui=2"), "ancienne")
        self.assertEqual(self.page("/?ui=2"), "nouvelle")

    def test_new_interface_files_are_served(self):
        for path, kind in (("/static/nouvelle.css", "text/css"), ("/static/nouvelle.js", "javascript")):
            status, _, headers = self.get(self.stack.web_base + path)
            self.assertEqual(status, 200)
            self.assertIn(kind, headers["Content-Type"])


class NewInterfaceSourceTests(unittest.TestCase):
    def test_page_respects_the_content_security_policy(self):
        page = (STATIC / "nouvelle.html").read_text("utf-8")
        self.assertNotRegex(page, r"<style|\sstyle=|\son[a-z]+=|<script(?![^>]*\ssrc=)")
        self.assertNotRegex(page, r"(?:src|href)=\"https?:")

    def test_every_element_used_by_the_script_exists(self):
        page = (STATIC / "nouvelle.html").read_text("utf-8")
        script = (STATIC / "nouvelle.js").read_text("utf-8")
        known = set(re.findall(r'\bid="([\w-]+)"', page)) | set(re.findall(r"\bid: '([\w-]+)'", script))
        self.assertEqual(set(re.findall(r"\$\('([\w-]+)'\)", script)) - known, set())

    def test_links_to_the_complete_interface_target_existing_sections(self):
        script = (STATIC / "nouvelle.js").read_text("utf-8")
        classic = (STATIC / "app.js").read_text("utf-8")
        tabs = re.search(r"SYS_TABS = \[([^\]]*)\]", classic).group(1)
        for tab in re.findall(r"&t=(\w+)#systeme", script):
            self.assertIn(f"'{tab}'", tabs)

    @unittest.skipUnless(shutil.which("node"), "node absent")
    def test_script_syntax(self):
        done = subprocess.run(["node", "--check", str(STATIC / "nouvelle.js")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class CatalogByProviderTests(StackTestCase):
    """Deux abonnements : chacun ne reçoit que ses chaînes, et la réponse complète ne change pas."""

    def setUp(self):
        super().setUp()
        self.multi = make_api(replace(self.stack.config, provider_name="Un",
                                      extra_providers=(("Deux", self.provider_url, USERNAME, PASSWORD),)))

    def test_filter_returns_exactly_the_matching_part(self):
        channels, categories = self.multi.catalog()
        whole = web.catalog_payload(channels, categories, self.multi)
        for provider in ("1", "2"):
            part = web.catalog_payload(channels, categories, self.multi, "live", (provider,))
            self.assertEqual(part["channels"], [c for c in whole["channels"] if c["profile"] == provider])
            self.assertTrue(part["channels"])
            # « Sans catégorie » est commune aux abonnements : seule sa part est comptée.
            counts = {c["category_id"]: c["count"] for c in whole["categories"] if c["category_id"] != "none"}
            self.assertEqual({c["category_id"]: c["count"] for c in part["categories"] if c["category_id"] != "none"},
                             {cid: n for cid, n in counts.items() if self.multi.provider_of(cid) == provider})
            self.assertEqual(sum("none" in c["category_ids"] for c in part["channels"]),
                             next((c["count"] for c in part["categories"] if c["category_id"] == "none"), 0))

    def test_requested_providers(self):
        self.assertEqual(web.catalog_providers(self.multi, "2"), ("2",))
        self.assertIsNone(web.catalog_providers(self.multi, "2,1"))  # tout : même réponse que sans filtre
        self.assertIsNone(web.catalog_providers(self.multi, "9,x"))
        self.assertIsNone(web.catalog_providers(self.stack.api, "1"))


class PreparationTests(StackTestCase):
    def setUp(self):
        super().setUp()
        web._CATALOG_CACHE.clear()

    def test_catalog_is_ready_before_the_first_visit_without_asking_the_provider(self):
        api, config, store = self.stack.api, self.stack.config, self.stack.store
        with mock.patch.object(api, "catalog", side_effect=AssertionError("fournisseur sollicité")):
            self.assertEqual(web.prepare_catalogs(api, config, store), 0)  # rien de chargé : rien à faire
            self.assertFalse(web._CATALOG_CACHE)
        channels, categories = api.catalog()
        with mock.patch.object(api, "catalog", side_effect=AssertionError("fournisseur sollicité")):
            self.assertEqual(web.prepare_catalogs(api, config, store), 1)
        with mock.patch.object(web, "catalog_payload", side_effect=AssertionError("reconstruit")):
            status, body, _ = self.get(self.stack.web_base + "/api/catalog")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), json.loads(json.dumps(web.catalog_payload(channels, categories, api))))

    def test_background_thread_prepares_a_loaded_catalog(self):
        ready = threading.Event()
        real = web.prepare_catalogs

        def spy(*args):
            real(*args)
            ready.set()

        self.stack.api.catalog()
        with mock.patch.object(web, "prepare_catalogs", side_effect=spy):
            stop = threading.Event()
            worker = web.start_catalog_preparation(self.stack.api, self.stack.config, self.stack.store,
                                                   interval=0.02, stop=stop)
            self.assertTrue(worker.daemon)
            self.assertTrue(ready.wait(5))
            stop.set()
            worker.join(5)
        self.assertIn(("live", None), web._CATALOG_CACHE)

    def test_same_answer_with_or_without_compression(self):
        url = self.stack.web_base + "/api/catalog"
        with mock.patch.object(web, "MIN_GZIP_SIZE", 10):
            _, plain, plain_headers = self.get(url)
            _, packed, headers = self.get(url, {"Accept-Encoding": "gzip"})
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertNotIn("Content-Encoding", plain_headers)
        self.assertEqual(gzip.decompress(packed), plain)


class FastNamesTests(unittest.TestCase):
    """Les raccourcis de vitesse donnent les mêmes noms que l'ancien calcul caractère par caractère."""

    @staticmethod
    def slow(text: str) -> str:
        out = []
        for ch in text:
            kind = unicodedata.decomposition(ch)
            out.append("i" if ch == "ᶦ" else unicodedata.normalize("NFKD", ch)
                       if kind.startswith(("<super>", "<compat>", "<small>")) else ch)
        return "".join(out).translate(builder._SMALL_CAPS)

    def test_same_result(self):
        for text in ("", "FR: Info 1 HD", "FR| Équipe ᴿᴬᵂ ⁴ᴷ", "ꜰʜᴅ ᴠɪᴘ ᶜᶦᵗʸ", "½ ﬁlm № ①", "قناة ◉ Ñandú"):
            self.assertEqual(builder._expand_superscripts(text), self.slow(text))
            wide = unicodedata.normalize("NFKD", self.slow(text))
            expected = " ".join("".join(c for c in wide if not unicodedata.combining(c)).lower().split())
            self.assertEqual(builder.normalize(text), expected)


if __name__ == "__main__":
    unittest.main()

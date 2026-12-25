"""Tests v3.36.3 : cache mémoire pré-compressé /api/catalog + ETag/304, TTL disque au redémarrage, lazy-load & IndexedDB JS."""
from __future__ import annotations

import gzip
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import app.web as web
from app.server import Config, XtreamAPI

from .helpers import StackTestCase

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


class CatalogRamCacheAndHttpTests(StackTestCase):
    GZ = {"Accept-Encoding": "gzip"}

    def test_catalog_ram_cache_etag_304_and_invalidation(self):
        url = self.stack.web_base + "/api/catalog?kind=live"
        with mock.patch("app.web.catalog_payload", wraps=web.catalog_payload) as spy:
            status1, plain, h1 = self.get(url)
            self.assertEqual(status1, 200)
            self.assertNotIn("Content-Encoding", h1)
            self.assertEqual(h1["Cache-Control"], "no-cache")
            etag = h1["ETag"]
            self.assertTrue(etag.startswith('"') and etag.endswith('"'))

            # Second appel (gzip) : servi depuis le cache mémoire pré-compressé, catalog_payload non rappelé.
            status2, packed, h2 = self.get(url, self.GZ)
            self.assertEqual(status2, 200)
            self.assertEqual(h2["Content-Encoding"], "gzip")
            self.assertEqual(h2["ETag"], etag)
            self.assertEqual(gzip.decompress(packed), plain)

            # Troisième appel avec If-None-Match : 304 Not Modified, 0 octet.
            status3, empty, h3 = self.get(url, {"If-None-Match": etag, **self.GZ})
            self.assertEqual((status3, empty), (304, b""))
            self.assertEqual(h3["ETag"], etag)
            self.assertEqual(h3["Cache-Control"], "no-cache")
            self.assertEqual(spy.call_count, 1)

            # refresh=1 ignore If-None-Match et renvoie 200.
            status4, refreshed, _ = self.get(url + "&refresh=1", {"If-None-Match": etag})
            self.assertEqual(status4, 200)
            self.assertEqual(json.loads(refreshed)["kind"], "live")
            self.assertGreaterEqual(spy.call_count, 2)

    def test_catalog_cache_invalidates_when_catalog_updates(self):
        url = self.stack.web_base + "/api/catalog?kind=live"
        status1, body1, h1 = self.get(url)
        self.assertEqual(status1, 200)
        etag1 = h1["ETag"]
        # Simule une nouvelle version du catalogue (nouvelle liste + timestamp).
        st = self.stack.api.kind_state("live")
        st.items = list(st.items) + [{**st.items[0], "stream_id": "99999", "name": "Nouvelle Chaîne"}]
        st.updated_at = (st.updated_at or time.time()) + 5
        status2, body2, h2 = self.get(url, {"If-None-Match": etag1})
        self.assertEqual(status2, 200)
        self.assertNotEqual(h2["ETag"], etag1)
        names = [c["name"] for c in json.loads(body2)["channels"]]
        self.assertIn("Nouvelle Chaîne", names)
        self.assertNotEqual(body1, body2)

    def test_static_assets_support_etag_and_304(self):
        for path in ("/static/app.js", "/static/app.css"):
            url = self.stack.web_base + path
            status, body, headers = self.get(url, self.GZ)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-cache")
            etag = headers["ETag"]
            status304, empty, _ = self.get(url, {"If-None-Match": etag, **self.GZ})
            self.assertEqual((status304, empty), (304, b""))
            self.assertGreater(len(body), 0)

    def test_catalog_summary_includes_updated_at(self):
        status, body, _ = self.get(self.stack.web_base + "/api/catalog/summary")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(set(data["live"].keys()), {"items", "categories", "error"})
        self.assertIn("updated_at", data)
        self.assertIsInstance(data["updated_at"]["live"], int)
        self.assertGreater(data["updated_at"]["live"], 0)


class DiskCacheTtlRestoreTests(unittest.TestCase):
    def _write_disk_cache(self, api: XtreamAPI, kind: str, saved_at: float) -> None:
        path = api._cache_file(kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": saved_at,
            "provider": api.provider_key,
            "streams": [{"stream_id": 1, "name": "TF1", "category_id": "1"}],
            "categories": [{"category_id": "1", "category_name": "FR"}],
            "categories_error": None,
        }
        path.write_bytes(gzip.compress(json.dumps(payload).encode("utf-8")))

    def test_fresh_disk_cache_keeps_remaining_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = XtreamAPI(Config("http://provider.invalid", "u", "p", data_dir=tmp, cache_seconds=3600))
            self._write_disk_cache(api, "live", time.time() - 600)
            before = time.monotonic()
            api._restore("live")
            st = api.kind_state("live")
            self.assertEqual(len(st.items), 1)
            remaining = st.expires_at - before
            self.assertGreater(remaining, 2900)
            self.assertLessEqual(remaining, 3005)

    def test_expired_missing_or_zero_ttl_marks_expired(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Expiré
            api = XtreamAPI(Config("http://provider.invalid", "u", "p", data_dir=tmp, cache_seconds=1800))
            self._write_disk_cache(api, "live", time.time() - 7200)
            api._restore("live")
            self.assertEqual(api.kind_state("live").expires_at, 0.0)

            # saved_at absent / 0
            api2 = XtreamAPI(Config("http://provider.invalid", "u", "p", data_dir=tmp, cache_seconds=1800))
            self._write_disk_cache(api2, "live", 0)
            api2._restore("live")
            self.assertEqual(api2.kind_state("live").expires_at, 0.0)

            # cache_seconds == 0
            api3 = XtreamAPI(Config("http://provider.invalid", "u", "p", data_dir=tmp, cache_seconds=0))
            self._write_disk_cache(api3, "live", time.time() - 10)
            api3._restore("live")
            self.assertEqual(api3.kind_state("live").expires_at, 0.0)

    def test_future_saved_at_clamped_to_cache_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = XtreamAPI(Config("http://provider.invalid", "u", "p", data_dir=tmp, cache_seconds=1800))
            self._write_disk_cache(api, "live", time.time() + 99999)
            before = time.monotonic()
            api._restore("live")
            remaining = api.kind_state("live").expires_at - before
            self.assertGreater(remaining, 1790)
            self.assertLessEqual(remaining, 1805)


class WebUiLazyCacheJsTests(unittest.TestCase):
    def test_js_norm_and_etag_304_and_lazy_init(self):
        src = APP_JS.read_text("utf-8")
        # 1. Vérifie que init() ne charge plus /api/catalog directement au démarrage.
        init_start = src.index("async function init()")
        init_end = src.index("// ---------------------------------------------------------- événements", init_start)
        init_body = src[init_start:init_end]
        self.assertNotIn("loadCatalog(", init_body)
        self.assertIn("switchView(initialView)", init_body)
        self.assertIn("setConnection('ok', 'Connecté')", init_body)

        # 2. Exécute norm() et loadCatalog() dans Node.js pour vérifier le chemin ASCII et le cache IndexedDB + 304.
        script = r"""
const fs = require('fs');
const assert = require('assert');
const src = fs.readFileSync(process.argv[1], 'utf8');

// Extrait norm()
const normMatch = src.match(/const NON_ASCII =[\s\S]*?const norm = [\s\S]*?\};/);
assert(normMatch, 'norm introuvable');
const normFn = new Function(`${normMatch[0]}; return norm;`)();
const refNorm = (t) => String(t || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
for (const sample of ['', null, undefined, 'FR: TF1 4K', 'Chaîne Cinéma Émotion', 'ÉÉÈÀÜÇŒ', 'BE: RTL-TVI HD', '🎬 Film (2026)']) {
  assert.strictEqual(normFn(sample), refNorm(sample), `diff sur ${sample}`);
}

// Extrait loadCatalog() et teste 200 -> mise en cache -> 304 -> force refresh
const loadStart = src.indexOf('async function loadCatalog(');
const loadEnd = src.indexOf('function ensureCatalog(', loadStart);
assert(loadStart > 0 && loadEnd > loadStart, 'loadCatalog introuvable');
const loadSrc = src.slice(loadStart, loadEnd);

(async () => {
  const store = new Map();
  const catalogCache = {
    get: async (k) => store.get(k) || null,
    put: async (k, etag, catalog) => { store.set(k, { etag, catalog, savedAt: Date.now() }); },
    clear: async () => store.clear(),
  };
  const calls = [];
  const applied = [];
  let serverEtag = '"etag-v1"';
  let serverData = { kind: 'live', categories: [], channels: [{ stream_id: '1', name: 'TF1' }], updated_at: 100 };

  const fetchMock = async (url, opts) => {
    calls.push({ url, headers: { ...opts.headers } });
    if (!url.includes('refresh=1') && opts.headers['If-None-Match'] === serverEtag) {
      return { status: 304, ok: false, headers: { get: (k) => (k.toLowerCase() === 'etag' ? serverEtag : null) } };
    }
    return {
      status: 200,
      ok: true,
      headers: { get: (k) => (k.toLowerCase() === 'etag' ? serverEtag : null) },
      json: async () => serverData,
    };
  };

  const state = { kind: 'live', cat: { live: {} } };
  const KIND = { live: { label: 'TV en direct' } };
  const applyCatalog = (d) => applied.push(d);
  const toast = () => {};
  const setConnection = () => {};
  const showError = (m) => { throw new Error('unexpected error: ' + m); };

  const loadCatalog = new Function(
    'catalogCache', 'fetch', 'state', 'KIND', 'applyCatalog', 'toast', 'setConnection', 'showError', 'catalogScope', 'scopeLoaded',
    `${loadSrc}; return loadCatalog;`
  )(catalogCache, fetchMock, state, KIND, applyCatalog, toast, setConnection, showError, () => '', () => true);

  // 1er chargement : 200 OK, sans If-None-Match, mis en cache.
  assert.strictEqual(await loadCatalog(false, 'live'), true);
  assert.strictEqual(calls[0].headers['If-None-Match'], undefined);
  assert.strictEqual(store.get('live').etag, '"etag-v1"');
  assert.strictEqual(applied.length, 1);

  // 2e chargement (F5) : envoie If-None-Match, reçoit 304, restaure depuis catalogCache.
  assert.strictEqual(await loadCatalog(false, 'live'), true);
  assert.strictEqual(calls[1].headers['If-None-Match'], '"etag-v1"');
  assert.strictEqual(applied.length, 2);
  assert.strictEqual(applied[1].channels[0].name, 'TF1');

  // 3e chargement (force=true) : n'envoie pas If-None-Match, met à jour le cache avec le nouvel ETag.
  serverEtag = '"etag-v2"';
  serverData = { kind: 'live', categories: [], channels: [{ stream_id: '2', name: 'France 2' }], updated_at: 200 };
  assert.strictEqual(await loadCatalog(true, 'live'), true);
  assert.strictEqual(calls[2].headers['If-None-Match'], undefined);
  assert.ok(calls[2].url.includes('refresh=1'));
  assert.strictEqual(store.get('live').etag, '"etag-v2"');
  assert.strictEqual(applied[2].channels[0].name, 'France 2');
  console.log('JS_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
        proc = subprocess.run(["node", "-e", script, str(APP_JS)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("JS_OK", proc.stdout)

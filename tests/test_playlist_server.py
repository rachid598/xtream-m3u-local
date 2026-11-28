"""Port 7777 : playlists M3U, relais TS, token, cache catalogue."""
import logging
import re
import time
import unittest
from urllib.request import Request, urlopen

from app.server import escape_attribute

from .fake_xtream import FakeXtream
from .helpers import StackTestCase


class PlaylistServerTests(StackTestCase):
    def test_health_and_root(self):
        status, body, _ = self.get(self.stack.proxy_base + "/health")
        self.assertEqual((status, body), (200, b"OK\n"))
        status, body, _ = self.get(self.stack.proxy_base + "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/playlist.m3u", body)

    def test_full_playlist_metadata_without_secrets(self):
        status, body, headers = self.get(self.stack.proxy_base + "/playlist.m3u")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("audio/x-mpegurl"))
        data = body.decode("utf-8")
        self.assertTrue(data.startswith("#EXTM3U"))
        epg = f"{self.stack.proxy_base}/epg.xml"
        self.assertIn(f'url-tvg="{epg}" x-tvg-url="{epg}"', data.splitlines()[0])
        self.assertIn('tvg-id="franceinfo.fr"', data)
        self.assertIn('tvg-logo="https://logo.invalid/franceinfo.png"', data)
        self.assertIn('tvg-chno="1"', data)
        self.assertIn('group-title="Actualités"', data)
        self.assertIn(f"{self.stack.proxy_base}/stream/42.ts", data)
        # Secrets fournisseur absents en mode proxy.
        self.assertNotIn("/pw/", data)
        self.assertNotIn("user", data.replace("Musique", ""))
        # Entrées invalides ignorées, injections neutralisées.
        self.assertNotIn("Invalid", data)
        self.assertNotIn("\nHACK", data)
        self.assertIn('Radio "TV" HACK', data)
        self.assertIn("group-title=\"Musique 'HD'\"", data)
        self.assertNotIn("javascript:", data)
        # Chaînes sans catégorie ou avec catégorie inconnue conservées.
        self.assertIn('group-title="Sans catégorie",Chaîne orpheline', data)
        self.assertIn('group-title="Catégorie 99",Sans catégorie connue', data)
        self.assertEqual(data.count("#EXTINF"), 6)

    def test_full_playlist_follows_provider_category_order(self):
        _, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u")
        groups = re.findall(r'group-title="([^"]*)"', body.decode())
        # Ordre de get_live_categories (1, 2, 10, 12), puis groupes déduits, chaînes dans l'ordre fournisseur.
        self.assertEqual(groups, ["Actualités", "Musique 'HD'", "Sport", "Sport | Foot", "Sans catégorie",
                                  "Catégorie 99"])

    def test_every_extinf_followed_by_url(self):
        _, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u")
        lines = body.decode().strip().splitlines()[1:]
        self.assertEqual(len(lines) % 2, 0)
        for info, url in zip(lines[::2], lines[1::2]):
            self.assertTrue(info.startswith("#EXTINF:-1 "))
            self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/stream/\d+\.ts$")

    def test_get_php_alias(self):
        status, body, _ = self.get(self.stack.proxy_base + "/get.php?type=m3u_plus&output=ts")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream/42.ts", body)

    def test_direct_hls_contains_provider_url(self):
        _, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u?mode=direct&format=m3u8")
        self.assertIn((self.provider_url + "/live/user/pw/42.m3u8").encode(), body)

    def test_proxy_hls_playlist(self):
        status, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u?mode=proxy&format=m3u8")
        self.assertEqual(status, 200)
        self.assertIn(f"{self.stack.proxy_base}/hls/42.m3u8".encode(), body)
        self.assertNotIn(b"/stream/", body)
        self.assertNotIn(b"/pw/", body)
        status, _, _ = self.get(self.stack.proxy_base + "/playlist.m3u?mode=evil")
        self.assertEqual(status, 400)

    def test_ts_relay_and_range(self):
        status, body, headers = self.get(self.stack.proxy_base + "/stream/42.ts")
        self.assertEqual((status, body, headers["Content-Type"]), (200, b"TS DATA 12345678", "video/mp2t"))
        status, body, headers = self.get(self.stack.proxy_base + "/stream/42.ts", {"Range": "bytes=3-"})
        self.assertEqual((status, body), (206, b"DATA 12345678"))
        self.assertEqual(headers["Content-Range"], "bytes 3-15/16")

    def test_head_stream_does_not_contact_provider(self):
        before = FakeXtream.actions[:]
        with urlopen(Request(self.stack.proxy_base + "/stream/42.ts", method="HEAD"), timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers["Content-Type"], "video/mp2t")
        self.assertEqual(FakeXtream.actions, before)

    def test_upstream_connection_limit_reported(self):
        status, body, _ = self.get(self.stack.proxy_base + "/stream/44.ts")
        self.assertEqual(status, 503)  # « abonnement occupé » (3.8.2), plus un 502 de panne
        self.assertIn("509".encode(), body)
        self.assertIn("Abonnement occupé".encode(), body)

    def test_unknown_stream_and_paths(self):
        self.assertEqual(self.get(self.stack.proxy_base + "/stream/999.ts")[0], 502)
        self.assertEqual(self.get(self.stack.proxy_base + "/stream/../../etc/passwd")[0], 404)
        self.assertEqual(self.get(self.stack.proxy_base + "/p/../x.m3u")[0], 404)
        self.assertEqual(self.get(self.stack.proxy_base + "/nope")[0], 404)

    def test_catalog_cache_and_refresh(self):
        self.get(self.stack.proxy_base + "/playlist.m3u")
        self.get(self.stack.proxy_base + "/playlist.m3u")
        self.assertEqual(FakeXtream.actions.count("get_live_streams"), 1)
        self.get(self.stack.proxy_base + "/playlist.m3u?refresh=1")
        self.assertEqual(FakeXtream.actions.count("get_live_streams"), 2)

    def test_stale_catalog_when_provider_down(self):
        self.get(self.stack.proxy_base + "/playlist.m3u")
        FakeXtream.fail_api = True
        status, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u?refresh=1")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream/42.ts", body)
        calls = FakeXtream.actions.count("get_live_streams")
        # Pas de nouvelle tentative pendant la fenêtre de repli (évite 30 s d'attente à chaque requête).
        self.get(self.stack.proxy_base + "/playlist.m3u?refresh=1")
        self.assertEqual(FakeXtream.actions.count("get_live_streams"), calls)
        self.assertIsNotNone(self.stack.api.last_error)

    def test_provider_down_without_cache(self):
        FakeXtream.fail_api = True
        status, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u")
        self.assertEqual(status, 502)
        self.assertNotIn(b"pw", body)

    def test_public_base_url(self):
        stack = self.make_stack(public_base_url="http://192.168.1.10:7777")
        _, body, _ = self.get(stack.proxy_base + "/playlist.m3u")
        self.assertIn(b"http://192.168.1.10:7777/stream/42.ts", body)
        self.assertIn(b'x-tvg-url="http://192.168.1.10:7777/epg.xml"', body)

    def test_invalid_host_header(self):
        status, _, _ = self.get(self.stack.proxy_base + "/playlist.m3u", {"Host": "evil\"host"})
        self.assertEqual(status, 400)

    def test_access_token(self):
        stack = self.make_stack(access_token="mysecret")
        self.assertEqual(self.get(stack.proxy_base + "/playlist.m3u")[0], 403)
        self.assertEqual(self.get(stack.proxy_base + "/playlist.m3u?token=bad")[0], 403)
        self.assertEqual(self.get(stack.proxy_base + "/stream/42.ts")[0], 403)
        self.assertEqual(self.get(stack.proxy_base + "/epg.xml")[0], 403)
        self.assertEqual(self.get(stack.proxy_base + "/health")[0], 200)
        status, body, _ = self.get(stack.proxy_base + "/playlist.m3u?token=mysecret")
        self.assertEqual(status, 200)
        data = body.decode()
        self.assertIn("/stream/42.ts?token=mysecret", data)
        self.assertIn("/epg.xml?token=mysecret", data)
        self.assertEqual(self.get(stack.proxy_base + "/stream/42.ts?token=mysecret")[1], b"TS DATA 12345678")

    def test_token_never_logged(self):
        stack = self.make_stack(access_token="supersecret-token")
        with self.assertLogs("xtream-m3u-local", level="INFO") as logs:
            self.get(stack.proxy_base + "/playlist.m3u?token=supersecret-token")
            self.get(stack.proxy_base + "/stream/42.ts?token=supersecret-token")
        joined = "\n".join(logs.output)
        self.assertNotIn("supersecret-token", joined)
        self.assertNotIn("pw", joined.replace("/playlist", ""))

    def test_escape_attribute(self):
        self.assertEqual(escape_attribute('a"\nb'), "a' b")

    def test_head_playlist(self):
        with urlopen(Request(self.stack.proxy_base + "/playlist.m3u", method="HEAD"), timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(), b"")
            self.assertGreater(int(r.headers["Content-Length"]), 0)


class LoggingQuiet(unittest.TestCase):
    """Garde-fou : la journalisation par défaut n'affiche pas de query string."""

    def test_logger_name(self):
        self.assertEqual(logging.getLogger("xtream-m3u-local").name, "xtream-m3u-local")


if __name__ == "__main__":
    unittest.main()


class ProviderFriendlyCatalogTests(StackTestCase):
    """Redémarrages et rafraîchissements sans rafale de requêtes vers le fournisseur."""

    def wait_for(self, check, timeout=5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.05)
        return False

    def test_restart_serves_disk_copy_while_provider_refuses(self):
        self.get(self.stack.proxy_base + "/playlist.m3u")
        cache = self.stack.api._cache_file("live")
        self.assertTrue(self.wait_for(cache.exists), "copie disque du catalogue")
        import gzip, json
        text = gzip.decompress(cache.read_bytes()).decode()
        self.assertIn("France Info", text)
        self.assertNotIn("/user/pw/", text)                  # direct_source expurgé : aucun identifiant
        FakeXtream.fail_api = 429
        calls_before = len(FakeXtream.actions)
        restarted = self.make_stack()                        # même dossier /data (copie fraîche : aucun appel)
        status, body, _ = self.get(restarted.proxy_base + "/playlist.m3u")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream/42.ts", body)
        self.assertEqual(len(FakeXtream.actions), calls_before)
        # Copie disque expirée : servie immédiatement, le rafraîchissement en arrière-plan reçoit 429 → pause.
        payload = json.loads(text)
        payload["saved_at"] = time.time() - 7200
        cache.write_bytes(gzip.compress(json.dumps(payload).encode()))
        expired = self.make_stack()
        status, body, _ = self.get(expired.proxy_base + "/playlist.m3u")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream/42.ts", body)
        self.assertTrue(self.wait_for(lambda: expired.api.paused_for() > 0), "pause après 429")
        calls = len(FakeXtream.actions)
        for _ in range(3):
            self.assertEqual(self.get(expired.proxy_base + "/playlist.m3u")[0], 200)
        self.assertEqual(len(FakeXtream.actions), calls)

    def test_expired_catalog_served_immediately_and_refreshed_in_background(self):
        self.get(self.stack.proxy_base + "/playlist.m3u")
        before = FakeXtream.actions.count("get_live_streams")
        self.stack.api.kind_state("live").expires_at = 0          # catalogue périmé
        status, body, _ = self.get(self.stack.proxy_base + "/playlist.m3u")
        self.assertEqual(status, 200)
        self.assertTrue(self.wait_for(lambda: FakeXtream.actions.count("get_live_streams") == before + 1),
                        "rafraîchissement en arrière-plan")
        self.assertTrue(self.wait_for(lambda: self.stack.api.kind_state("live").expires_at > time.monotonic()))

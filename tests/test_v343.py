"""Tests v3.43.0 : quota strict d'écrans simultanés par appareil (max_connections)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import __version__, restoration
from app.backups import BackupManager
from app.custom import PlaylistStore
from app.devices import DeviceStore, InvalidDevice
from app.server import Config, XtreamAPI, make_server, make_streams
from app.streams import LimitReached, StreamManager
from app.web import make_web_server
from app.xtream_emu import XtreamEmulator


class DeviceMaxConnectionsStoreTests(unittest.TestCase):
    def test_validation_persistence_and_v342_simulated_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            devices = DeviceStore(tmp)
            store = PlaylistStore(tmp)
            bkp = BackupManager(tmp)
            store.save({"slug": "proches", "name": "Proches", "category_ids": ["1"]})

            soeur = devices.create("TV Sœur", playlist="proches", max_connections=1)
            ami = devices.create("TV Ami", playlist="proches", max_connections="2")
            libre = devices.create("Salon", playlist="proches")
            self.assertEqual(soeur["max_connections"], 1)
            self.assertEqual(ami["max_connections"], 2)
            self.assertEqual(libre["max_connections"], 0)

            for bad in (-1, 10, "abc", True):
                with self.assertRaises(InvalidDevice):
                    devices.update(soeur["id"], {"max_connections": bad})

            updated = devices.update(ami["id"], {"max_connections": 1})
            self.assertEqual(updated["max_connections"], 1)

            # Vérifier la préservation à travers sauvegarde + restauration simulée v3.42.0
            snapshot = {"playlists": store.list(), "devices": devices.export()}
            devices.update(ami["id"], {"max_connections": 0})
            sim = restoration.restore(bkp, store, devices, {
                "backup": snapshot, "mode": "replace", "device_mode": "replace", "dry_run": True,
            })
            restoration.restore(bkp, store, devices, {
                "backup": snapshot, "mode": "replace", "device_mode": "replace",
                "revision": sim["revision"],
            })
            reloaded = {d["name"]: d["max_connections"] for d in DeviceStore(tmp).list()}
            self.assertEqual(reloaded, {"TV Sœur": 1, "TV Ami": 1, "Salon": 0})


class PerDeviceQuotaStreamManagerTests(unittest.TestCase):
    def test_three_screen_provider_sister_friend_and_backup_protected(self):
        # Abonnement 3 écrans : Sœur (1 max), Ami (1 max), 1 place réservée/libre pour secours
        mgr = StreamManager(lambda _p: 3, takeover=True)
        s_soeur = mgr.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1",
                              device="TV Sœur", device_id="dev_soeur", max_connections=1)
        s_ami_1 = mgr.acquire(kind="live", item_id="20", client="2.2.2.1", label="M6",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertEqual(mgr.count("1"), 2)

        # Ami ouvre un 2e écran (autre IP) avec ses identifiants → sa propre 1re lecture est coupée (avec cooldown),
        # Sœur N'EST JAMAIS coupée, et la 3e connexion (secours) reste libre !
        s_ami_2 = mgr.acquire(kind="live", item_id="21", client="2.2.2.2", label="Arte",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s_ami_1.cancelled.is_set())
        self.assertFalse(s_soeur.cancelled.is_set())
        self.assertFalse(s_ami_2.cancelled.is_set())
        self.assertEqual(mgr.count("1"), 2)
        self.assertTrue(mgr.in_cooldown("2.2.2.1", "TV Ami", "live", "20"))

        # Zapping d'Ami depuis la même IP (2.2.2.2) → remplacement fluide sans cooldown
        s_ami_3 = mgr.acquire(kind="live", item_id="22", client="2.2.2.2", label="France 2",
                              device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s_ami_2.cancelled.is_set())
        self.assertFalse(mgr.in_cooldown("2.2.2.2", "TV Ami", "live", "21"))
        self.assertEqual(mgr.count("1"), 2)

        # La 3e connexion (secours) est toujours immédiatement disponible !
        s_secours = mgr.acquire(kind="live", item_id="30", client="3.3.3.3", label="Canal+",
                                device="Salon", device_id="dev_salon", max_connections=0)
        self.assertFalse(s_secours.cancelled.is_set())
        self.assertFalse(s_soeur.cancelled.is_set())
        self.assertFalse(s_ami_3.cancelled.is_set())
        self.assertEqual(mgr.count("1"), 3)

    def test_no_takeover_refuses_second_screen_with_device_limit_flag(self):
        mgr = StreamManager(lambda _p: 3, takeover=False)
        s1 = mgr.acquire(kind="live", item_id="10", client="2.2.2.1", label="TF1",
                         device="TV Ami", device_id="dev_ami", max_connections=1)
        with self.assertRaises(LimitReached) as ctx:
            mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                        device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(ctx.exception.device_limit)
        self.assertEqual(ctx.exception.args[0], 1)
        self.assertFalse(s1.cancelled.is_set())
        # Même IP (zapping) continue de fonctionner même avec takeover=False
        s2 = mgr.acquire(kind="live", item_id="20", client="2.2.2.1", label="M6",
                         device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())

    def test_shared_stream_with_other_device_is_never_killed_by_device_limit(self):
        mgr = StreamManager(lambda _p: 3, takeover=True)
        # Sœur et Ami regardent TF1 ensemble (flux partagé, 1 connexion fournisseur)
        shared = mgr.acquire(kind="live", item_id="10", client="1.1.1.1", label="TF1",
                             device="TV Sœur", device_id="dev_soeur", max_connections=1)
        shared.add_viewer(client="1.1.1.1", device="TV Sœur", device_id="dev_soeur")
        shared.add_viewer(client="2.2.2.1", device="TV Ami", device_id="dev_ami")
        self.assertFalse(shared.exclusive_to_device("dev_ami"))
        # Ami ouvre M6 : le flux partagé de Sœur n'est PAS coupé
        s_ami = mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                            device="TV Ami", device_id="dev_ami", max_connections=1)
        self.assertFalse(shared.cancelled.is_set())
        self.assertFalse(s_ami.cancelled.is_set())

    def test_enforce_device_limit_trims_excess_oldest_streams(self):
        mgr = StreamManager(lambda _p: 5, takeover=True)
        s1 = mgr.acquire(kind="live", item_id="10", client="2.2.2.1", label="TF1",
                         device="TV Ami", device_id="dev_ami", max_connections=0)
        s1.started -= 60
        s2 = mgr.acquire(kind="live", item_id="20", client="2.2.2.2", label="M6",
                         device="TV Ami", device_id="dev_ami", max_connections=0)
        trimmed = mgr.enforce_device_limit("dev_ami", 1)
        self.assertEqual(trimmed, 1)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())


class EndToEndDeviceQuotaWebAndXtreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

        class MiniXtream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if "player_api.php" in self.path:
                    if "get_live_categories" in self.path:
                        body = json.dumps([{"category_id": "1", "category_name": "TNT"}]).encode()
                    elif "get_live_streams" in self.path:
                        body = json.dumps([
                            {"stream_id": 100, "name": "TF1", "category_id": "1", "num": 1},
                            {"stream_id": 101, "name": "M6", "category_id": "1", "num": 2},
                        ]).encode()
                    else:
                        body = json.dumps({
                            "user_info": {"auth": 1, "status": "Active", "max_connections": "3"},
                            "server_info": {"url": "127.0.0.1", "port": str(self.server.server_port)},
                        }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_error(404)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), MiniXtream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        up_url = f"http://127.0.0.1:{self.upstream.server_address[1]}"

        self.config = Config(
            xtream_url=up_url, username="u", password="p",
            port=0, web_port=0, data_dir=self.data_dir, enable_epg=False,
            stream_takeover=False,
        )
        self.api = XtreamAPI(self.config)
        self.store = PlaylistStore(self.data_dir)
        self.devices = DeviceStore(self.data_dir)
        self.streams = make_streams(self.config, self.api)
        self.proxy = make_server(self.config, host="127.0.0.1", port=0, api=self.api,
                                 store=self.store, streams=self.streams, devices=self.devices)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.web = make_web_server(self.config, self.api, self.store, host="127.0.0.1", port=0,
                                   streams=self.streams, devices=self.devices)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.web_base = f"http://127.0.0.1:{self.web.server_address[1]}"

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()
        self.proxy.shutdown()
        self.proxy.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.tmp.cleanup()

    def test_web_api_and_xtream_account_report_device_cap(self):
        # Créer un appareil limité à 1 écran via POST /api/devices
        req = Request(
            f"{self.web_base}/api/devices",
            data=json.dumps({"name": "TV Ami", "max_connections": 1}).encode(),
            method="POST",
            headers={
                "Origin": self.web_base,
                "Content-Type": "application/json",
                "X-Requested-With": "XtreamM3ULocal",
            },
        )
        with urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 201)
            dev = json.loads(r.read().decode())
        self.assertEqual(dev["max_connections"], 1)

        # L'API Xtream annonce bien max_connections="1" pour TV Ami (alors que l'abonnement a 3 écrans)
        emu = XtreamEmulator(self.api, self.store, self.config, streams=self.streams)
        acc = emu.account(dev, "127.0.0.1", "7777")
        self.assertEqual(acc["user_info"]["max_connections"], "1")

        # Si on abaisse ensuite le quota via PUT pendant que 2 flux tournent, l'excédent est coupé aussitôt
        s1 = self.streams.acquire(kind="live", item_id="100", client="9.9.9.1", label="TF1",
                                  device="TV Ami", device_id=dev["id"], max_connections=0)
        s1.started -= 30
        s2 = self.streams.acquire(kind="live", item_id="101", client="9.9.9.2", label="M6",
                                  device="TV Ami", device_id=dev["id"], max_connections=0)
        put_req = Request(
            f"{self.web_base}/api/devices/{dev['id']}",
            data=json.dumps({"max_connections": 1}).encode(),
            method="PUT",
            headers={
                "Origin": self.web_base,
                "Content-Type": "application/json",
                "X-Requested-With": "XtreamM3ULocal",
            },
        )
        with urlopen(put_req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue(s1.cancelled.is_set())
        self.assertFalse(s2.cancelled.is_set())

    def test_version_js_syntax_and_strict_csp(self):
        self.assertGreaterEqual(tuple(map(int, __version__.split("."))), (3, 43, 0))
        root = Path(__file__).resolve().parents[1]
        res = subprocess.run(["node", "--check", str(root / "app" / "static" / "app.js")],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(html, re.compile(r'\s(?:style|on[a-z]+)\s*=', re.I))


if __name__ == "__main__":
    unittest.main()

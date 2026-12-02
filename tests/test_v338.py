"""Tests v3.38.0 : Bot Telegram v2 (boutons, /pause, /reprendre, /backup, /diag), débit temps réel, fiabilité, audit nocturne, plages horaires, cache UI, IP bloquées et sauvegardes rotatives."""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from app import access, alerts, backups, devices as devices_mod, nightly, settings
from app.custom import PlaylistStore
from app.devices import DeviceStore
from app.server import Config
from app.streams import StreamSession
from app.web import history_payload

from .helpers import StackTestCase

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


class DeviceScheduleTests(unittest.TestCase):
    def _at(self, hour: int, minute: int = 0) -> time.struct_time:
        return time.struct_time((2026, 12, 2, hour, minute, 0, 2, 336, 0))

    def test_daytime_overnight_and_empty_schedules(self):
        # Vide = 24h/24
        self.assertTrue(devices_mod.in_schedule("", "", now=self._at(3, 0)))
        self.assertTrue(devices_mod.in_schedule("08:00", "", now=self._at(3, 0)))
        # Plage journée 08:00 -> 21:00
        self.assertTrue(devices_mod.in_schedule("08:00", "21:00", now=self._at(8, 0)))
        self.assertTrue(devices_mod.in_schedule("08:00", "21:00", now=self._at(20, 59)))
        self.assertFalse(devices_mod.in_schedule("08:00", "21:00", now=self._at(21, 0)))
        self.assertFalse(devices_mod.in_schedule("08:00", "21:00", now=self._at(7, 30)))
        # Plage à cheval sur minuit 20:00 -> 02:00
        self.assertTrue(devices_mod.in_schedule("20:00", "02:00", now=self._at(23, 30)))
        self.assertTrue(devices_mod.in_schedule("20:00", "02:00", now=self._at(1, 15)))
        self.assertFalse(devices_mod.in_schedule("20:00", "02:00", now=self._at(2, 0)))
        self.assertFalse(devices_mod.in_schedule("20:00", "02:00", now=self._at(15, 0)))

    def test_device_store_persists_and_validates_schedules(self):
        with tempfile.TemporaryDirectory() as tmp:
            ds = DeviceStore(tmp)
            dev = ds.create("Chambre", schedule_start="08:00", schedule_end="21:00")
            self.assertEqual((dev["schedule_start"], dev["schedule_end"]), ("08:00", "21:00"))
            updated = ds.update(dev["id"], {"schedule_start": "09:30", "schedule_end": "22:15"})
            self.assertEqual((updated["schedule_start"], updated["schedule_end"]), ("09:30", "22:15"))
            with self.assertRaises(devices_mod.InvalidDevice):
                ds.update(dev["id"], {"schedule_start": "25:99"})


class BitrateReliabilityAndSettingsTests(unittest.TestCase):
    def test_stream_session_realtime_bitrate_bps(self):
        s = StreamSession(kind="live", item_id="42", client="127.0.0.1", provider="1", label="TF1", virtual=False)
        self.assertEqual(s.bitrate_bps(), 0)
        s.touch(1_500_000)
        d = s.as_dict()
        self.assertIn("bitrate_bps", d)
        self.assertGreater(d["bitrate_bps"], 100_000)

    def test_history_payload_provider_reliability_metrics(self):
        now = time.time()
        hist = [
            {"started_at": now - 7200, "seconds": 3600, "switches": 0, "provider": "1", "device": "Salon", "label": "TF1"},
            {"started_at": now - 3600, "seconds": 3600, "switches": 0, "provider": "1", "device": "Salon", "label": "M6"},
            {"started_at": now - 1800, "seconds": 1800, "switches": 2, "provider": "2", "device": "Chambre", "label": "C+"},
            {"started_at": now - 900, "seconds": 1800, "switches": 0, "provider": "2", "device": "Chambre", "label": "2M"},
        ]
        payload = history_payload(hist, now=now, provider_names={"1": "Abo 1", "2": "OTT"})
        by_id = {p["id"]: p for p in payload["by_provider"]}
        self.assertEqual(by_id["1"]["stability_pct"], 100)
        self.assertEqual(by_id["1"]["switches_per_hour"], 0.0)
        self.assertEqual(by_id["2"]["stability_pct"], 50)
        self.assertEqual(by_id["2"]["switches_per_hour"], 2.0)

    def test_settings_cache_hours_and_effective_cache_seconds(self):
        old = settings.current()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                st = settings.Settings(tmp)
                settings.install(st)
                cfg = Config("http://p.invalid", "u", "p", data_dir=tmp, cache_seconds=1800)
                self.assertEqual(settings.effective_cache_seconds(cfg), 1800)
                st.update({"cache_hours": 24, "nightly_probe": True})
                self.assertEqual(settings.effective_cache_seconds(cfg), 24 * 3600)
                self.assertTrue(settings.nightly_probe())
        finally:
            settings.install(old)


class RotatingBackupsAndAuditUnitTests(unittest.TestCase):
    def test_rotating_backups_keep_max_and_reject_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlaylistStore(tmp)
            store.save({"slug": "salon", "name": "Salon", "category_ids": ["1"]})
            ds = DeviceStore(tmp)
            ds.create("TV Salon", playlist="salon")
            bm = backups.BackupManager(tmp, max_keep=3)
            for i in range(5):
                bm.create(store, ds, reason=f"r{i}")
            listed = bm.list()
            self.assertEqual(len(listed), 3)
            self.assertEqual(listed[0]["playlists"], 1)
            self.assertEqual(listed[0]["devices"], 1)
            with self.assertRaises(FileNotFoundError):
                bm.read("../devices.json")
            self.assertFalse(bm.delete("../devices.json"))
            self.assertTrue(bm.delete(listed[0]["name"]))
            self.assertEqual(len(bm.list()), 2)

    def test_gentle_channel_audit_finds_dead_and_backup_and_respects_busy(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlaylistStore(tmp)
            store.save({
                "slug": "salon", "name": "Salon", "category_ids": ["1"], "dedupe": True, "failover": True,
                "custom_groups": [{"id": "tnt", "name": "TNT", "match": "exact", "patterns": ["TF1", "M6"]}],
            })
            items = [
                {"stream_id": "10", "name": "FR: TF1 FHD", "category_id": "1", "category_ids": ["1"], "epg_id": "", "logo": "", "num": "1"},
                {"stream_id": "11", "name": "FR: TF1 HD", "category_id": "1", "category_ids": ["1"], "epg_id": "", "logo": "", "num": "2"},
                {"stream_id": "20", "name": "FR: M6 HD", "category_id": "1", "category_ids": ["1"], "epg_id": "", "logo": "", "num": "3"},
            ]
            cats = {"1": "FR | Généralistes"}

            class _Api:
                last_429 = 0.0
                def catalog(self, refresh=False, kind="live"): return items, cats
                def direct_stream(self, sid): return f"http://stream.invalid/{sid}.ts"
                def lookup(self, kind, sid): return next((i for i in items if i["stream_id"] == sid), None)

            cfg = Config("http://stream.invalid", "u", "p", data_dir=tmp)

            # Si une TV regarde -> refus propre sans aucune sonde
            busy_streams = SimpleNamespace(busy=lambda: 1)
            rep_busy = nightly.run_channel_audit(_Api(), store, busy_streams, cfg, delay=0)
            self.assertEqual(rep_busy["tested"], 0)
            self.assertIn("lecture en cours", rep_busy["stopped_reason"])

            # Libre : 10 est HS, 11 secours OK, 20 OK
            idle_streams = SimpleNamespace(busy=lambda: 0)
            def fake_probe(url):
                if url.endswith("/10.ts"):
                    return False, "HTTP 404"
                return True, "HTTP 200"

            rep = nightly.run_channel_audit(_Api(), store, idle_streams, cfg, delay=0, probe_fn=fake_probe)
            self.assertEqual((rep["tested"], rep["ok"]), (2, 1))
            self.assertEqual(len(rep["dead"]), 1)
            self.assertEqual(rep["dead"][0]["stream_id"], "10")
            self.assertEqual(rep["dead"][0]["backup_id"], "11")
            self.assertIsNotNone(nightly.read_audit(tmp))


class TelegramV2AndCallbacksTests(unittest.TestCase):
    def test_inline_buttons_pause_diag_backup_and_callback_security(self):
        lock = threading.Lock()
        updates_queue: list[dict] = []
        sent_messages: list[dict] = []
        edited_messages: list[dict] = []
        answered_cbs: list[dict] = []
        uploaded_docs: list[bytes] = []
        backlog_synced = threading.Event()

        class FakeTg(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, payload):
                data = json.dumps({"ok": True, "result": payload}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parts = urlsplit(self.path)
                method = parts.path.rsplit("/", 1)[-1]
                qs = parse_qs(parts.query)
                if method == "getMe":
                    return self._reply({"username": "TestBotV2"})
                if method == "getUpdates":
                    offset = int(qs.get("offset", ["0"])[0])
                    with lock:
                        if offset < 0:
                            backlog_synced.set()
                            return self._reply([])
                        return self._reply([u for u in updates_queue if u["update_id"] >= offset])
                self._reply({})

            def do_POST(self):
                method = urlsplit(self.path).path.rsplit("/", 1)[-1]
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                with lock:
                    if method == "sendDocument":
                        uploaded_docs.append(raw)
                    else:
                        body = json.loads(raw.decode()) if raw else {}
                        if method == "sendMessage":
                            sent_messages.append(body)
                        elif method == "editMessageText":
                            edited_messages.append(body)
                        elif method == "answerCallbackQuery":
                            answered_cbs.append(body)
                self._reply(True)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeTg)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))

        with tempfile.TemporaryDirectory() as tmp:
            store = PlaylistStore(tmp)
            store.save({"slug": "salon", "name": "Salon", "category_ids": ["1"]})
            ds = DeviceStore(tmp)
            dev = ds.create("Chambre", playlist="salon")
            guard = access.FailureGuard(max_failures=1)
            guard.fail("203.0.113.9")
            bm = backups.BackupManager(tmp)

            stopped_devs = []
            streams = SimpleNamespace(
                list=lambda: [{"id": 3, "kind": "live", "item_id": "42", "label": "TF1", "client": "192.168.0.10",
                               "provider": "1", "seconds": 120, "bytes": 10_000_000, "bitrate_bps": 1_500_000,
                               "device": "Chambre", "devices": ["Chambre"], "device_id": dev["id"], "viewers": 1, "switches": 0}],
                history=lambda: [],
                count=lambda pid=None: 1,
                limit=lambda pid="1": 1,
                stop=lambda sid, cooldown=True: True,
                stop_device=lambda did: (stopped_devs.append(did) or 1),
                health=SimpleNamespace(snapshot=lambda: {}, reset=lambda sid=None: None),
            )
            api = SimpleNamespace(
                indices=[1], names=["Abo 1"], apis=[SimpleNamespace(paused_for=lambda: 0)],
                accounts=lambda: [{"index": 1, "name": "Abo 1", "account": {"status": "Active", "exp_date": "0", "max_connections": "1"}}],
                kind_state=lambda k: SimpleNamespace(items=[1, 2]),
            )

            base = f"http://127.0.0.1:{server.server_port}"
            mgr = alerts.AlertManager(tmp, api_base=base, poll_interval=0.05, command_poll_timeout=0)
            self.addCleanup(mgr.stop)
            mgr.connect_manual("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234", "555666")
            mgr.start_watchdog(api, None, streams, devices=ds, store=store, guard=guard, backup_mgr=bm,
                               initial_delay=9999, start_commands=True)
            self.assertTrue(backlog_synced.wait(5))

            # /statut contient débit temps réel + boutons inline
            reply, markup = mgr.handle_command_rich("/statut", api=api, streams=streams, devices=ds)
            self.assertIn("1,4 Mo/s", reply)
            self.assertIn("inline_keyboard", markup)

            # /diag
            diag = mgr.handle_command("/diag", api=api, streams=streams, devices=ds, guard=guard, backup_mgr=bm)
            self.assertIn("Diagnostic rapide", diag)
            self.assertIn("IP bloquées : 1", diag)

            # /backup envoie un document multipart JSON
            mgr.handle_command("/backup", store=store, devices=ds, backup_mgr=bm)
            with lock:
                self.assertEqual(len(uploaded_docs), 1)
                self.assertIn(b"xtream-m3u-backup-", uploaded_docs[0])
                self.assertIn(b'"slug": "salon"', uploaded_docs[0])

            # /pause & /reprendre via callback_query (et rejet d'un inconnu!)
            with lock:
                updates_queue.extend([
                    {"update_id": 20, "callback_query": {"id": "cb_bad", "data": "unblock_ips",
                                                         "message": {"message_id": 99, "chat": {"id": 999999}}}},
                    {"update_id": 21, "callback_query": {"id": "cb_ok1", "data": f"pause:{dev['id']}",
                                                         "message": {"message_id": 50, "chat": {"id": 555666}}}},
                    {"update_id": 22, "callback_query": {"id": "cb_ok2", "data": "unblock_ips",
                                                         "message": {"message_id": 51, "chat": {"id": 555666}}}},
                ])
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with lock:
                    if len(edited_messages) >= 2:
                        break
                time.sleep(0.05)

            with lock:
                self.assertEqual([c["callback_query_id"] for c in answered_cbs], ["cb_ok1", "cb_ok2"])
                self.assertEqual(len(edited_messages), 2)
            self.assertTrue(ds.list()[0]["paused"])
            self.assertEqual(stopped_devs, [dev["id"]])
            self.assertEqual(guard.blocked(), [])


class WebApiV338StackTests(StackTestCase):
    def test_security_unblock_backups_api_and_js_syntax(self):
        # Syntaxe JS propre
        proc = subprocess.run(["node", "--check", str(APP_JS)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        # IP bloquées + déblocage API
        guard = self.stack.proxy.RequestHandlerClass.guard
        guard.max_failures = 1
        guard.fail("198.51.100.7")
        status, body, _ = self.get(self.stack.web_base + "/api/security/blocked")
        self.assertEqual(status, 200)
        self.assertEqual([b["ip"] for b in json.loads(body)["blocked"]], ["198.51.100.7"])
        status, data = self.send(self.stack.web_base + "/api/security/unblock", "POST", {"ip": "198.51.100.7"})
        self.assertEqual((status, data["unblocked"], data["blocked"]), (200, 1, []))

        # Instantanés rotatifs : création, liste, restauration, suppression
        self.create({"slug": "salon", "name": "Salon", "category_ids": ["1"]})
        status, created = self.send(self.stack.web_base + "/api/backups", "POST")
        self.assertEqual(status, 201)
        snap = created["created"]["name"]
        # Supprimer la playlist puis la restaurer depuis l'instantané
        self.send(self.stack.web_base + "/api/playlists/salon", "DELETE")
        self.assertEqual(json.loads(self.get(self.stack.web_base + "/api/playlists")[1]), [])
        status, res = self.send(self.stack.web_base + "/api/backups/restore", "POST",
                                {"name": snap, "mode": "replace", "include_devices": False})
        self.assertEqual(status, 200)
        self.assertEqual(res["restored"], snap)
        pls = json.loads(self.get(self.stack.web_base + "/api/playlists")[1])
        self.assertEqual([p["slug"] for p in pls], ["salon"])

        # Création appareil avec plage horaire et refus HTTP 403 si hors plage
        now_h = time.localtime().tm_hour
        start_h = (now_h + 2) % 24
        end_h = (now_h + 3) % 24
        status, dev = self.send(self.stack.web_base + "/api/devices", "POST", {
            "name": "TV Enfants", "playlist": "salon",
            "schedule_start": f"{start_h:02d}:00", "schedule_end": f"{end_h:02d}:00",
        })
        self.assertEqual(status, 201)
        status, _, _ = self.get(f"{self.stack.proxy_base}/stream/42.ts?token={dev['password']}")
        self.assertEqual(status, 403)

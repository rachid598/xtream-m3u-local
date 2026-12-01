"""Tests v3.37.0 : commandes interactives du bot Telegram (/statut, /abos, /historique, /sante, /tunnel, /recap, /stop, /aide)."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from app import alerts, settings


class _FakeHealth:
    def __init__(self, items: dict[str, int] | None = None):
        self._items = dict(items or {})
        self.reset_called = False

    def snapshot(self):
        return dict(self._items)

    def reset(self, sid=None):
        self.reset_called = True
        if sid is None:
            self._items.clear()
        else:
            self._items.pop(sid, None)


class _FakeStreams:
    def __init__(self, active=None, history=None, limits=None, health=None):
        self._active = list(active or [])
        self._history = list(history or [])
        self._limits = dict(limits or {"1": 1, "2": 3})
        self.health = _FakeHealth(health)
        self.stopped_ids = []
        self.stopped_devices = []

    def list(self):
        return list(self._active)

    def history(self):
        return list(self._history)

    def count(self, provider=None):
        return sum(1 for s in self._active if provider is None or str(s.get("provider")) == str(provider))

    def limit(self, provider="1"):
        return self._limits.get(str(provider), 1)

    def stop(self, sid, *, cooldown=True):
        before = len(self._active)
        self._active = [s for s in self._active if int(s["id"]) != int(sid)]
        if len(self._active) < before:
            self.stopped_ids.append(int(sid))
            return True
        return False

    def stop_device(self, dev_id):
        self.stopped_devices.append(dev_id)
        before = len(self._active)
        self._active = [s for s in self._active if s.get("device_id") != dev_id]
        return before - len(self._active)


class _FakeApi:
    def __init__(self):
        self.indices = [1, 2]
        self.names = ["Principal", "OTT 3 écrans"]
        self.apis = [
            SimpleNamespace(paused_for=lambda: 0),
            SimpleNamespace(paused_for=lambda: 45),
        ]
        self._now = time.time()

    def accounts(self):
        return [
            {"index": 1, "name": "Principal", "account": {"status": "Active", "exp_date": str(int(self._now + 120 * 86400)), "max_connections": "1"}},
            {"index": 2, "name": "OTT 3 écrans", "account": {"status": "Active", "exp_date": str(int(self._now + 15 * 86400)), "max_connections": "3"}},
        ]

    def lookup(self, kind, sid):
        return {"42": {"name": "TF1 4K"}, "99": {"name": "Canal+ Sport"}}.get(str(sid))


class _FakeTunnel:
    def __init__(self, state="connected", host="tv.example.fr"):
        self._st = {"enabled": True, "state": state, "hostname": host}

    def status(self):
        return dict(self._st)


class _FakeDevices:
    def __init__(self):
        self._devs = [
            {"id": "d1", "name": "Salon", "paused": False},
            {"id": "d2", "name": "Chambre", "paused": False},
            {"id": "d3", "name": "Tablette", "paused": True},
        ]

    def list(self):
        return list(self._devs)


class TelegramCommandsUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mgr = alerts.AlertManager(self.tmp.name, command_poll_timeout=0)
        now = time.time()
        self.streams = _FakeStreams(
            active=[
                {
                    "id": 7, "kind": "live", "item_id": "42", "label": "TF1", "channel": "TF1",
                    "client": "192.168.0.20", "provider": "2", "seconds": 2520, "bytes": 1_500_000_000,
                    "device": "Salon", "devices": ["Salon"], "device_id": "d1", "viewers": 1, "switches": 2,
                },
                {
                    "id": 8, "kind": "vod", "item_id": "501", "label": "Dune (2024)",
                    "client": "192.168.0.30", "provider": "1", "seconds": 300, "bytes": 45_000_000,
                    "device": "Chambre", "devices": ["Chambre"], "device_id": "d2", "viewers": 1, "switches": 0,
                },
            ],
            history=[
                {"started_at": now - 3600, "seconds": 3600, "switches": 3, "device": "Salon", "label": "TF1"},
                {"started_at": now - 7200, "seconds": 1800, "switches": 0, "device": "Maman", "label": "2M"},
                {"started_at": now - 3 * 86400, "seconds": 900, "switches": 4, "device": "Salon", "label": "beIN Sports 1"},
            ],
            health={"42": 1800},
        )
        self.api = _FakeApi()
        self.tunnel = _FakeTunnel()
        self.devices = _FakeDevices()

    def test_statut_shows_active_viewers_duration_switches_and_summary(self):
        reply = self.mgr.handle_command(
            "/statut@MonBot", api=self.api, tunnel_mgr=self.tunnel, streams=self.streams, devices=self.devices
        )
        self.assertIn("2 lecture(s) en cours", reply)
        self.assertIn("#7 Salon → TF1", reply)
        self.assertIn("depuis 42 min", reply)
        self.assertIn("🔁 2 bascules", reply)
        self.assertIn("OTT 3 écrans", reply)
        self.assertIn("#8 Chambre → Dune (2024)", reply)
        self.assertIn("✅ stable", reply)
        self.assertIn("Quarantaine : 1 flux", reply)
        self.assertIn("🟢 connected (tv.example.fr)", reply)
        self.assertIn("1 appareil(s) en pause", reply)

    def test_statut_idle_when_no_streams(self):
        empty = _FakeStreams()
        reply = self.mgr.handle_command("/status", api=self.api, tunnel_mgr=self.tunnel, streams=empty)
        self.assertIn("Aucune lecture en cours", reply)

    def test_abos_lists_all_providers_with_expiries_and_pause(self):
        reply = self.mgr.handle_command("/abos", api=self.api, streams=self.streams)
        self.assertIn("Abonnements (2)", reply)
        self.assertIn("Principal", reply)
        self.assertIn("OTT 3 écrans", reply)
        self.assertIn("pause 429 (45 s)", reply)
        self.assertIn("1/1 conn.", reply)
        self.assertIn("1/3 conn.", reply)

    def test_historique_filters_last_24h_and_shows_switches(self):
        reply = self.mgr.handle_command("/historique", streams=self.streams)
        self.assertIn("2 lecture(s)", reply)  # ignore celle d'il y a 3 jours
        self.assertIn("3 bascule(s)", reply)
        self.assertIn("Salon → TF1", reply)
        self.assertIn("Maman → 2M", reply)
        self.assertNotIn("beIN Sports 1", reply)

    def test_sante_and_sante_reset(self):
        reply = self.mgr.handle_command("/sante", streams=self.streams, api=self.api)
        self.assertIn("TF1 4K (#42)", reply)
        self.assertIn("beIN Sports 1 (4)", reply)
        reset = self.mgr.handle_command("/sante reset", streams=self.streams, api=self.api)
        self.assertIn("réinitialisée", reset)
        self.assertTrue(self.streams.health.reset_called)
        after = self.mgr.handle_command("/sante", streams=self.streams, api=self.api)
        self.assertIn("Aucun flux en quarantaine", after)

    def test_tunnel_and_aide_and_unknown_and_plain_text(self):
        old = settings.current()
        try:
            st = settings.Settings(self.tmp.name)
            st.update({"public_hosts": ["tv2.example.fr"]})
            settings.install(st)
            reply = self.mgr.handle_command("/tunnel", tunnel_mgr=self.tunnel, devices=self.devices)
            self.assertIn("https://tv.example.fr", reply)
            self.assertIn("https://tv2.example.fr", reply)
            self.assertIn("3 configuré(s)", reply)
            self.assertIn("Tablette", reply)
        finally:
            settings.install(old)

        help_txt = self.mgr.handle_command("/aide")
        for cmd in ("/statut", "/abos", "/historique", "/sante", "/tunnel", "/recap", "/stop"):
            self.assertIn(cmd, help_txt)
        self.assertIn("Commande inconnue", self.mgr.handle_command("/nimportequoi"))
        self.assertIsNone(self.mgr.handle_command("bonjour sans slash"))

    def test_stop_by_id_and_by_device_name(self):
        listing = self.mgr.handle_command("/stop", streams=self.streams, devices=self.devices)
        self.assertIn("/stop 7 — Salon → TF1", listing)
        res1 = self.mgr.handle_command("/stop #7", streams=self.streams, devices=self.devices)
        self.assertIn("Lecture #7 coupée", res1)
        self.assertEqual(self.streams.stopped_ids, [7])
        res2 = self.mgr.handle_command("/stop chambre", streams=self.streams, devices=self.devices)
        self.assertIn("1 lecture(s) coupée(s)", res2)
        self.assertEqual(self.streams.stopped_ids, [7, 8])
        res3 = self.mgr.handle_command("/stop 99", streams=self.streams, devices=self.devices)
        self.assertIn("Aucune lecture active", res3)


class TelegramCommandPollingLiveTests(unittest.TestCase):
    """Test bout-en-bout du thread _poll_commands contre un faux serveur api.telegram.org."""

    def test_polling_replies_only_to_paired_chat_and_registers_commands(self):
        lock = threading.Lock()
        updates_queue: list[dict] = [
            {"update_id": 1, "message": {"chat": {"id": 777888}, "text": "/stop 5"}},  # ancien message avant démarrage : ignoré
        ]
        sent_messages: list[dict] = []
        registered_commands: list[list[dict]] = []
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
                    return self._reply({"username": "TestXtreamBot"})
                if method == "getUpdates":
                    offset = int(qs.get("offset", ["0"])[0])
                    with lock:
                        if offset < 0:
                            backlog_synced.set()
                            return self._reply(updates_queue[-1:] if updates_queue else [])
                        ready = [u for u in updates_queue if u["update_id"] >= offset]
                    return self._reply(ready)
                self._reply({})

            def do_POST(self):
                method = urlsplit(self.path).path.rsplit("/", 1)[-1]
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode()) if length else {}
                with lock:
                    if method == "sendMessage":
                        sent_messages.append(body)
                    elif method == "setMyCommands":
                        registered_commands.append(body.get("commands") or [])
                self._reply(True)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeTg)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))

        with tempfile.TemporaryDirectory() as tmp:
            base = f"http://127.0.0.1:{server.server_port}"
            mgr = alerts.AlertManager(tmp, api_base=base, poll_interval=0.05, command_poll_timeout=0)
            self.addCleanup(mgr.stop)
            mgr.connect_manual("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234", "777888")

            streams = _FakeStreams(active=[{
                "id": 5, "kind": "live", "item_id": "42", "label": "TF1", "channel": "TF1",
                "client": "192.168.0.15", "provider": "1", "seconds": 900, "bytes": 0,
                "device": "Salon", "devices": ["Salon"], "device_id": "d1", "viewers": 1, "switches": 1,
            }])
            mgr.start_watchdog(_FakeApi(), _FakeTunnel(), streams, _FakeDevices(), initial_delay=9999, start_commands=True)

            # Attendre setMyCommands + synchronisation initiale du backlog avant d'envoyer de nouvelles commandes.
            self.assertTrue(backlog_synced.wait(5), "synchronisation initiale getUpdates attendue")
            self.assertTrue(registered_commands, "setMyCommands doit être appelé")
            self.assertEqual([c["command"] for c in registered_commands[0]], [c["command"] for c in alerts.BOT_COMMANDS])
            # L'ancien /stop 5 (update_id=1) a bien été sauté.
            self.assertEqual(streams.stopped_ids, [])

            with lock:
                updates_queue.extend([
                    {"update_id": 10, "message": {"chat": {"id": 999999}, "text": "/statut"}},  # inconnu : ignoré !
                    {"update_id": 11, "message": {"chat": {"id": 777888}, "text": "/statut"}},
                    {"update_id": 12, "message": {"chat": {"id": 777888}, "text": "/stop 5"}},
                ])

            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with lock:
                    if len(sent_messages) >= 3:  # 1 bienvenue + 2 réponses (/statut, /stop 5)
                        break
                time.sleep(0.05)

            with lock:
                replies = list(sent_messages)
            # Aucune réponse envoyée à l'inconnu 999999 !
            self.assertTrue(all(str(m["chat_id"]) == "777888" for m in replies))
            self.assertEqual(len(replies), 3)
            self.assertIn("#5 Salon → TF1", replies[1]["text"])
            self.assertIn("🔁 1 bascule", replies[1]["text"])
            self.assertIn("Lecture #5 coupée", replies[2]["text"])
            self.assertEqual(streams.stopped_ids, [5])

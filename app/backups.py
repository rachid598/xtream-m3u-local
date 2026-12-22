"""Sauvegardes locales rotatives (7 derniers instantanés dans ``DATA_DIR/backups/``).

Chaque fichier JSON reprend exactement le format portable de ``/api/backup`` (playlists + appareils,
sans aucun identifiant fournisseur ni jeton Telegram), stocké avec des droits ``0600``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from . import __version__

LOG = logging.getLogger("xtream-m3u-local.backups")
NAME_RE = re.compile(r"^backup-\d{8}-\d{6}(?:-\d{1,3})?\.json$")
MAX_BACKUPS = 7


def build_backup_payload(store, devices=None, *, reason: str = "") -> dict:
    """Construit la sauvegarde portable (playlists + appareils, aucun identifiant fournisseur)."""
    payload: dict = {
        "format": "xtream-m3u-local-backup",
        "version": __version__,
        "exported_at": int(time.time()),
        "playlists": store.list() if store is not None else [],
    }
    if reason:
        payload["reason"] = reason[:40]
    if devices is not None:
        payload["devices"] = devices.export()
    return payload


def _sequence(path: Path) -> tuple[str, int]:
    # Le fichier sans suffixe précède -1, -2, …, -10 dans la même seconde.
    _, day, clock, *suffix = path.stem.split("-")
    return day + clock, int(suffix[0]) if suffix else 0


class BackupManager:
    def __init__(self, data_dir: str, *, max_keep: int = MAX_BACKUPS) -> None:
        self.root = Path(data_dir) / "backups"
        self.max_keep = max(1, int(max_keep))
        self._lock = threading.RLock()
        self._last_auto = 0.0

    def _entry_meta(self, path: Path) -> dict | None:
        try:
            st = path.stat()
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("playlists"), list):
            return None
        playlists = data["playlists"]
        try:
            created = int(data.get("exported_at") or st.st_mtime)
        except (ValueError, TypeError, OverflowError):
            created = int(st.st_mtime)
        devs_raw = data.get("devices")
        dev_list = devs_raw.get("devices") if isinstance(devs_raw, dict) and isinstance(devs_raw.get("devices"), list) else []
        return {
            "name": path.name,
            "created_at": created,
            "size": st.st_size,
            "playlists": len(playlists),
            "devices": len(dev_list),
            "reason": str(data.get("reason") or "auto"),
        }

    def list(self) -> list[dict]:
        with self._lock:
            if not self.root.is_dir():
                return []
            files = sorted((p for p in self.root.iterdir() if p.is_file() and NAME_RE.fullmatch(p.name)),
                           key=_sequence, reverse=True)
            rows = []
            for p in files:
                meta = self._entry_meta(p)
                if meta is not None:
                    rows.append(meta)
            return rows

    def create(self, store, devices=None, *, reason: str = "auto", min_interval: float = 0.0) -> dict | None:
        """Crée un instantané horodaté et ne conserve que les ``max_keep`` plus récents."""
        if store is None:
            return None
        now_mono = time.monotonic()
        with self._lock:
            if min_interval > 0 and self._last_auto > 0 and (now_mono - self._last_auto) < min_interval:
                return None
            try:
                payload = build_backup_payload(store, devices, reason=reason)
            except Exception as exc:
                LOG.warning("Instantané de sauvegarde ignoré (%s)", exc)
                return None
            self.root.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(payload["exported_at"]))
            target = self.root / f"backup-{stamp}.json"
            existing = [_sequence(p)[1] for p in self.root.glob(f"backup-{stamp}*.json")
                        if NAME_RE.fullmatch(p.name)]
            if existing:
                suffix = max(existing) + 1
                if suffix > 999:
                    raise RuntimeError("Trop de sauvegardes pendant la même seconde")
                target = self.root / f"backup-{stamp}-{suffix}.json"
            fd, tmp = tempfile.mkstemp(prefix=".bak-", suffix=".tmp", dir=str(self.root))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=1)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, 0o600)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            if reason == "auto":
                self._last_auto = now_mono
            # Rotation : garder au plus max_keep instantanés.
            files = sorted((p for p in self.root.iterdir() if p.is_file() and NAME_RE.fullmatch(p.name)),
                           key=_sequence, reverse=True)
            for old in files[self.max_keep:]:
                try:
                    old.unlink()
                except OSError:
                    pass
            return self._entry_meta(target)

    def read(self, name: str) -> dict:
        clean = str(name or "").strip()
        if not NAME_RE.fullmatch(clean):
            raise FileNotFoundError("Nom de sauvegarde invalide")
        path = self.root / clean
        if not path.is_file():
            raise FileNotFoundError(clean)
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("playlists"), list):
            raise ValueError("Sauvegarde corrompue")
        return data

    def delete(self, name: str) -> bool:
        clean = str(name or "").strip()
        if not NAME_RE.fullmatch(clean):
            return False
        with self._lock:
            path = self.root / clean
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False


_BACKUPS: BackupManager | None = None


def install(manager: BackupManager | None) -> None:
    global _BACKUPS
    _BACKUPS = manager


def current() -> BackupManager | None:
    return _BACKUPS

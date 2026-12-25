"""Sauvegardes locales rotatives (7 derniers instantanés dans ``DATA_DIR/backups/``).

Chaque fichier JSON reprend le format portable de ``/api/backup`` (playlists + appareils). Depuis la 4.1, il
contient aussi ``private`` : ``settings.json`` (personnes, connexions…) et ``providers.json`` (abonnements ajoutés
dans l'interface, avec leurs codes). Ces copies restent donc sur le serveur (droits ``0600``) : aucune route ne
les envoie. Le jeton Telegram et le tunnel n'y sont pas : un retour en arrière n'y touche pas.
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
PRIVATE_FILES = ("settings.json", "providers.json")
# Copies demandées ou faites avant une mise à jour : comptées à part, les copies automatiques ne les chassent pas.
KEPT_APART = ("manual", "update")
VERSION_FILE = ".version"


def read_private(data_dir: str | Path) -> dict:
    """Contenu exact de ``PRIVATE_FILES`` (``None`` : fichier absent). ``ValueError`` si l'un est illisible."""
    content = {}
    for name in PRIVATE_FILES:
        try:
            content[name] = json.loads((Path(data_dir) / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            content[name] = None
    return content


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
            "version": str(data.get("version") or ""),
            "complete": isinstance(data.get("private"), dict),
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
                try:
                    payload["private"] = read_private(self.root.parent)
                except (OSError, ValueError):
                    LOG.warning("Réglages ou abonnements illisibles : copie faite sans eux")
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
            kept: dict[str, int] = {}
            for path in files:
                group = (self._entry_meta(path) or {}).get("reason", "")
                group = group if group in KEPT_APART else "auto"
                kept[group] = kept.get(group, 0) + 1
                if kept[group] > self.max_keep:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            return self._entry_meta(target)

    def _has_data(self) -> bool:
        return any((self.root.parent / name).exists() for name in ("playlists.json", "devices.json", *PRIVATE_FILES))

    def before_change(self, store, devices=None, *, min_interval: float = 3600.0) -> dict | None:
        """Copie l'état tel qu'il est avant une série de changements, sauf s'il est déjà dans la dernière copie."""
        with self._lock:
            recent = self._last_auto > 0 and time.monotonic() - self._last_auto < min_interval
            if store is None or recent or not self._has_data():
                return None
            try:
                newest = next(iter(self.list()), None)
                if newest is not None and newest["complete"]:
                    saved = self.read(newest["name"])
                    now = build_backup_payload(store, devices)
                    now["private"] = read_private(self.root.parent)
                    if all(saved.get(key) == now[key] for key in ("playlists", "devices", "private")):
                        return None
            except (OSError, ValueError, RuntimeError):
                pass                     # comparaison impossible : une copie de plus ne gêne pas
            return self.create(store, devices)

    def before_update(self, store, devices=None) -> dict | None:
        """Au premier démarrage d'une version, copie les données telles que la version précédente les a laissées."""
        marker = self.root.parent / VERSION_FILE
        try:
            if marker.read_text(encoding="utf-8").strip() == __version__:
                return None
        except (OSError, ValueError):
            pass
        meta = None
        try:
            if self._has_data():
                meta = self.create(store, devices, reason="update")
                if meta is None:
                    return None          # copie impossible : nouvel essai au prochain démarrage
            marker.write_text(__version__ + "\n", encoding="utf-8")
        except (OSError, RuntimeError) as exc:
            LOG.warning("Copie avant mise à jour impossible (%s)", exc)
        return meta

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

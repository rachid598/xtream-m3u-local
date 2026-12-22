"""Plan commun aux imports JSON et aux instantanés locaux. Aucun secret dans la simulation."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import tempfile
from pathlib import Path

from .backups import BackupManager
from .custom import InvalidPlaylist, PlaylistStore
from .devices import DeviceStore, InvalidDevice, MAX_DEVICES

_REVISION_KEY = secrets.token_bytes(32)
_PENDING = ".restore-pending"
_FILES = ("playlists.json", "devices.json")


class RestoreConflict(ValueError):
    """Les données ont changé ou le projet d'import demande une décision."""


def _sync(directory: Path) -> None:
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def recover(data_dir: str | Path) -> None:
    """Annule une publication interrompue, y compris si la reprise a elle-même été interrompue."""
    root = Path(data_dir)
    journal = root / _PENDING
    if not journal.is_dir():
        return
    for name in _FILES:
        previous = journal / (name + ".old")
        if previous.exists():
            os.replace(previous, root / name)
        elif (journal / (name + ".absent")).exists():
            (root / name).unlink(missing_ok=True)
    _sync(root)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        os.replace(journal, Path(tmp) / "rolled-back")
        _sync(root)


def _publish(store: PlaylistStore, devices: DeviceStore, playlists: list[dict], config: dict | None) -> None:
    root = store.path.parent
    journal = root / _PENDING
    if journal.exists():
        raise RuntimeError("Restauration interrompue. Redémarre le service pour terminer la récupération.")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "stage"
        staged = PlaylistStore(str(stage))
        staged._write(playlists)
        if config is not None:
            DeviceStore(str(stage))._write(config)
        files = _FILES if config is not None else _FILES[:1]
        for name in files:
            path = root / name
            if path.exists():
                # Conserver les octets et les droits des anciens fichiers, indépendamment de la rotation.
                previous = stage / (name + ".old")
                with path.open("rb") as src, previous.open("wb") as dst:
                    dst.write(src.read())
                    dst.flush()
                    os.fsync(dst.fileno())
                os.chmod(previous, 0o600 if name == "devices.json" else 0o644)
            else:
                (stage / (name + ".absent")).touch()
        store.backup_previous()
        _sync(stage)
        os.replace(stage, journal)
        try:
            _sync(root)
            for name in files:
                os.replace(journal / name, root / name)
            _sync(root)
            # Une fois le journal retiré, les deux nouvelles versions sont en place.
            os.replace(journal, stage)
        except OSError:
            recover(root)
            raise
        finally:
            devices._cache = None
        _sync(root)


def _device_plan(devices: DeviceStore, before: dict, raw: object, mode: str) -> tuple[dict, list[str]]:
    if mode == "keep":
        return before, []
    incoming = devices.validate_restore(raw)
    if mode == "replace":
        return incoming, []
    if mode != "merge":
        raise InvalidDevice("Mode appareils inconnu")
    # Une identité ou un code déjà utilisé ne doit jamais changer de TV en fusion.
    merged = list(before["devices"])
    conflicts = []
    for item in incoming["devices"]:
        existing = [d for d in merged if any(d.get(k) and d[k] == item[k]
                                            for k in ("id", "username", "password"))]
        if not existing:
            merged.append(item)
        elif len(existing) != 1 or any(existing[0].get(k) != v for k, v in item.items()
                                       if k not in ("id", "created_at")):
            conflicts.append(item["name"])
    if len(merged) > MAX_DEVICES:
        raise InvalidDevice(f"La fusion dépasse le maximum de {MAX_DEVICES} appareils")
    settings = before if devices._path.exists() else incoming
    return {**settings, "devices": merged}, conflicts


def _changes(before: list, after: list, key: str, fields: tuple) -> list:
    old = {r[key]: r for r in before}
    new = {r[key]: r for r in after}
    rows = []
    for ident in dict.fromkeys([*new, *old]):
        row = new.get(ident) or old[ident]
        action = ("removed" if ident not in new else "added" if ident not in old
                  else "kept" if new[ident] == old[ident] else "updated")
        rows.append({"action": action, **{k: row.get(k, "") for k in fields}})
    return rows


def restore(manager: BackupManager, store: PlaylistStore, devices: DeviceStore,
            body: dict, *, local: bool = False) -> dict:
    """Garder le même ordre de verrouillage que BackupManager.create pour tout le cycle."""
    with manager._lock, store._lock, devices._lock:
        if not isinstance(body.get("dry_run", False), bool):
            raise InvalidPlaylist("Le choix de simulation doit être un booléen")
        name = str(body.get("name") or "").strip()
        backup = manager.read(name) if local else body.get("backup")
        if not isinstance(backup, dict) or not isinstance(backup.get("playlists"), list):
            raise InvalidPlaylist("Liste de playlists absente ou invalide dans la sauvegarde")
        mode = body.get("mode", "replace" if local else "merge")
        has_devices = backup.get("devices") is not None
        device_mode = body.get("device_mode", mode if body.get("include_devices", local) and has_devices else "keep")
        if not has_devices and "device_mode" in body and device_mode != "keep":
            raise InvalidDevice("Cette sauvegarde ne contient pas d’appareils. Choisis de garder les appareils actuels.")
        original, current = store.list(), devices.export()
        playlists, result = store.plan_restore(backup["playlists"], mode=mode)
        config, conflicts = _device_plan(devices, current, backup.get("devices"), device_mode)
        slugs = {p["slug"] for p in playlists}
        assignments = body.get("assignments", {})
        if not isinstance(assignments, dict):
            raise InvalidDevice("Affectations invalides")
        final = [dict(d) for d in config["devices"]]
        for index, slug in assignments.items():
            if (not isinstance(index, str) or not index.isascii() or not index.isdecimal()
                    or len(index) > 3 or int(index) >= len(final) or not isinstance(slug, str) or slug not in slugs):
                raise InvalidDevice("Affectation inconnue, relance la simulation")
            final[int(index)]["playlist"] = slug
        config = {**config, "devices": final}
        detached = [i for i, d in enumerate(final) if d.get("playlist") and d["playlist"] not in slugs]
        device_rows = _changes(current["devices"], final, "username", ("name", "playlist"))
        playlist_rows = _changes(original, playlists, "slug", ("slug", "name"))
        # L'empreinte porte sur les entrées, avant réparation des anciens ID et dates manquants.
        raw = json.dumps([original, current, backup, mode, device_mode, assignments],
                         sort_keys=True, ensure_ascii=False).encode()
        revision = hmac.digest(_REVISION_KEY, raw, "sha256").hex()
        if body.get("dry_run") is True:
            return {"revision": revision, "playlists": playlist_rows, "devices": device_rows,
                    "detached": detached, "conflicts": conflicts, "has_devices": has_devices,
                    "token_changed": current["require_token"] != config["require_token"],
                    "requires_token": config["require_token"]}
        if "revision" in body and body["revision"] != revision:
            raise RestoreConflict("Les données ont changé. Relance la simulation avant de confirmer.")
        if detached:
            raise RestoreConflict("Des appareils perdraient leur playlist. Simule la restauration pour les réaffecter.")
        if ((original and not playlists) or any(row["action"] == "removed" for row in device_rows)
                or assignments) and body.get("revision") != revision:
            raise RestoreConflict("Simule et confirme les suppressions ou réaffectations avant la restauration.")
        try:
            meta = manager.create(store, devices, reason="pre-restore", min_interval=0)
            copy = manager.read(meta["name"]) if meta else {}
            if copy.get("playlists") != original or copy.get("devices") != current:
                raise ValueError("Instantané incomplet")
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            raise RuntimeError("Copie de sécurité impossible à vérifier. Restauration annulée.") from exc
        _publish(store, devices, playlists, config if config != current else None)
        if local:
            result["restored"] = name
        return result

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_MOVED_ITEMS = (
    "conversations.json",
    "memory.json",
    "model_registry.json",
    "model_packages",
    "workspace",
    "skills",
)
_COPIED_ITEMS = ("prompts",)


def _stage_move(source: Path, destination: Path, journal: Path) -> None:
    # shutil.move may copy between volumes. Keep a partial copy out of the live path.
    transfer = Path(tempfile.mkdtemp(prefix=".darllm-transfer-", dir=destination.parent))
    receipt = journal / transfer.name
    receipt.write_text(f"{source}\n{transfer}\n{destination}\n", encoding="utf-8")
    try:
        staged = transfer / "item"
        shutil.move(str(source), str(staged))
        staged.rename(destination)
    finally:
        # If a partial transfer exists, preserve it and the receipt for recovery.
        if not any(transfer.iterdir()) and (source.exists() or destination.exists()):
            transfer.rmdir()
            receipt.unlink()


def prepare_user_data_dir(project_root: Path) -> Path:
    """Move live state out of the source tree and return the per-user data root."""
    if os.name == "nt":
        parent = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        parent = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    user_root = parent / "DarLLM"
    legacy_data = Path(project_root).resolve() / "data"
    user_data = user_root / "data"
    user_root.mkdir(parents=True, exist_ok=True)
    if legacy_data.resolve() == user_data.resolve():
        user_data.mkdir(exist_ok=True)
        return user_root
    operations: list[tuple[Path, Path]] = []
    journal = user_root / ".migration-pending"
    try:
        journal.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(f"Migration active or interrupted; review '{journal}' before retrying.") from exc
    try:
        for name in _MOVED_ITEMS:
            source, destination = legacy_data / name, user_data / name
            if not source.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                _stage_move(source, destination, journal)
                operations.append((destination, source))
                continue

            # Keep the existing AppData state authoritative, while preserving any
            # conflicting legacy item outside the source tree for manual recovery.
            backup_root = user_root / "legacy_imports"
            backup = backup_root / name
            suffix = 1
            while backup.exists():
                backup = backup_root / f"{name}.{suffix}"
                suffix += 1
            backup.parent.mkdir(parents=True, exist_ok=True)
            _stage_move(source, backup, journal)
            operations.append((backup, source))

        for name in _COPIED_ITEMS:
            source, destination = legacy_data / name, user_data / name
            if source.is_dir() and not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
                    staged = Path(staging) / name
                    shutil.copytree(source, staged)
                    staged.rename(destination)

        user_data.mkdir(parents=True, exist_ok=True)
        return user_root
    except (OSError, shutil.Error) as exc:
        rollback_errors: list[str] = []
        for moved, original in reversed(operations):
            try:
                if moved.exists() and not original.exists():
                    original.parent.mkdir(parents=True, exist_ok=True)
                    _stage_move(moved, original, journal)
            except (OSError, shutil.Error) as rollback_exc:
                rollback_errors.append(str(rollback_exc))
        detail = f"Failed to migrate user data to '{user_data}': {exc}"
        if rollback_errors:
            detail += " Rollback was incomplete: " + "; ".join(rollback_errors)
            (journal / "rollback.txt").write_text(detail, encoding="utf-8")
        if any(journal.iterdir()):
            detail += f" Preserve and review '{journal}' before retrying."
        raise RuntimeError(detail) from exc
    finally:
        if not any(journal.iterdir()):
            journal.rmdir()

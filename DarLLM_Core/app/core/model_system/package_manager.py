from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

logger = logging.getLogger(__name__)

import json
import hashlib
import re
import shutil


_PACKAGE_LOCK = threading.RLock()
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.core.file_lock import file_lock
from app.core.models import ModelInfo
from app.core.store_recovery import atomic_write_text, quarantine_corrupt_store
from app.core.model_system.package_inspector import ModelPackageInspector
from app.core.model_system.package_validator import ModelPackageValidator


# Formats that an engine can answer with today. Others are refused before any copying.
RUNNABLE_FORMATS = frozenset({"gguf"})


class UnsupportedModelFormat(ValueError):
    """No engine here can run this kind of model file."""

    def __init__(self, found: str) -> None:
        super().__init__(f"No engine can run {found or 'this kind of'} models yet. Choose a GGUF file.")


class ModelPackageManager:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.packages_dir = base_dir / "data" / "model_packages"
        self._incoming = self.packages_dir.resolve() / ".incoming"
        self.registry_path = base_dir / "data" / "model_packages.json"
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.registry_path.with_suffix(".lock")
        self.inspector = ModelPackageInspector()
        self.validator = ModelPackageValidator()
        self.packages: dict[str, dict[str, Any]] = {}
        self._runtime_remover: Callable[[str], None] | None = None
        self._runtime_validator: Callable[[str], None] | None = None
        self._load_registry()

    def set_runtime_remover(self, callback: Callable[[str], None] | None) -> None:
        self._runtime_remover = callback

    def set_runtime_validator(self, callback: Callable[[str], None] | None) -> None:
        self._runtime_validator = callback

    @contextmanager
    def _registry_lock(self):
        with _PACKAGE_LOCK, file_lock(self.lock_path):
            yield

    def _load_registry(self) -> None:
        with self._registry_lock():
            self._load_registry_unlocked()

    def _load_registry_unlocked(self) -> None:
        self._registry_version = None
        if not self.registry_path.exists():
            self.packages = {}
            return
        try:
            text = self.registry_path.read_text(encoding="utf-8")
            raw = json.loads(text)
        except OSError as exc:
            raise RuntimeError("Package registry could not be read; existing data was preserved.") from exc
        except (ValueError, RecursionError):
            quarantine_corrupt_store(self.registry_path)
            self.packages = {}
            return
        if not isinstance(raw, dict):
            quarantine_corrupt_store(self.registry_path)
            self.packages = {}
            return
        self.packages = raw
        self._registry_version = hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _save_registry(self) -> None:
        with self._registry_lock():
            self._save_registry_unlocked()

    def _save_registry_unlocked(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            current = self.registry_path.read_text(encoding="utf-8")
            version = hashlib.sha256(current.encode("utf-8")).hexdigest()
        except FileNotFoundError:
            version = None
        except (OSError, UnicodeError) as exc:
            raise RuntimeError("Package registry could not be read; existing data was preserved.") from exc
        if version != self._registry_version:
            raise RuntimeError("Package registry changed; reload before retrying the operation.")
        text = json.dumps(self.packages, ensure_ascii=False, indent=2)
        atomic_write_text(self.registry_path, text)
        self._registry_version = hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _safe_id(name: str) -> str:
        cleaned = re.sub(
            r"[^a-z0-9.-]+",
            "-",
            str(name).strip().lower(),
        )
        cleaned = re.sub(r"-+", "-", cleaned).strip(".-")
        return cleaned or "model-package"

    def validate_archive(self, path: str | Path) -> dict[str, Any]:
        return self.validator.validate_archive(path)

    def inspect_archive(self, path: str | Path) -> dict[str, Any]:
        return self.inspector.inspect(path)

    def _existing_by_sha256(self, sha256: str) -> dict[str, Any] | None:
        for record in self.packages.values():
            validator = record.get("model_info", {}).get("validator", {})
            stored = validator.get("gguf_sha256") or validator.get("model_sha256")
            if stored == sha256:
                result = dict(record)
                result["already_exists"] = True
                return result

        for record in self.packages.values():
            archive_value = record.get("archive")
            if not archive_value:
                continue

            archive = Path(str(archive_value)).resolve()
            if not archive.exists():
                continue

            try:
                validation = self.validator.validate_archive(archive)
            except Exception:
                logger.exception("Archive %s could not be checked.", archive)
                continue

            old_sha = validation.get("gguf_sha256") or validation.get("model_sha256")
            if not old_sha:
                continue

            record.setdefault("model_info", {})["validator"] = validation
            self._save_registry()

            if old_sha == sha256:
                result = dict(record)
                result["already_exists"] = True
                return result

        return None

    def add_archive(
        self,
        path: str | Path,
        *,
        copy_into_manager: bool = True,
        formats: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Register an archive. ``formats`` limits which kinds of model are accepted."""
        source = Path(path).expanduser().resolve()
        validation = self.validator.validate_archive(source)
        if formats is not None and validation["model_format"] not in formats:
            raise UnsupportedModelFormat(str(validation["model_format"]))

        digest = validation.get("gguf_sha256") or validation.get("model_sha256")
        duplicate = self._existing_by_sha256(str(digest)) if digest else None

        if duplicate is not None:
            return duplicate

        info = self.inspector.inspect(source)

        base_id = self._safe_id(source.stem)
        package_id = base_id
        counter = 2

        while package_id in self.packages:
            package_id = f"{base_id}-{counter}"
            counter += 1

        self.packages_dir.mkdir(parents=True, exist_ok=True)
        destination = self.packages_dir / f"{package_id}.zip"

        if self._incoming in source.parents:
            source.replace(destination)
        elif copy_into_manager:
            shutil.copy2(source, destination)
        else:
            destination = source

        record = {
            "id": package_id,
            "name": source.stem,
            "archive": str(destination),
            "archive_name": destination.name,
            "archive_size_bytes": destination.stat().st_size,
            "added_at": datetime.now(timezone.utc).isoformat(),
            "installed": False,
            "validated_static": True,
            "runtime_validated": False,
            "install_dir": None,
            "model_info": {
                "package_kind": info.get("package_kind"),
                "formats": info.get("formats", []),
                "model_files": info.get("model_files", []),
                "config_files": info.get("config_files", []),
                "capabilities": info.get("capabilities", []),
                "config": info.get("config", {}),
                "validator": validation,
            },
        }

        self.packages[package_id] = record
        self._save_registry()
        return record

    def add_model_file(
        self,
        path: str | Path,
        *,
        copy_into_manager: bool = True,
    ) -> dict[str, Any]:
        source = Path(path).expanduser().resolve()

        if source.suffix.lower() == ".zip":
            return self.add_archive(
                source,
                copy_into_manager=copy_into_manager,
                formats=RUNNABLE_FORMATS,
            )

        suffix = source.suffix.lower()
        extensionless_gguf = False
        if not suffix and source.exists() and source.is_file():
            try:
                with source.open("rb") as handle:
                    extensionless_gguf = handle.read(4) == b"GGUF"
            except OSError:
                extensionless_gguf = False

        if suffix.lstrip(".") not in RUNNABLE_FORMATS and not extensionless_gguf:
            raise UnsupportedModelFormat(suffix)

        if not source.exists() or not source.is_file():
            raise FileNotFoundError(
                f"Model file not found: {source}"
            )

        temp_dir = self._incoming
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_zip = temp_dir / f"{source.stem}.zip"

        if temp_zip.exists():
            temp_zip.unlink()

        try:
            with zipfile.ZipFile(
                temp_zip,
                "w",
                # Model weights do not shrink, and packing gigabytes takes minutes.
                compression=zipfile.ZIP_STORED,
            ) as zf:
                arcname = source.name + (".gguf" if extensionless_gguf else "")
                zf.write(source, arcname=arcname)

            return self.add_archive(temp_zip, formats=RUNNABLE_FORMATS)
        finally:
            temp_zip.unlink(missing_ok=True)

    @staticmethod
    def _safe_member_path(root: Path, member_name: str) -> Path:
        normalized = member_name.replace("\\", "/")
        # Windows can report the same folder by its short 8.3 name (DARLLM~1).
        root = root.resolve()
        target = (root / normalized).resolve()

        if target != root and root not in target.parents:
            raise ValueError(
                f"Unsafe ZIP member path detected: {member_name}"
            )

        return target

    def install(
        self,
        package_id: str,
        *,
        validate_runtime: bool = True,
    ) -> dict[str, Any]:
        if package_id not in self.packages:
            raise KeyError(
                f"Unknown model package: {package_id}"
            )

        record = self.packages[package_id]
        if not record.get("archive") and record.get("runtime_validated"):
            return record  # Already installed, and its archive was no longer needed.
        archive = Path(str(record["archive"])).resolve()

        validation = self.validator.validate_archive(archive)

        record.setdefault("model_info", {})["validator"] = validation
        record["validated_static"] = True

        install_dir = self.packages_dir / package_id
        temp_dir = self.packages_dir / f".{package_id}.installing"

        if temp_dir.exists():
            self._safe_remove_tree(temp_dir, self.packages_dir)

        temp_dir.mkdir(parents=True, exist_ok=True)

        total_uncompressed = 0
        file_count = 0

        try:
            with zipfile.ZipFile(archive, "r") as zf:
                for member in zf.infolist():
                    target = self._safe_member_path(
                        temp_dir,
                        member.filename,
                    )

                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue

                    file_count += 1
                    total_uncompressed += member.file_size

                    if total_uncompressed > self.validator.MAX_UNCOMPRESSED_BYTES:
                        raise ValueError(
                            "ZIP expands beyond the safety limit."
                        )

                    target.parent.mkdir(parents=True, exist_ok=True)

                    with (
                        zf.open(member, "r") as src,
                        target.open("wb") as dst
                    ):
                        shutil.copyfileobj(
                            src,
                            dst,
                            length=1024 * 1024,
                        )

            if install_dir.exists():
                self._safe_remove_tree(install_dir, self.packages_dir)

            temp_dir.rename(install_dir)

        except Exception:
            logger.exception("Package %s could not be unpacked.", package_id)
            if temp_dir.exists():
                self._safe_remove_tree(temp_dir, self.packages_dir)
            raise

        record["installed"] = True
        record["install_dir"] = str(install_dir)
        record["installed_file_count"] = file_count
        record["installed_uncompressed_bytes"] = total_uncompressed
        record["installed_at"] = datetime.now(timezone.utc).isoformat()
        self._save_registry()

        if validate_runtime and self._runtime_validator:
            try:
                self._runtime_validator(package_id)
                record["runtime_validated"] = True
                record["runtime_validated_at"] = datetime.now(
                    timezone.utc
                ).isoformat()
                self._save_registry()
                self._drop_archive(record)
            except Exception:
                logger.exception("Package %s did not run, so it was taken out again.", package_id)
                if install_dir.exists():
                    self._safe_remove_tree(install_dir, self.packages_dir)

                record["installed"] = False
                record["install_dir"] = None
                record["runtime_validated"] = False
                self._save_registry()
                raise

        return record

    def _drop_archive(self, record: dict[str, Any]) -> None:
        """The installed copy is enough. A second one only takes gigabytes of disk."""
        archive = Path(str(record["archive"])).resolve()
        if self.packages_dir.resolve() not in archive.parents:
            return  # The user's own file.
        try:
            archive.unlink()
        except OSError:
            logger.warning("The archive %s could not be removed.", archive, exc_info=True)
            return
        record["archive"] = None
        self._save_registry()

    @staticmethod
    def _safe_remove_tree(target: Path, managed_root: Path) -> None:
        target = target.resolve()
        managed_root = managed_root.resolve()
        if target == managed_root or managed_root not in target.parents:
            raise ValueError(f"Refusing to delete path outside managed model package root: {target}")
        if target.exists():
            shutil.rmtree(target)

    def remove(
        self,
        package_id: str,
        *,
        remove_runtime: bool = True,
    ) -> None:
        record = self.packages.get(package_id)
        if not record:
            return

        if remove_runtime and self._runtime_remover:
            try:
                self._runtime_remover(package_id)
            except Exception as exc:
                logger.exception("Runtime cleanup failed for package %s", package_id, exc_info=exc)
                raise RuntimeError("Runtime cleanup failed; the package remains installed.") from exc

        install_dir_value = record.get("install_dir")
        archive_value = record.get("archive")

        if install_dir_value:
            install_dir = Path(str(install_dir_value)).resolve()
            if install_dir.exists():
                self._safe_remove_tree(install_dir, self.packages_dir)

        if archive_value:
            try:
                archive = Path(str(archive_value)).resolve()
                managed_root = self.packages_dir.resolve()
                if archive.exists() and managed_root in archive.parents:
                    archive.unlink()
            except Exception as exc:
                logger.exception("Archive cleanup failed for package %s", package_id, exc_info=exc)
                raise RuntimeError("Archive cleanup failed; the package record was preserved.") from exc

        self.packages.pop(package_id, None)
        self._save_registry()

    def get(self, package_id: str) -> dict[str, Any]:
        try:
            return self.packages[package_id]
        except KeyError as exc:
            raise KeyError(
                f"Unknown model package: {package_id}"
            ) from exc

    def all(self) -> list[dict[str, Any]]:
        return sorted(
            self.packages.values(),
            key=lambda item: str(
                item.get("name", "")
            ).lower(),
        )

    def model_info(self, package_id: str) -> ModelInfo:
        record = self.get(package_id)
        info = record.get("model_info", {})

        return ModelInfo(
            id=f"package:{package_id}",
            name=str(
                record.get("name", package_id)
            ),
            provider="package-local",
            kind="local-package",
            status=(
                "idle"
                if record.get("installed")
                else "uninstalled"
            ),
            capabilities=list(
                info.get(
                    "capabilities",
                    ["chat"],
                )
            ),
            metadata={
                "package_id": package_id,
                "archive": record.get("archive"),
                "package_kind": info.get("package_kind"),
                "formats": info.get("formats", []),
                "model_files": info.get("model_files", []),
                "config_files": info.get("config_files", []),
                "package_manager": True,
                "runtime_model": record.get("runtime_model"),
                "model_format": info.get("validator", {}).get("model_format"),
                "model_formats": info.get("formats", []),
                "model_sha256": (
                    info.get("validator", {}).get("gguf_sha256")
                    or info.get("validator", {}).get("model_sha256")
                ),
                "validated_static": record.get(
                    "validated_static",
                    False,
                ),
                "runtime_validated": record.get(
                    "runtime_validated",
                    False,
                ),
            },
            source="local-zip",
            location=(
                record.get("install_dir")
                or record.get("archive")
            ),
        )

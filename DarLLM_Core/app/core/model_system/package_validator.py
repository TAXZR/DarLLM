from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path
from typing import Any


class ModelPackageValidator:
    DANGEROUS_EXTENSIONS = {
        ".exe", ".dll", ".sys", ".drv", ".bat", ".cmd", ".com", ".scr",
        ".msi", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
        ".wsf", ".wsh",
    }

    MAX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024 * 1024
    MAX_FILES = 100_000

    def validate_archive(self, path: str | Path) -> dict[str, Any]:
        archive = Path(path).expanduser().resolve()

        if not archive.exists():
            raise FileNotFoundError(f"Package not found: {archive}")

        if not archive.is_file():
            raise ValueError(f"Not a file: {archive}")

        if archive.suffix.lower() != ".zip":
            raise ValueError(
                "DarLLM currently accepts ZIP model packages only."
            )

        with zipfile.ZipFile(archive, "r") as zf:
            infos = zf.infolist()

            if len(infos) > self.MAX_FILES:
                raise ValueError("The ZIP contains too many entries.")

            total_uncompressed = 0
            files: list[str] = []

            for info in infos:
                self._validate_member(info)

                if info.is_dir():
                    continue

                total_uncompressed += info.file_size
                files.append(info.filename)

            if total_uncompressed > self.MAX_UNCOMPRESSED_BYTES:
                raise ValueError(
                    "The package expands beyond the 20 GB safety limit."
                )

            # Reads every byte, so only after the names and sizes were accepted.
            broken = zf.testzip()
            if broken:
                raise ValueError(
                    f"The ZIP is corrupted or unreadable: {broken}"
                )

            model_files = []
            for item in files:
                suffix = Path(item).suffix.lower()
                if suffix in {".gguf", ".safetensors", ".onnx", ".bin", ".pt", ".pth"}:
                    model_files.append(item)
                    continue
                if not suffix:
                    info = zf.getinfo(item)
                    if info.file_size >= 4:
                        with zf.open(info, "r") as stream:
                            if stream.read(4) == b"GGUF":
                                model_files.append(item)

            if not model_files:
                raise ValueError(
                    "No supported model file was found. Supported formats: "
                    "GGUF, SafeTensors, ONNX, PyTorch/TorchScript."
                )

            formats = sorted({
                self._format_for_name(item)
                for item in model_files
            })
            if any(not Path(item).suffix for item in model_files):
                formats = sorted(set(formats) | {"gguf"})

            if "gguf" in formats:
                gguf_files = [
                    x for x in model_files
                    if x.lower().endswith(".gguf") or not Path(x).suffix
                ]
                if len(gguf_files) != 1:
                    raise ValueError("A package may contain exactly one GGUF model file.")

                model_file = gguf_files[0]
                info = zf.getinfo(model_file)

                if info.file_size < 1024 * 1024:
                    raise ValueError("The GGUF file is suspiciously small.")

                with zf.open(info, "r") as stream:
                    header = stream.read(24)
                    gguf = self._validate_gguf_header(header)

                return {
                    "valid": True,
                    "archive": str(archive),
                    "archive_size_bytes": archive.stat().st_size,
                    "member_count": len(files),
                    "total_uncompressed_bytes": total_uncompressed,
                    "model_format": "gguf",
                    "model_formats": formats,
                    "model_file": model_file,
                    "model_size_bytes": info.file_size,
                    "gguf_sha256": self._hash_member(zf, info),
                    "gguf": gguf,
                }

            primary = self._select_primary_model(model_files)
            info = zf.getinfo(primary)

            if info.file_size < 1024:
                raise ValueError("The model file is suspiciously small.")

            model_format = self._format_for_name(primary)

            if model_format == "safetensors":
                with zf.open(info, "r") as stream:
                    header = stream.read(8)
                if len(header) != 8:
                    raise ValueError("The SafeTensors header is incomplete.")
                header_size = int.from_bytes(header, "little")
                if header_size <= 0 or header_size > info.file_size - 8:
                    raise ValueError("Invalid SafeTensors header size.")

            return {
                "valid": True,
                "archive": str(archive),
                "archive_size_bytes": archive.stat().st_size,
                "member_count": len(files),
                "total_uncompressed_bytes": total_uncompressed,
                "model_format": model_format,
                "model_formats": formats,
                "model_file": primary,
                "model_size_bytes": info.file_size,
                "model_sha256": self._hash_member(zf, info),
            }

    def _validate_member(self, info: zipfile.ZipInfo) -> None:
        name = info.filename.replace("\\", "/")
        if name.startswith(("/", "\\")):
            raise ValueError(
                f"Unsafe absolute ZIP path: {info.filename}"
            )

        if len(name) >= 2 and name[1] == ":":
            raise ValueError(
                f"Unsafe drive-qualified ZIP path: {info.filename}"
            )

        if ".." in Path(name).parts:
            raise ValueError(
                f"Unsafe parent traversal path: {info.filename}"
            )

        mode = (info.external_attr >> 16) & 0xFFFF

        if (mode & 0o170000) == 0o120000:
            raise ValueError(
                "Symbolic links are not allowed in model packages: "
                f"{info.filename}"
            )

        if Path(name).suffix.lower() in self.DANGEROUS_EXTENSIONS:
            raise ValueError(
                "Executable/script files are not allowed in model packages: "
                f"{info.filename}"
            )

        if info.flag_bits & 0x1:
            raise ValueError(
                f"Encrypted ZIP entries are not supported: {info.filename}"
            )


    @staticmethod
    def _format_for_name(name: str) -> str:
        suffix = Path(name).suffix.lower()
        return {
            ".gguf": "gguf",
            ".safetensors": "safetensors",
            ".onnx": "onnx",
            ".bin": "pytorch/bin",
            ".pt": "pytorch/torchscript",
            ".pth": "pytorch/torchscript",
        }.get(suffix, "unknown")

    @staticmethod
    def _select_primary_model(files: list[str]) -> str:
        priority = {
            "safetensors": 0,
            "onnx": 1,
            "pytorch/torchscript": 2,
            "pytorch/bin": 3,
        }
        return sorted(
            files,
            key=lambda item: (
                priority.get(ModelPackageValidator._format_for_name(item), 99),
                item.lower(),
            ),
        )[0]

    @staticmethod
    def _hash_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
        hasher = hashlib.sha256()
        with zf.open(info, "r") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()
    @staticmethod
    def _validate_gguf_header(header: bytes) -> dict[str, Any]:
        if len(header) < 24:
            raise ValueError("The GGUF header is incomplete.")

        if header[:4] != b"GGUF":
            raise ValueError("The model file is not a valid GGUF file.")

        version = struct.unpack_from("<I", header, 4)[0]
        tensor_count = struct.unpack_from("<Q", header, 8)[0]
        metadata_count = struct.unpack_from("<Q", header, 16)[0]

        if version not in {1, 2, 3}:
            raise ValueError(
                f"Unsupported GGUF version: {version}"
            )

        if tensor_count == 0:
            raise ValueError("The GGUF contains no tensors.")

        return {
            "magic": "GGUF",
            "version": version,
            "tensor_count": tensor_count,
            "metadata_kv_count": metadata_count,
        }

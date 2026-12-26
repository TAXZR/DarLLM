from __future__ import annotations

import platform
import shutil

import psutil


def run(context: dict, arguments: dict) -> dict:
    disk = shutil.disk_usage(
        context["base_dir"]
    )

    return {
        "os": platform.system(),
        "os_version": platform.version(),
        "machine": platform.machine(),
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "ram_percent": psutil.virtual_memory().percent,
        "disk_free_gb": round(
            disk.free / (1024 ** 3),
            1,
        ),
    }

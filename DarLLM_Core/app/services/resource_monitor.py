from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import shutil
import json
import os
import sys
import time
from functools import lru_cache
import subprocess
from pathlib import Path
from typing import Any

import psutil


@lru_cache(maxsize=1)
def _windows_gpu(interval: int):
    """Sample the busiest physical engine only when attribution is unambiguous."""
    shell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = r"""
    $cards = @(Get-CimInstance Win32_VideoController -OperationTimeoutSec 1 -ErrorAction Stop)
    $amd = @($cards | Where-Object { $_.PNPDeviceID -match 'VEN_1002' })
    if (!$amd.Count) { exit 0 }
    $value = $null
    if ($cards.Count -eq 1) {
      $rows = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -OperationTimeoutSec 1 -ErrorAction SilentlyContinue)
      $engines = @{}
      $adapters = @{}
      foreach ($row in $rows) {
        if ($row.Name -match '(luid_[0-9a-fx]+_[0-9a-fx]+_phys_\d+)_(eng_\d+)_') {
          if ($null -eq $row.UtilizationPercentage) { continue }
          $adapters[$matches[1]] = 1
          $engines[$matches[2]] += [double]$row.UtilizationPercentage
        }
      }
      if ($adapters.Count -eq 1) { $value = ($engines.Values | Measure-Object -Maximum).Maximum }
    }
    @{name=$amd[0].Name; percent=$value} | ConvertTo-Json -Compress
    """
    try:
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", query],
                                capture_output=True, text=True, timeout=2,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0 and result.stdout.strip():
            info = json.loads(result.stdout)
            name = info.get("name")
            percent = info.get("percent")
            return (name if isinstance(name, str) and name else None,
                    percent if type(percent) in (float, int) and 0 <= percent <= 100 else None)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        pass
    return None, None


class ResourceMonitor:
    """Cross-platform host resource telemetry with Windows fallbacks."""

    GPU_SECONDS = 5.0  # Each sample starts a program, so it is reused for a while.

    def __init__(self) -> None:
        self._gpu: dict[str, Any] = {}
        self._gpu_until = 0.0
        self._cpu_percent()  # The first reading is always 0. The next one counts from here.

    @staticmethod
    def _cpu_percent() -> float | None:
        try:
            return float(psutil.cpu_percent(interval=0.0))
        except Exception:
            logger.exception("The processor load could not be read.")
            return None

    @staticmethod
    def _gpu_metrics() -> dict[str, Any]:
        """Read NVIDIA GPU telemetry when nvidia-smi is available."""
        command = [
            "nvidia-smi",
            "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits",
        ]
        try:
            nvidia = shutil.which("nvidia-smi")
            if not nvidia:
                return ResourceMonitor._fallback_gpu()
            completed = subprocess.run(
                [nvidia, *command[1:]],
                capture_output=True,
                text=True,
                timeout=2,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if completed.returncode != 0:
                return ResourceMonitor._fallback_gpu()

            row = next(
                (line.strip() for line in completed.stdout.splitlines() if line.strip()),
                "",
            )
            parts = [item.strip() for item in row.split(",")]
            if len(parts) < 5:
                return {
                    "gpu_name": None,
                    "gpu_percent": None,
                    "gpu_memory_used_gb": None,
                    "gpu_memory_total_gb": None,
                    "gpu_temperature_c": None,
                }

            def number(value: str) -> float | None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return None

            memory_used_mb = number(parts[2])
            memory_total_mb = number(parts[3])
            return {
                "gpu_name": parts[0],
                "gpu_percent": number(parts[1]),
                "gpu_memory_used_gb": round(memory_used_mb / 1024, 2)
                if memory_used_mb is not None
                else None,
                "gpu_memory_total_gb": round(memory_total_mb / 1024, 2)
                if memory_total_mb is not None
                else None,
                "gpu_temperature_c": number(parts[4]),
            }
        except Exception:
            logger.exception("nvidia-smi could not be read.")
            return ResourceMonitor._fallback_gpu()

    @staticmethod
    def _fallback_gpu():
        name, percent = _windows_gpu(int(time.monotonic() // 10)) if sys.platform == "win32" else (None, None)
        return {"gpu_name": name, "gpu_percent": percent, "gpu_memory_used_gb": None,
                "gpu_memory_total_gb": None, "gpu_temperature_c": None}

    def _recent_gpu_metrics(self) -> dict[str, Any]:
        if time.monotonic() >= self._gpu_until:
            self._gpu = self._gpu_metrics()
            self._gpu_until = time.monotonic() + self.GPU_SECONDS
        return self._gpu

    def snapshot(self) -> dict[str, float | int | str | None]:
        result: dict[str, float | int | str | None] = {
            "cpu_percent": self._cpu_percent(),
            "ram_percent": None,
            "ram_used_gb": None,
            "ram_total_gb": None,
            "disk_free_gb": round(
                shutil.disk_usage(str(Path.home())).free / (1024 ** 3),
                1,
            ),
            **self._recent_gpu_metrics(),
        }
        try:
            memory = psutil.virtual_memory()
            result.update(
                ram_percent=float(memory.percent),
                ram_used_gb=round(memory.used / (1024 ** 3), 1),
                ram_total_gb=round(memory.total / (1024 ** 3), 1),
            )
        except Exception:
            logger.exception("The memory could not be read.")
        return result

from __future__ import annotations

import atexit
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil


_ACTIVE_CONTAINERS: set[str] = set()
_ACTIVE_CONTAINERS_LOCK = threading.Lock()
_AUDIT_LOCK = threading.Lock()
_STALE_CLEANUP_DONE = False
_STALE_CLEANUP_SCHEDULED = False
_STALE_CLEANUP_LOCK = threading.Lock()


def _pid_is_running(pid: int) -> bool:
    try:
        return psutil.pid_exists(pid)
    except (PermissionError, psutil.AccessDenied):
        return True


def _cleanup_stale_containers() -> None:
    """Remove named sandbox containers whose owning Core process has exited."""
    global _STALE_CLEANUP_DONE
    with _STALE_CLEANUP_LOCK:
        if _STALE_CLEANUP_DONE or shutil.which("docker") is None:
            return
        try:
            result = subprocess.run(
                [
                    "docker", "ps", "-a", "--filter", "name=^/darllm-sandbox-",
                    "--format", "{{.Names}}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                check=False,
            )
            if result.returncode != 0:
                return
            for name in result.stdout.splitlines():
                parts = name.strip().split("-", 3)
                if len(parts) != 4 or parts[:2] != ["darllm", "sandbox"]:
                    continue
                try:
                    owner_pid = int(parts[2])
                except ValueError:
                    continue
                if owner_pid == os.getpid() or _pid_is_running(owner_pid):
                    continue
                removed = subprocess.run(
                    ["docker", "rm", "-f", name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
                if removed.returncode != 0:
                    return
            _STALE_CLEANUP_DONE = True
        except (OSError, subprocess.SubprocessError):
            return


def _schedule_stale_cleanup() -> None:
    global _STALE_CLEANUP_SCHEDULED
    with _STALE_CLEANUP_LOCK:
        if _STALE_CLEANUP_DONE or _STALE_CLEANUP_SCHEDULED:
            return
        _STALE_CLEANUP_SCHEDULED = True
    threading.Thread(
        target=_cleanup_stale_containers,
        name="darllm-sandbox-cleanup",
        daemon=True,
    ).start()


def _cleanup_active_containers() -> None:
    """Remove containers owned by this process during orderly interpreter exit."""
    with _ACTIVE_CONTAINERS_LOCK:
        containers = sorted(_ACTIVE_CONTAINERS)
    if not containers or shutil.which("docker") is None:
        return
    try:
        result = subprocess.run(
            ["docker", "rm", "-f", *containers],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        if result.returncode == 0:
            with _ACTIVE_CONTAINERS_LOCK:
                _ACTIVE_CONTAINERS.difference_update(containers)
    except (OSError, subprocess.SubprocessError):
        pass


atexit.register(_cleanup_active_containers)


class SandboxUnavailableError(RuntimeError):
    """Raised when the OS-level sandbox backend is not available."""


class SandboxExecutionError(RuntimeError):
    """Raised when isolated execution fails."""


@dataclass(frozen=True, slots=True)
class SandboxPolicy:
    timeout_seconds: float = 20.0
    max_output_bytes: int = 50_000
    # Network access is never permitted for the untrusted-skill sandbox.
    # A future network-capable execution path must use a separate trust boundary.
    allow_network: bool = False
    memory_limit: str = "512m"
    cpu_limit: str = "1.0"


class SandboxRunner:
    """Docker-backed execution boundary for untrusted skills.

    No Python-level sandbox is treated as a security boundary. Sensitive skills
    are rejected unless Docker is available, and every container is ephemeral,
    non-root, networkless and read-only. The only mount from the host is one
    read-only file with the request.
    """

    def __init__(self, *, audit_path: Path | None = None) -> None:
        self.audit_path = audit_path
        _schedule_stale_cleanup()

    def available(self) -> bool:
        if shutil.which("docker") is None:
            return False
        try:
            probe = subprocess.run(
                ["docker", "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            if probe.returncode != 0:
                return False
            _cleanup_stale_containers()
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _drain_pipe(stream, output: bytearray, state: dict, lock, limit_reached) -> None:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                return
            with lock:
                remaining = max(0, state["limit"] - state["total"])
                output.extend(chunk[:remaining])
                state["total"] += len(chunk)
                if len(chunk) > remaining:
                    limit_reached.set()

    @staticmethod
    def _validate_policy(policy: SandboxPolicy) -> None:
        if not isinstance(policy, SandboxPolicy):
            raise SandboxExecutionError("A valid sandbox policy is required.")
        timeout = policy.timeout_seconds
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
            or timeout > 300
            or not math.isfinite(timeout)
        ):
            raise SandboxExecutionError("Sandbox timeout must be between 0 and 300 seconds.")
        if (
            isinstance(policy.max_output_bytes, bool)
            or not isinstance(policy.max_output_bytes, int)
            or not 0 < policy.max_output_bytes <= 2_000_000
        ):
            raise SandboxExecutionError("Sandbox output limit must be between 1 and 2000000 bytes.")
        if policy.allow_network is not False:
            raise SandboxExecutionError("The skill sandbox never has network access.")
        if not isinstance(policy.memory_limit, str):
            raise SandboxExecutionError("Sandbox memory limit is invalid.")
        memory_text = policy.memory_limit.strip()
        if not memory_text or len(memory_text) > 16:
            raise SandboxExecutionError("Sandbox memory limit is invalid.")
        memory = re.fullmatch(r"([1-9][0-9]*)([bkmg]?)", memory_text, re.IGNORECASE)
        if memory is None:
            raise SandboxExecutionError("Sandbox memory limit is invalid.")
        memory_units = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3}
        memory_bytes = int(memory.group(1)) * memory_units[memory.group(2).lower()]
        if memory_bytes > 4 * 1024**3:
            raise SandboxExecutionError("Sandbox memory limit cannot exceed 4 GiB.")
        if not isinstance(policy.cpu_limit, str):
            raise SandboxExecutionError("Sandbox CPU limit is invalid.")
        cpu_text = policy.cpu_limit.strip()
        if (
            not cpu_text
            or len(cpu_text) > 16
            or not re.fullmatch(r"(?:[0-9]+(?:[.][0-9]{1,3})?|[.][0-9]{1,3})", cpu_text)
        ):
            raise SandboxExecutionError("Sandbox CPU limit is invalid.")
        cpu_limit = float(cpu_text)
        if not math.isfinite(cpu_limit) or not 0 < cpu_limit <= 4:
            raise SandboxExecutionError("Sandbox CPU limit must be greater than 0 and at most 4 CPUs.")

    def execute_module(
        self,
        module: str,
        function: str,
        context: dict[str, Any],
        arguments: dict[str, Any],
        policy: SandboxPolicy,
        *,
        user_source: str | None = None,
    ) -> Any:
        self._validate_policy(policy)
        module_parts = module.split(".") if isinstance(module, str) and len(module) <= 256 else []
        if (
            len(module_parts) < 3
            or module_parts[:2] != ["app", "skills"]
            or any(not part.isidentifier() for part in module_parts)
        ):
            self._audit("failed", str(module)[:256], str(function)[:128], policy, "module outside skill namespace")
            raise SandboxExecutionError("module outside skill namespace")
        if not isinstance(function, str) or len(function) > 128 or not function.isidentifier():
            self._audit("failed", module, str(function)[:128], policy, "invalid skill function")
            raise SandboxExecutionError("invalid skill function")
        if user_source is not None:
            if (len(module_parts) != 4 or module_parts[:3] != ["app", "skills", "user"]
                    or not isinstance(user_source, str) or not user_source.strip()
                    or len(user_source.encode("utf-8")) > 128 * 1024):
                raise SandboxExecutionError("Invalid isolated user skill artifact")
        if not isinstance(context, dict) or not isinstance(arguments, dict):
            raise SandboxExecutionError("Sandbox context and arguments must be JSON objects.")
        try:
            payload = json.dumps(
                {
                    "module": module,
                    "function": function,
                    "context": context,
                    "arguments": arguments,
                    "user_source": user_source,
                },
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError, RecursionError) as exc:
            self._audit("failed", module, function, policy, "input_invalid")
            raise SandboxExecutionError("Sandbox input must contain valid JSON values.") from exc
        if len(payload.encode("utf-8")) > 2_000_000:
            self._audit("failed", module, function, policy, "input_limit")
            raise SandboxExecutionError("Sandbox input exceeded the configured limit.")
        if not self.available():
            self._audit("blocked", module, function, policy, "sandbox_unavailable")
            raise SandboxUnavailableError(
                "Sensitive skill execution requires Docker OS-level isolation."
            )
        image = "darllm-sandbox:local"
        started = time.monotonic()
        try:
            subprocess.run(
                ["docker", "image", "inspect", image],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._audit("blocked", module, function, policy, "sandbox_image_missing")
            raise SandboxUnavailableError(
                "The DarLLM sandbox image is not built."
            ) from exc

        with tempfile.TemporaryDirectory(prefix="darllm-sbx-") as tmp:
            request_host = Path(tmp) / "request.json"
            request_host.write_text(payload, encoding="utf-8")
            if os.name == "posix":
                # The parent remains private; the bind-mounted file must be readable by UID 10001.
                request_host.chmod(0o444)
            command = [
                "docker", "run", "--rm", "--network", "none",
                "--read-only", "--user", "10001:10001", "--pull", "never", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges:true",
                "--pids-limit", "64", "--memory", policy.memory_limit,
                "--cpus", policy.cpu_limit,
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
                "--mount", f"type=bind,src={request_host},dst=/sandbox/request.json,readonly",
                image,
                "/sandbox/request.json",
            ]
            container_name = f"darllm-sandbox-{os.getpid()}-{uuid.uuid4().hex[:16]}"
            command[2:2] = ["--name", container_name]
            with _ACTIVE_CONTAINERS_LOCK:
                _ACTIVE_CONTAINERS.add(container_name)
            process = None
            readers = []
            stdout_buffer = bytearray()
            stderr_buffer = bytearray()
            output_state = {"limit": policy.max_output_bytes, "total": 0}
            output_lock = threading.Lock()
            output_limit_reached = threading.Event()
            timed_out = False
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=False,
                )
                readers = [
                    threading.Thread(
                        target=self._drain_pipe,
                        args=(process.stdout, stdout_buffer, output_state, output_lock, output_limit_reached),
                        daemon=True,
                    ),
                    threading.Thread(
                        target=self._drain_pipe,
                        args=(process.stderr, stderr_buffer, output_state, output_lock, output_limit_reached),
                        daemon=True,
                    ),
                ]
                for reader in readers:
                    reader.start()

                deadline = time.monotonic() + policy.timeout_seconds
                while process.poll() is None:
                    if output_limit_reached.is_set():
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        break
                    try:
                        process.wait(timeout=min(remaining, 0.05))
                    except subprocess.TimeoutExpired:
                        continue

                if process.poll() is None:
                    process.kill()
                process.wait()
                for reader in readers:
                    reader.join(timeout=2)
                if any(reader.is_alive() for reader in readers):
                    raise SandboxExecutionError("Sandbox output streams did not close.")

                if timed_out:
                    self._audit("failed", module, function, policy, "timeout")
                    raise SandboxExecutionError("Sandbox execution timed out.")
                if output_limit_reached.is_set():
                    self._audit("failed", module, function, policy, "output_limit")
                    raise SandboxExecutionError("Sandbox output exceeded the configured limit.")

                completed = subprocess.CompletedProcess(
                    command,
                    process.returncode,
                    stdout_buffer.decode("utf-8", errors="replace"),
                    stderr_buffer.decode("utf-8", errors="replace"),
                )
            except SandboxExecutionError:
                raise
            except (OSError, subprocess.SubprocessError) as exc:
                self._audit("failed", module, function, policy, "subprocess_error")
                raise SandboxExecutionError("Sandbox process failed to start or communicate.") from exc
            finally:
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                        process.wait(timeout=2)
                    except (OSError, subprocess.SubprocessError):
                        # Preserve container cleanup even if the Docker CLI exits during termination.
                        pass
                if process is not None:
                    for stream in (process.stdout, process.stderr):
                        if stream is not None:
                            stream.close()
                for reader in readers:
                    reader.join(timeout=1)
                try:
                    cleanup = subprocess.run(
                        ["docker", "rm", "-f", container_name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                    )
                    if cleanup.returncode == 0:
                        with _ACTIVE_CONTAINERS_LOCK:
                            _ACTIVE_CONTAINERS.discard(container_name)
                    else:
                        self._audit("failed", module, function, policy, "container_cleanup_failed")
                except (OSError, subprocess.SubprocessError):
                    self._audit("failed", module, function, policy, "container_cleanup_failed")

        elapsed = time.monotonic() - started
        output = completed.stdout.encode("utf-8", errors="replace")
        if len(output) > policy.max_output_bytes:
            self._audit("failed", module, function, policy, "output_limit")
            raise SandboxExecutionError("Sandbox output exceeded the configured limit.")
        if completed.returncode != 0:
            detail = completed.stderr.strip()[:500] or "container_failed"
            self._audit(
                "failed",
                module,
                function,
                policy,
                f"container_exit_code={completed.returncode}",
            )
            raise SandboxExecutionError(detail)
        try:
            result = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            self._audit("failed", module, function, policy, "invalid_json")
            raise SandboxExecutionError("Sandbox returned invalid output.") from exc
        self._audit("succeeded", module, function, policy, f"elapsed={elapsed:.3f}s")
        return result

    def _audit(
        self,
        status: str,
        module: str,
        function: str,
        policy: SandboxPolicy,
        detail: str,
    ) -> None:
        if self.audit_path is None:
            return
        event = {
            "timestamp": time.time(),
            "status": status,
            "module": module,
            "function": function,
            "network": policy.allow_network,
            "timeout_seconds": policy.timeout_seconds,
            "max_output_bytes": policy.max_output_bytes,
            "memory_limit": policy.memory_limit,
            "cpu_limit": policy.cpu_limit,
            "detail": detail[:500],
        }
        with _AUDIT_LOCK:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")


__all__ = ["SandboxExecutionError", "SandboxPolicy", "SandboxRunner", "SandboxUnavailableError"]

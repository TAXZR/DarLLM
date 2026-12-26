from pathlib import Path
import inspect
import io
import subprocess

import pytest

from app.core import sandbox
from app.core.sandbox import SandboxExecutionError, SandboxPolicy, SandboxRunner, SandboxUnavailableError
from app.skills.registry import SkillError, SkillRegistry


def test_sandbox_rejects_module_outside_skill_namespace(tmp_path):
    audit = tmp_path / "audit.jsonl"
    runner = SandboxRunner(audit_path=audit)
    with pytest.raises(SandboxExecutionError, match="module outside skill namespace"):
        runner.execute_module(
            "os", "system", {}, {}, SandboxPolicy(timeout_seconds=10)
        )
    text = audit.read_text(encoding="utf-8")
    assert "module outside skill namespace" in text


def test_sandbox_executes_with_docker(tmp_path):
    runner = SandboxRunner(audit_path=tmp_path / "audit.jsonl")
    if not runner.available():
        pytest.skip("Docker daemon is unavailable")
    result = runner.execute_module(
        "app.skills.builtin.calculator",
        "run",
        {},
        {"expression": "2+3"},
        SandboxPolicy(timeout_seconds=10),
    )
    assert result == "5"
    assert runner.execute_module(
        "app.skills.user.fixture", "run", {}, {"value": 17}, SandboxPolicy(timeout_seconds=10),
        user_source="def run(context, arguments): return arguments['value']",
    ) == 17


def test_registry_does_not_execute_untrusted_skill_without_isolation(tmp_path, monkeypatch):
    manifest_dir = tmp_path / "data" / "skills"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "external.json").write_text(
        '{"id":"external","name":"External","description":"external",'
        '"category":"Test","module":"missing.module","function":"run",'
        '"permission":"safe"}',
        encoding="utf-8",
    )
    registry = SkillRegistry(Path.cwd(), data_dir=tmp_path)
    assert registry.get("external").permission == "confirm"
    with pytest.raises(Exception):
        registry.execute("external", confirmed=True)
    assert registry.loaded_skill_ids() == []

    def unavailable(*args, **kwargs):
        raise SandboxUnavailableError("synthetic unavailable runtime")

    monkeypatch.setattr(registry._sandbox, "execute_module", unavailable)
    with pytest.raises(SkillError, match="synthetic unavailable runtime"):
        registry.execute("external", confirmed=True)
    assert registry.loaded_skill_ids() == []


def test_sandbox_policy_has_no_network_by_default():
    policy = SandboxPolicy()
    assert policy.allow_network is False


def test_sandbox_execution_drains_pipes_with_bounded_output():
    source = inspect.getsource(SandboxRunner.execute_module)
    assert "subprocess.Popen(" in source
    assert "stdout=subprocess.PIPE" in source
    assert "stderr=subprocess.PIPE" in source
    assert "policy.max_output_bytes" in source
    assert '"--rm"' in source
    assert "darllm-sandbox-" in source
    assert '"docker", "rm", "-f", container_name' in source


def test_sandbox_timeout_kills_child_and_removes_container(tmp_path, monkeypatch):
    class FakeProcess:
        def __init__(self):
            self.returncode = None
            self.killed = False
            self.stdout = io.BytesIO()
            self.stderr = io.BytesIO()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("docker", timeout)
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

    process = FakeProcess()
    cleanup_calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)

    def fake_run(command, **kwargs):
        cleanup_calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(SandboxRunner, "available", lambda self: True)
    monkeypatch.setattr(subprocess, "run", fake_run)
    runner = SandboxRunner(audit_path=tmp_path / "audit.jsonl")
    with pytest.raises(SandboxExecutionError, match="timed out"):
        runner.execute_module("app.skills.builtin.file_info", "run", {}, {}, SandboxPolicy(timeout_seconds=0.01))
    assert process.killed is True
    assert any(command[:3] == ["docker", "rm", "-f"] for command in cleanup_calls)


def test_sandbox_output_limit_terminates_child(tmp_path, monkeypatch):
    class FakeProcess:
        def __init__(self):
            self.returncode = None
            self.killed = False
            self.stdout = io.BytesIO(b"x" * 4096)
            self.stderr = io.BytesIO()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("docker", timeout)
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

    process = FakeProcess()
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(SandboxRunner, "available", lambda self: True)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0),
    )
    runner = SandboxRunner(audit_path=tmp_path / "audit.jsonl")
    with pytest.raises(SandboxExecutionError, match="output exceeded"):
        runner.execute_module(
            "app.skills.builtin.file_info",
            "run",
            {},
            {},
            SandboxPolicy(timeout_seconds=1, max_output_bytes=64),
        )
    assert process.killed is True


def test_startup_cleanup_removes_stale_but_preserves_live_owner(monkeypatch):
    stale = "darllm-sandbox-111111-stale"
    active = "darllm-sandbox-222222-active"
    commands = []
    monkeypatch.setattr(sandbox, "_STALE_CLEANUP_DONE", False)
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(sandbox, "_pid_is_running", lambda pid: pid == 222222)

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[1:3] == ["ps", "-a"]:
            return subprocess.CompletedProcess(command, 0, f"{stale}\n{active}\n")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    sandbox._cleanup_stale_containers()

    assert commands[0][1:3] == ["ps", "-a"]
    assert commands[1] == ["docker", "rm", "-f", stale]
    assert len(commands) == 2


def test_sandbox_exit_cleanup_removes_only_registered_containers(monkeypatch):
    container = "darllm-sandbox-test123"
    commands = []
    sandbox._ACTIVE_CONTAINERS.add(container)
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: commands.append(command) or subprocess.CompletedProcess(command, 0),
    )
    try:
        sandbox._cleanup_active_containers()
        assert commands == [["docker", "rm", "-f", container]]
    finally:
        sandbox._ACTIVE_CONTAINERS.discard(container)


@pytest.mark.parametrize(
    "policy",
    [
        SandboxPolicy(timeout_seconds=float("nan")),
        SandboxPolicy(timeout_seconds=301),
        SandboxPolicy(max_output_bytes=True),
        SandboxPolicy(max_output_bytes=2_000_001),
        SandboxPolicy(allow_network="false"),
        SandboxPolicy(allow_network=True),
        SandboxPolicy(memory_limit="5g"),
        SandboxPolicy(cpu_limit="5.0"),
    ],
)
def test_sandbox_rejects_unsafe_policy_before_starting_docker(policy, monkeypatch):
    monkeypatch.setattr(
        SandboxRunner,
        "available",
        lambda self: pytest.fail("invalid sandbox policy reached Docker"),
    )
    runner = SandboxRunner()
    with pytest.raises(SandboxExecutionError):
        runner.execute_module(
            "app.skills.builtin.calculator",
            "run",
            {},
            {},
            policy,
        )


def test_sandbox_audit_writes_concurrent_events_as_valid_jsonl(tmp_path):
    import json
    import threading

    audit = tmp_path / "audit.jsonl"
    runner = SandboxRunner(audit_path=audit)
    policy = SandboxPolicy()
    workers = [
        threading.Thread(
            target=runner._audit,
            args=("succeeded", "app.skills.builtin.calculator", "run", policy, str(index)),
        )
        for index in range(20)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=2)

    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert len(events) == 20
    assert {event["detail"] for event in events} == {str(index) for index in range(20)}



def test_sandbox_cli_termination_race_still_removes_container(tmp_path, monkeypatch):
    class FakeProcess:
        returncode = None
        stdout = io.BytesIO()
        stderr = io.BytesIO()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            raise OSError("process exited during wait")

        def kill(self):
            raise ProcessLookupError("process already exited")

    cleanup_calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    monkeypatch.setattr(SandboxRunner, "available", lambda self: True)

    def fake_run(command, **kwargs):
        cleanup_calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    runner = SandboxRunner(audit_path=tmp_path / "audit.jsonl")
    with pytest.raises(SandboxExecutionError, match="process failed"):
        runner.execute_module(
            "app.skills.builtin.file_info", "run", {}, {}, SandboxPolicy(timeout_seconds=1)
        )
    assert any(command[:3] == ["docker", "rm", "-f"] for command in cleanup_calls)

import threading
import time
import pytest
from app.core.agent_executor import AgentExecutor
from app.core.agent_service import AgentService
from app.core.agent_plan import AgentPlan, PlanStep, StepStatus
from app.core.agent_bridge import BrainAgentBoundary
from app.core.brain import MainAI
from app.core.models import AIRequest, ExecutionResult

def plan():
    return AgentPlan("synthetic", [PlanStep("one", "tool"), PlanStep("two", "after")])

def test_deadline_drains_single_handler_no_retry_or_later_step():
    release = threading.Event()
    entered = threading.Event()
    calls = []
    def handler(target):
        calls.append("start")
        entered.set()
        assert release.wait(3)
        calls.append("effect")
    p = plan()
    executor = AgentExecutor({"tool":handler,"after":lambda _:calls.append("after")},max_attempts=3,max_step_seconds=.1)
    worker = threading.Thread(target=lambda:executor.execute(p))
    worker.start()
    try:
        assert entered.wait(1)
        time.sleep(.25)
        assert worker.is_alive(), "must not report completion while handler still executes"
        assert calls == ["start"], "deadline must not launch overlapping retries"
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert calls == ["start","effect"]
    assert p.steps[0].attempts == 1
    assert p.steps[0].metadata["deadline_exceeded"] is True
    assert p.steps[0].metadata["handler_stopped"] is True
    assert p.steps[0].retryable is False
    assert p.steps[1].status == StepStatus.BLOCKED

def test_completed_handler_timeouterror_is_not_mistaken_for_wait_deadline():
    calls=[]
    def handler(target):
        calls.append(1)
        if len(calls)==1: raise TimeoutError("handler has already returned")
        return "ok"
    p=AgentPlan("completed",[PlanStep("one","tool")])
    AgentExecutor({"tool":handler},max_attempts=2).execute(p)
    assert p.steps[0].status==StepStatus.SUCCEEDED
    assert p.steps[0].attempts==2

def test_service_rejects_overlap_and_shutdown_waits_for_handler():
    entered=threading.Event(); release=threading.Event(); closed=threading.Event()
    service=AgentService(max_step_seconds=.1)
    def handler(target):
        entered.set()
        assert release.wait(3)
    worker=threading.Thread(target=lambda:service.execute(AgentPlan("first",[PlanStep("one","tool")]),{"tool":handler}))
    worker.start()
    shutdown=None
    try:
        assert entered.wait(1)
        with pytest.raises(RuntimeError,match="already executing"):
            service.execute(AgentPlan("second",[PlanStep("two","tool")]),{"tool":lambda _:None})
        shutdown=threading.Thread(target=lambda:(service.shutdown(),closed.set()))
        shutdown.start()
        time.sleep(.2)
        assert not closed.is_set()
    finally:
        release.set()
        worker.join(3)
        if shutdown: shutdown.join(3)
    assert not worker.is_alive()
    assert closed.is_set()
    with pytest.raises(RuntimeError,match="shut down"):
        service.execute(AgentPlan("third",[PlanStep("three","tool")]),{"tool":lambda _:None})

def test_handler_exception_always_joins_executor_worker():
    threads=[]
    def fail(target):
        threads.append(threading.current_thread())
        raise ValueError("permanent")
    AgentExecutor({"tool":fail}).execute(AgentPlan("failure",[PlanStep("one","tool")]))
    assert threads and not threads[0].is_alive()

def test_deadline_failure_cannot_authorize_automatic_replan():
    brain=object.__new__(MainAI)
    brain._run_agent_plan=lambda *args:ExecutionResult(status="error",text="deadline",metadata={"no_automatic_replay":True})
    state={"runs":0,"replans":0,"replan_available":False}
    brain._execute_with_agent_replan(AIRequest("test"),{"kind":"agent"},state)
    assert state["replan_available"] is False

def test_summary_preserves_no_replay_signal():
    p=AgentPlan("timeout",[PlanStep("one","tool",status=StepStatus.FAILED,metadata={"deadline_exceeded":True,"handler_stopped":True})])
    result=BrainAgentBoundary(AgentService(),{}).summarize(p)
    assert result.metadata["no_automatic_replay"] is True

@pytest.mark.parametrize("late_error", [False, True])
def test_completion_after_wait_deadline_still_blocks_plan(monkeypatch, late_error):
    import app.core.agent_executor as module
    calls = []
    class LateFuture:
        def result(self, timeout=None):
            if timeout is not None:
                raise TimeoutError("wait deadline elapsed")
            if late_error:
                raise RuntimeError("late handler failure")
            return "late success"
        def done(self):
            return True
        def cancel(self):
            return False
    class Pool:
        def __init__(self, **kwargs): pass
        def submit(self, *args, **kwargs):
            calls.append("submit")
            return LateFuture()
        def shutdown(self, **kwargs): pass
    monkeypatch.setattr(module, "ThreadPoolExecutor", Pool)
    p = plan()
    AgentExecutor({"tool": lambda _: None, "after": lambda _: None}).execute(p)
    assert calls == ["submit"]
    assert p.steps[0].metadata.get("deadline_exceeded") is True
    assert p.steps[1].status == StepStatus.BLOCKED

def test_checkpoint_failure_after_deadline_cannot_enable_replan():
    from app.core.agent_mode import BrainAgentMode
    service = AgentService(max_step_seconds=.1)
    service.checkpoints = object()
    def save(p):
        if any(s.metadata.get("deadline_exceeded") for s in p.steps):
            raise OSError("synthetic checkpoint failure")
    service.save_checkpoint = save
    boundary = BrainAgentBoundary(service, {"tool": lambda _: time.sleep(.2)})
    brain = object.__new__(MainAI)
    brain.agent_mode = BrainAgentMode(boundary)
    state = {"runs": 0, "replans": 0, "replan_available": False}
    result = brain._execute_with_agent_replan(
        AIRequest("synthetic"),
        {"kind": "agent", "plan": {"steps": [{"id": "one", "action": "tool", "target": "synthetic"}]}},
        state,
    )
    assert "checkpoint" in result.text.lower()
    assert result.metadata.get("no_automatic_replay") is True
    assert state["replan_available"] is False

def test_terminal_deadline_checkpoint_resume_does_not_replay(tmp_path):
    first = AgentService(max_step_seconds=.1)
    first.configure_checkpoints(tmp_path)
    p = AgentPlan("synthetic", [PlanStep("one", "tool"), PlanStep("two", "tool")])
    first.execute(p, {"tool": lambda _: time.sleep(.2)})
    fresh = AgentService()
    fresh.configure_checkpoints(tmp_path)
    resumed = fresh.resume(p.metadata["task_id"])
    calls = []
    fresh.execute(resumed, {"tool": lambda _: calls.append("unexpected")})
    assert calls == []
    assert resumed.steps[0].metadata["handler_stopped"] is True
    assert resumed.steps[1].status == StepStatus.BLOCKED
    assert BrainAgentBoundary(fresh, {}).summarize(resumed).metadata["no_automatic_replay"] is True


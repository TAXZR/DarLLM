"""The window shows each step of an Agent plan while it runs."""
import json

import pytest

from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_mode import BrainAgentMode
from app.core.agent_service import AgentService
from app.core.brain import MainAI
from app.core.models import AIRequest
from app.core.turn import Turn, TurnStopped

PLAN = {
    "steps": [
        {"id": "find", "action": "tool", "target": "file:search", "arguments": {"query": "lecture"}},
        {
            "id": "read", "action": "skill", "target": "pdf_reader",
            "arguments": {"path": "$step:find.result"}, "depends_on": ["find"],
        },
    ]
}


def run(handlers, turn, plan=PLAN):
    brain = object.__new__(MainAI)
    brain.agent_mode = BrainAgentMode(BrainAgentBoundary(AgentService(max_attempts=1), handlers))
    return brain._run_agent_plan(AIRequest("x", metadata={"turn": turn}), {"kind": "agent", "arguments": plan})


def states(seen):
    """Every different state the window saw, in order."""
    shown = []
    for report in seen:
        state = [step["status"] for step in report["steps"]]
        if not shown or shown[-1] != state:
            shown.append(state)
    return shown


def test_each_step_is_reported_as_it_happens():
    turn, seen = Turn(), []
    turn.on_report = seen.append
    during = []

    def handler(target, **_):
        during.append([step["status"] for step in seen[-1]["steps"]])
        return "a.pdf"

    assert run({"tool": handler, "skill": handler}, turn).ok
    assert during == [["running", "pending"], ["succeeded", "running"]]
    assert states(seen) == [
        ["pending", "pending"], ["running", "pending"], ["succeeded", "pending"],
        ["succeeded", "running"], ["succeeded", "succeeded"],
    ]
    assert seen[0]["steps"] == [
        {"id": "find", "target": "file:search", "detail": "lecture", "status": "pending"},
        {"id": "read", "target": "skill:pdf_reader", "detail": "", "status": "pending"},
    ]
    assert {report["stage"] for report in seen} == {"agent"}
    assert (seen[-1]["done"], seen[-1]["total"]) == (2, 2)


def test_a_failed_step_and_the_one_that_needed_it_are_reported():
    turn, seen = Turn(), []
    turn.on_report = seen.append

    def fail(target, **_):
        raise ValueError("no such file")

    assert not run({"tool": fail, "skill": fail}, turn).ok
    assert states(seen)[-1] == ["failed", "blocked"]


def test_a_retried_step_goes_back_to_running():
    turn, seen, calls = Turn(), [], []
    turn.on_report = seen.append

    def flaky(target, **_):
        calls.append(target)
        if len(calls) == 1:
            raise RuntimeError("busy")
        return "ok"

    service = AgentService(max_attempts=2)
    plan = service.prepare_plan({"steps": PLAN["steps"][:1]})
    service.execute(plan, {"tool": flaky}, lambda p: seen.append(p.outline()[0]["status"]))
    assert seen == ["pending", "running", "running", "succeeded"]


def test_a_path_is_shown_by_its_file_name():
    service = AgentService()
    plan = service.prepare_plan({"steps": [
        {"id": "a", "action": "tool", "target": "file:inspect", "arguments": {"path": "C:\\work\\a.pdf"}},
        {"id": "b", "action": "skill", "target": "calculator", "arguments": {"expression": "10/2"}},
    ]})
    assert [step["detail"] for step in plan.outline()] == ["a.pdf", "10/2"]


def test_no_step_starts_after_the_user_stops():
    turn, calls = Turn(), []

    def handler(target, **_):
        calls.append(target)
        turn.stop()
        return "a.pdf"

    with pytest.raises(TurnStopped):
        run({"tool": handler, "skill": handler}, turn)
    assert calls == ["file:search"]


def test_a_plan_without_a_user_reports_nothing():
    brain = object.__new__(MainAI)
    brain.agent_mode = BrainAgentMode(BrainAgentBoundary(AgentService(), {"tool": lambda *_, **__: 1, "skill": lambda *_, **__: 1}))
    assert brain._run_agent_plan(AIRequest("x"), {"kind": "agent", "arguments": PLAN}).ok


def test_the_steps_reach_the_stream_and_the_answer_follows(tmp_path):
    from test_brain_agent_e2e import AgentPlanProvider

    from app.core.capabilities.catalog import CapabilitySpec
    from app.core.models import ModelInfo
    from app.core.orchestrator import Orchestrator

    prompts = tmp_path / "data" / "prompts"
    prompts.mkdir(parents=True)
    (prompts / "base_prompt.md").write_text("Test base prompt.", encoding="utf-8")
    orchestrator = Orchestrator(tmp_path)
    model = ModelInfo("m", "M", "fixture", "local", capabilities=["chat"], status="idle")
    orchestrator.model_manager.models[model.id] = model
    orchestrator.model_manager.providers["fixture"] = AgentPlanProvider()
    orchestrator.model_manager.set_main_model(model.id)
    schema = {"type": "object", "properties": {}}
    for name, action in (("produce", lambda **_: {"number": 21}), ("double", lambda value, **_: {"value": value["number"] * 2})):
        orchestrator.capabilities.register(
            CapabilitySpec(id=f"test:{name}", kind="tool", name=name, description=name, input_schema=schema), action
        )
    turn, events = Turn(), []
    turn.on_report = lambda report: events.append([step["status"] for step in report["steps"]])
    for chunk in orchestrator.chat_stream("double it", turn=turn):
        events.append(chunk)
    text = "".join(event for event in events if isinstance(event, str))
    assert text == "The doubled value is 42."
    first_word = next(index for index, event in enumerate(events) if isinstance(event, str))
    assert events[first_word - 1] == ["succeeded", "succeeded"]
    assert json.dumps(events)  # Nothing in a report is beyond JSON.

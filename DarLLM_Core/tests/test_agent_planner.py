import pytest

from app.core.agent_planner import AgentPlanner


def test_planner_accepts_valid_dag():
    planner = AgentPlanner({"skill", "specialist", "tool"})
    plan = planner.from_json({
        "goal": "do work",
        "steps": [
            {"id": "a", "action": "tool", "target": "tool:x"},
            {"id": "b", "action": "skill", "target": "skill:x", "depends_on": ["a"]},
        ],
    })
    assert plan.goal == "do work"
    assert plan.steps[1].depends_on == ["a"]


def test_planner_rejects_unknown_action():
    planner = AgentPlanner({"skill"})
    with pytest.raises(ValueError, match="Unsupported plan action"):
        planner.from_json({"steps": [{"id": "a", "action": "shell"}]})


def test_planner_rejects_unknown_dependency():
    planner = AgentPlanner({"tool"})
    with pytest.raises(ValueError, match="unknown dependencies"):
        planner.from_json({"steps": [{"id": "a", "action": "tool", "depends_on": ["missing"]}]})


def test_planner_rejects_cycles():
    planner = AgentPlanner({"tool"})
    with pytest.raises(ValueError, match="dependency cycle"):
        planner.from_json({
            "steps": [
                {"id": "a", "action": "tool", "depends_on": ["b"]},
                {"id": "b", "action": "tool", "depends_on": ["a"]},
            ]
        })


def test_planner_rejects_duplicate_ids():
    planner = AgentPlanner({"tool"})
    with pytest.raises(ValueError, match="unique"):
        planner.from_json({
            "steps": [
                {"id": "a", "action": "tool"},
                {"id": "a", "action": "tool"},
            ]
        })

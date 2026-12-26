from pathlib import Path

from app.core.models import AIResponse
from app.core.orchestrator import Orchestrator


def test_automation_runner_does_not_touch_conversation(tmp_path: Path):
    app = Orchestrator(Path.cwd(), data_dir=tmp_path)
    before = len(app.list_conversations())

    calls = []

    class FakeBrain:
        def run(self, request):
            calls.append(request)
            return AIResponse("done", "model", "provider")

    app.brain = FakeBrain()
    result = app._run_automation({"id": "a1", "prompt": "scheduled work"})
    assert result.text == "done"
    assert calls[0].metadata["automation_run"] is True
    assert calls[0].metadata["automation_id"] == "a1"
    assert len(app.list_conversations()) == before

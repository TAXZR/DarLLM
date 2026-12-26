from pathlib import Path

from app.core.models import ModelInfo
from app.core.orchestrator import Orchestrator


class FixtureProvider:
    def list_models(self):
        return [
            ModelInfo(
                id="fixture:chat",
                name="Fixture Chat Model",
                provider="fixture",
                kind="test",
                status="idle",
                capabilities=["chat"],
            )
        ]


def test_registry_sync_uses_isolated_data_and_provider(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    orchestrator.model_manager.register_provider("fixture", FixtureProvider())

    assert orchestrator.model_manager.get("fixture:chat").name == "Fixture Chat Model"
    assert [model.id for model in orchestrator.model_manager.registry.all()] == ["fixture:chat"]

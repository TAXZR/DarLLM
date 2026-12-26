import unittest
from pathlib import Path

from app.skills.registry import SkillPermissionRequired, SkillRegistry


class SkillEngineTests(unittest.TestCase):

    def setUp(self):
        self.registry = SkillRegistry(Path.cwd())

    def test_discovery(self):
        ids = {skill.id for skill in self.registry.list()}

        self.assertIn("calculator", ids)
        self.assertIn("text_stats", ids)
        self.assertIn("file_info", ids)
        self.assertIn("system_info", ids)

    def test_calculator(self):
        result = self.registry.execute(
            "calculator",
            {"expression": "2 + 3 * 4"},
        )
        self.assertEqual(result, "14")

    def test_text_stats(self):
        result = self.registry.execute(
            "text_stats",
            {"text": "hello world"},
        )
        self.assertEqual(result["words"], 2)
        self.assertEqual(result["characters"], 11)

    def test_lazy_loading(self):
        self.assertEqual(
            self.registry.loaded_skill_ids(),
            [],
        )

        self.registry.execute(
            "calculator",
            {"expression": "10 / 2"},
        )

        self.assertIn(
            "calculator",
            self.registry.loaded_skill_ids(),
        )

    def test_search(self):
        results = self.registry.search("calculate numbers")
        self.assertTrue(results)
        self.assertEqual(results[0].id, "calculator")


if __name__ == "__main__":
    unittest.main()


def test_user_installed_skill_requires_confirmation_before_import(tmp_path):
    import json

    project_root = Path(__file__).resolve().parents[1]
    skill_dir = tmp_path / "data" / "skills"
    skill_dir.mkdir(parents=True)
    (skill_dir / "external.json").write_text(json.dumps({
        "id": "external_probe",
        "name": "External Probe",
        "description": "A user-installed skill.",
        "category": "Test",
        "module": "missing_untrusted_module",
        "function": "run",
        "permission": "safe",
    }), encoding="utf-8")
    registry = SkillRegistry(project_root, data_dir=tmp_path)

    assert registry.get("external_probe").permission == "confirm"
    try:
        registry.execute("external_probe")
    except SkillPermissionRequired:
        pass
    else:
        raise AssertionError("external skill ran without user confirmation")
    assert registry.loaded_skill_ids() == []

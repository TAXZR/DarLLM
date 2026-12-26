import tempfile
import unittest
import zipfile
from pathlib import Path

from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.core.capabilities.schema import SchemaValidationError, validate
from app.core.delegation_protocol import DelegationProtocol
from app.core.model_system.package_validator import ModelPackageValidator


class SecurityHardeningTests(unittest.TestCase):
    def test_protocol_accepts_tool_and_rejects_unknown_kind(self):
        request = DelegationProtocol.parse(
            '{"kind":"tool","target":"file:inspect","arguments":{"path":"x"}}'
        )
        self.assertIsNotNone(request)
        self.assertEqual(request.kind, "tool")
        self.assertIsNone(
            DelegationProtocol.parse(
                '{"kind":"unknown","target":"x","arguments":{}}'
            )
        )

    def test_blocked_and_confirmed_permissions_are_enforced(self):
        catalog = CapabilityCatalog()
        catalog.register(
            CapabilitySpec(
                id="tool:blocked", kind="tool", name="b", description="b",
                input_schema={"type":"object","properties":{}}, permission="blocked",
            ),
            lambda **_: "no",
        )
        with self.assertRaises(PermissionError):
            catalog.execute("tool:blocked")
        catalog.register(
            CapabilitySpec(
                id="tool:confirm", kind="tool", name="c", description="c",
                input_schema={"type":"object","properties":{}}, permission="confirm",
            ),
            lambda **_: "ok",
        )
        with self.assertRaises(PermissionError):
            catalog.execute("tool:confirm")
        self.assertEqual(catalog.execute("tool:confirm", confirmed=True), "ok")

    def test_additional_properties_can_be_closed(self):
        schema = {
            "type": "object",
            "required": ["path"],
            "properties": {"path": {"type": "string"}},
            "additionalProperties": False,
        }
        validate({"path": "x"}, schema)
        with self.assertRaises(SchemaValidationError):
            validate({"path": "x", "unexpected": "y"}, schema)

    def test_zip_path_traversal_and_executable_are_rejected(self):
        validator = ModelPackageValidator()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for member in ["../escape.gguf", "/absolute.gguf", "C:/drive.gguf"]:
                archive = root / (member.replace("/", "_").replace(":", "_") + ".zip")
                with zipfile.ZipFile(archive, "w") as zf:
                    zf.writestr(member, b"x" * 2048)
                with self.assertRaises(ValueError):
                    validator.validate_archive(archive)
            archive = root / "bad.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("evil.exe", b"x" * 2048)
            with self.assertRaises(ValueError):
                validator.validate_archive(archive)


if __name__ == "__main__":
    unittest.main()

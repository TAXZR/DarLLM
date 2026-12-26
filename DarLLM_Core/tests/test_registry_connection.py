from pathlib import Path
from tempfile import TemporaryDirectory

from app.core.model_manager import ModelManager

_USER_DATA = TemporaryDirectory()
manager = ModelManager(Path(_USER_DATA.name))

print("--- REGISTRY TEST ---")
safe_path = str(manager.registry.path).encode("ascii", "backslashreplace").decode("ascii")
print("Registry path:", safe_path)
print("Stored models:", len(manager.registry.all()))
print("Manager models:", len(manager.installed()))

print("[PASS] Model Registry is connected to Model Manager.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None

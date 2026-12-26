from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.core.model_system.package_manager import ModelPackageManager

cases = [
    "Qwen3-1.7B-Q4_K_M",
    "Qwen3 1.7B / Q4 K M",
    "model_with_underscores",
]

digest = "0123456789abcdef" * 4

print("--- MODEL RUNTIME NAME TEST ---")

runtime = PackageLocalRuntime._safe_runtime_name(digest)
assert runtime == "darllm-0123456789abcdef:latest"
assert PackageLocalRuntime._is_safe_model_name(runtime)

for case in cases:
    package_id = ModelPackageManager._safe_id(case)
    assert package_id == package_id.lower()
    assert " " not in package_id
    assert "/" not in package_id

print("[PASS] Runtime names and future package IDs are canonical.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None

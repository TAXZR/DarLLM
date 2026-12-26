from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(json.dumps({"error": "exactly one request path is required"}), file=sys.stderr)
        return 2
    request_path = Path(sys.argv[1]).resolve()
    if request_path != Path("/sandbox/request.json"):
        print(json.dumps({"error": "request path is outside sandbox contract"}), file=sys.stderr)
        return 3
    request = json.loads(request_path.read_text(encoding="utf-8-sig"))
    module_name = str(request.get("module") or "")
    function_name = str(request.get("function") or "")
    if not module_name.startswith("app.skills."):
        print(json.dumps({"error": "module outside skill namespace"}), file=sys.stderr)
        return 4
    source = request.get("user_source")
    if source is None:
        module = importlib.import_module(module_name)
        runner = getattr(module, function_name, None)
    else:
        parts = module_name.split(".")
        if (len(parts) != 4 or parts[:3] != ["app", "skills", "user"] or not parts[3].isidentifier()
                or not function_name.isidentifier() or not isinstance(source, str)
                or not source.strip() or len(source.encode("utf-8")) > 128 * 1024):
            raise ValueError("Invalid isolated user skill artifact")
        namespace = {"__name__": module_name}
        exec(compile(source, "<user-skill>", "exec"), namespace)
        runner = namespace.get(function_name)
    if not callable(runner):
        print(json.dumps({"error": "skill runner is not callable"}), file=sys.stderr)
        return 5
    result = runner(
        dict(request.get("context") or {}),
        dict(request.get("arguments") or {}),
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

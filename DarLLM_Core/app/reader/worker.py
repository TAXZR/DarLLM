"""The reader: opens files inside the box and hands back text, pictures or changed files.

    python worker.py <folders with libraries...>

It takes one job as JSON from its input, writes the result to its own folder, and
ends. It has no network, no settings and no secrets, and must not need any.
"""
import json
import os
import sys
import time
from pathlib import Path


def _find_modules() -> None:
    """Make ``app`` and the libraries importable. The folder above ``app`` is closed, so Python cannot search it."""
    import importlib.util

    sys.path[:] = [path for path in sys.path if Path(path) != Path(__file__).parent] + sys.argv[1:]
    home = Path(__file__).resolve().parents[1]
    about = importlib.util.spec_from_file_location("app", home / "__init__.py", submodule_search_locations=[str(home)])
    module = importlib.util.module_from_spec(about)
    sys.modules["app"] = module
    about.loader.exec_module(module)


def _turn(speak):
    from app.core.turn import Turn

    class Told(Turn):
        """Tells Core how far the work is. Core ends this program when the user stops it."""

        last = 0.0

        def report(self, stage, done, total=0, **_):
            speak([stage, done, total])

        def check(self):
            if time.monotonic() - self.last > 1:
                self.last = time.monotonic()
                speak(["", 0, 0])  # Still at it.

    return Told()


def main() -> int:
    job = json.loads(sys.stdin.buffer.read())
    _find_modules()
    from app.reader import client, tasks

    def speak(said: list) -> None:
        os.write(1, f"{client.MARK}{json.dumps(said)}\n".encode())

    folder = Path(job["folder"])
    try:
        run = tasks.TASKS[job["task"]]
        answer = {"result": run([Path(path) for path in job["files"]], folder, _turn(speak), **job["arguments"])}
    except MemoryError:
        answer = {"error": "memory"}
    except Exception as exc:
        answer = tasks.explained(exc)
    (folder / client.ANSWER).write_text(json.dumps(answer), encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)  # Without waiting for the libraries to put themselves away.


if __name__ == "__main__":
    main()

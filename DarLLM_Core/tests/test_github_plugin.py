from __future__ import annotations

import json
import sys
import time

import pytest

from app.core.capabilities.catalog import CapabilityCatalog
from app.core.config import CoreConfig
from app.core.passages import query
from app.core.token_budget import estimate_tokens
from app.core_service.server import CoreAPI, CoreAPIRequestError
from app.plugins.base import PluginError
from app.plugins.github import snapshot as snapshots
from app.plugins.github.api import GitHubApi
from app.plugins.github.plugin import GitHubPlugin, repo_name
from app.plugins.github.snapshot import RepoFile, Snapshot
from app.plugins.manager import PluginManager
from app.plugins.secret_store import SecretStore
from tests.fake_github import COMMIT, FakeGitHub

READY = {"access_token": "key-1", "refresh_token": "again-1", "expires_in": 28800}


@pytest.fixture
def github():
    fake = FakeGitHub()
    yield fake
    fake.close()


@pytest.fixture
def make(github, tmp_path):
    made = []

    def build(room: int = 3_000):
        plugin = GitHubPlugin(tmp_path, "client", "darllm", GitHubApi(github.url, github.url))
        catalog = CapabilityCatalog()
        made.append(PluginManager([plugin], catalog, lambda: room))
        return plugin, catalog, made[-1]

    yield build
    for manager in made:
        manager.close()


def until(done, seconds: float = 5.0):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.01)


def signed_in(github, plugin, answer=READY):
    github.sign_in_answers = [{"error": "authorization_pending"}, dict(answer)]
    plugin.sign_in()
    until(lambda: plugin.status().sign_in.state == "signed_in" and len(plugin.status().sources) >= 2)


def code_of(call) -> str:
    with pytest.raises(PluginError) as caught:
        call()
    return caught.value.code


def test_a_public_repository_works_without_an_account(github, make):
    plugin, catalog, _ = make()
    assert catalog.by_kind("tool") == []
    plugin.add("https://github.com/them/open/tree/main")
    [source] = plugin.status().sources
    assert (source.id, source.allowed, source.private, source.added) == ("Them/Open", True, False, True)
    assert [spec.id for spec in catalog.by_kind("tool")] == ["github:commits", "github:issues", "github:read"]
    answer = catalog.execute("github:read", repo="Them/Open")
    assert "A small store for a course" in answer and "class Cart:" in answer and "src/login.py" in answer
    assert "hidden" not in answer and "files of libraries" in answer
    assert all(key is None for _, key in github.asked)
    plugin.remove("Them/Open")
    assert catalog.by_kind("tool") == [] and plugin.status().sources == []


@pytest.mark.parametrize("text", ["", "shop", "https://evil.example/a/b", "a/b/c", "../b", "a/..", "a b/c", "x@github.com/a/b"])
def test_only_repository_names_are_accepted(text):
    assert code_of(lambda: repo_name(text)) == "plugin_bad_name"


@pytest.mark.parametrize("text", ["me/shop", " me/shop ", "github.com/me/shop", "https://github.com/me/shop.git", "https://www.github.com/me/shop/issues/3?x=1#y"])
def test_links_become_names(text):
    assert repo_name(text) == "me/shop"


def test_signing_in_offers_repositories_but_allows_none(github, make):
    plugin, catalog, _ = make()
    plugin.sign_in()
    waiting = plugin.status().sign_in
    # The page is ours to name, whatever the answer says.
    assert (waiting.state, waiting.code, waiting.url) == ("waiting", "ABCD-1234", f"{github.url}/login/device")
    github.sign_in_answers = [dict(READY)]
    until(lambda: plugin.status().sources)
    status = plugin.status()
    assert status.sign_in.account == "me" and status.choose_url.endswith("/apps/darllm/installations/new")
    assert [(item.id, item.allowed) for item in status.sources] == [("me/notes", False), ("me/shop", False)]
    assert catalog.by_kind("tool") == []
    plugin.allow("me/shop", True)
    assert catalog.get("github:read").input_schema["properties"]["repo"]["enum"] == ["me/shop"]
    with pytest.raises(ValueError):
        catalog.execute("github:read", repo="me/notes")
    assert code_of(lambda: plugin._read(100, "me/notes")) == "plugin_not_allowed"
    assert "key-1" not in json.dumps(str(plugin.status()))


@pytest.mark.parametrize(("answer", "error"), [("access_denied", "plugin_denied"), ("expired_token", "plugin_code_expired"), ("device_flow_disabled", "plugin_failed")])
def test_a_refused_sign_in_says_why(github, make, answer, error):
    plugin, _, _ = make()
    github.sign_in_answers = [{"error": answer}]
    plugin.sign_in()
    until(lambda: plugin.status().sign_in.state == "signed_out")
    assert plugin.status().sign_in.error == error


def test_a_cancelled_code_never_signs_in(github, make):
    plugin, _, _ = make()
    plugin.sign_in()
    plugin.sign_out()
    github.sign_in_answers = [dict(READY)]
    time.sleep(0.2)
    assert plugin.status().sign_in.state == "signed_out"


def test_signing_out_forgets_everything_private(github, make, tmp_path):
    plugin, catalog, _ = make()
    plugin.add("them/open")
    signed_in(github, plugin)
    plugin.allow("me/shop", True)
    catalog.execute("github:read", repo="me/shop")
    plugin.sign_out()
    assert [item.id for item in plugin.status().sources] == ["Them/Open"]
    assert not plugin._snapshots and not (tmp_path / "data/plugins/github.key").exists()
    assert "me/shop" not in (tmp_path / "data/plugins/github.json").read_text(encoding="utf-8")
    assert catalog.get("github:read").input_schema["properties"]["repo"]["enum"] == ["Them/Open"]


def test_choices_survive_a_restart_and_follow_what_github_shares(github, make):
    plugin, _, _ = make()
    signed_in(github, plugin)
    plugin.allow("me/shop", True)
    again, _, _ = make()
    assert [item.id for item in again.status().sources if item.allowed] == ["me/shop"]
    github.installed = [{"full_name": "me/notes", "private": True}]
    plugin.refresh()
    assert [(item.id, item.allowed) for item in plugin.status().sources] == [("me/notes", False)]


def test_a_repository_that_is_no_longer_shared_is_not_read_from_memory(github, make):
    plugin, catalog, _ = make()
    signed_in(github, plugin)
    plugin.allow("me/shop", True)
    assert "tax" in catalog.execute("github:read", repo="me/shop", path="src/cart.py")
    downloads = sum("tarball" in path for path, _ in github.asked)
    catalog.execute("github:read", repo="me/shop", question="password")
    assert sum("tarball" in path for path, _ in github.asked) == downloads == 1
    github.installed = []
    assert code_of(lambda: catalog.execute("github:read", repo="me/shop")) == "plugin_not_found"


def test_the_key_is_renewed_before_it_ends(github, make):
    plugin, catalog, _ = make()
    signed_in(github, plugin, {**READY, "expires_in": 100})
    plugin.allow("me/shop", True)
    catalog.execute("github:commits", repo="me/shop")
    assert github.asked[-1][1] == "key-2"
    renewals = [form for form in github.forms if form.get("grant_type") == "refresh_token"]
    assert len(renewals) == 1 and "client_secret" not in renewals[0]


def test_a_sign_in_that_github_ended_says_so(github, make):
    plugin, catalog, _ = make()
    signed_in(github, plugin)
    plugin.allow("me/shop", True)
    github.keys = set()
    assert code_of(lambda: catalog.execute("github:commits", repo="me/shop")) == "plugin_signed_out"
    status = plugin.status()
    assert (status.sign_in.state, status.sign_in.error, status.sources) == ("signed_out", "plugin_signed_out", [])
    assert catalog.by_kind("tool") == []


def test_a_question_finds_the_code_about_it(github, make):
    plugin, catalog, _ = make(room=700)
    github.files |= {f"src/filler{n}.py": "value = compute()\n" * 60 for n in range(40)}
    plugin.add("them/open")
    answer = catalog.execute("github:read", repo="Them/Open", question="check password login")
    assert "def check_password" in answer and "src/login.py" in answer
    assert estimate_tokens(answer) <= 700


def test_paths_name_files_and_folders(github, make):
    plugin, catalog, _ = make(room=500)
    github.files["src/long.py"] = "\n".join(f"line_{n} = {n}" for n in range(5000))
    plugin.add("them/open")

    def read(path):
        return catalog.execute("github:read", repo="Them/Open", path=path)

    assert "check_password" in read("login.py")
    assert "cart.py" in read("src/") and "README" not in read("src")
    assert "docs/cart.py" in read("cart.py") and "Several files" in read("cart.py")
    assert "not a text file" in read("logo.png")
    assert "There is no file" in read("nope.py")
    assert "long" in read("src/long.py") and estimate_tokens(read("src/long.py")) <= 520


def test_issues_and_history(github, make):
    plugin, catalog, _ = make()
    plugin.add("them/open")

    def ask(tool, **arguments):
        return catalog.execute(f"github:{tool}", repo="Them/Open", **arguments)

    listed = ask("issues")
    assert "#3 Tax is wrong" in listed and "labels: bug" in listed and "15%" in listed and "#4" not in listed
    assert "#4 A change" in ask("issues", kind="pulls")
    assert "ali, 2026-12-21: I agree" in ask("issues", number=3)
    change = ask("issues", number=4)
    assert "merged" in change and "+0.15" in change
    assert f"{COMMIT[:10]}, 2026-12-22 by Sara: Fix tax" in ask("commits")
    assert "+0.15" in ask("commits", commit=COMMIT[:10])
    with pytest.raises(ValueError):
        ask("commits", ref="../../../user")


def test_a_huge_repository_is_read_in_part(github, make, monkeypatch):
    plugin, catalog, _ = make()
    monkeypatch.setattr(snapshots, "MAX_TEXT", 100)
    plugin.add("them/open")
    assert "too large to read completely" in catalog.execute("github:read", repo="Them/Open")
    plugin._snapshots.clear()
    monkeypatch.setattr(snapshots, "MAX_DOWNLOAD", 600)
    import random

    github.files = {**github.files, "z.txt": "".join(random.choices("abcdefgh \n", k=50_000))}
    assert "too large to read completely" in catalog.execute("github:read", repo="Them/Open")


def test_the_download_never_leaves_github_and_the_key_never_leaves_the_api(github, make):
    plugin, catalog, _ = make()
    plugin.add("them/open")
    github.redirect = "http://127.0.0.1:9/stolen"
    assert code_of(lambda: catalog.execute("github:read", repo="Them/Open")) == "plugin_refused"

    from urllib.request import Request

    from app.plugins.github.api import _Redirects

    follow = _Redirects({"api.github.com", "codeload.github.com"}, "https")
    request = Request("https://api.github.com/a", headers={"Authorization": "Bearer key"})
    assert not follow.redirect_request(request, None, 302, "", {}, "https://codeload.github.com/b").has_header("Authorization")
    assert follow.redirect_request(request, None, 301, "", {}, "https://api.github.com/b").has_header("Authorization")
    for bad in ("http://codeload.github.com/b", "https://codeload.github.com.evil.example/b", "https://github.com/b"):
        assert code_of(lambda bad=bad: follow.redirect_request(request, None, 302, "", {}, bad)) == "plugin_refused"


@pytest.mark.parametrize(
    ("status", "headers", "code"),
    [(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1"}, "plugin_limit"), (429, {"Retry-After": "120"}, "plugin_limit"), (403, {}, "plugin_not_found"), (502, {}, "plugin_failed")],
)
def test_refusals_have_reasons(github, make, status, headers, code):
    plugin, _, _ = make()
    github.refuse = (status, headers)
    assert code_of(lambda: plugin.add("them/open")) == code


def test_no_internet_is_said_plainly(tmp_path):
    plugin = GitHubPlugin(tmp_path, api=GitHubApi("http://127.0.0.1:9", "http://127.0.0.1:9"))
    assert plugin.status().sign_in.state == "unavailable"
    assert code_of(lambda: plugin.add("a/b")) == "plugin_offline"
    assert code_of(plugin.sign_in) == "plugin_no_sign_in"


def test_a_damaged_list_allows_nothing_and_is_kept(tmp_path):
    folder = tmp_path / "data" / "plugins"
    folder.mkdir(parents=True)
    (folder / "github.json").write_text('{"sources": [{"id": "../x"}]}', encoding="utf-8")
    assert GitHubPlugin(tmp_path).status().sources == []
    assert list(folder.glob("github.corrupt-*"))


def test_a_saved_key_is_readable_only_through_windows(tmp_path):
    store = SecretStore(tmp_path / "x.key")
    store.save({"access": "very-secret"})
    assert store.load() == {"access": "very-secret"}
    other = SecretStore(tmp_path / "x.key")
    if sys.platform == "win32":
        assert "very-secret" not in store.path.read_text() and other.load() == {"access": "very-secret"}
        store.path.write_text("bm90IHNlYWxlZA==")
        assert other.load() == {"access": "very-secret"}  # From memory; the file is broken.
        assert SecretStore(store.path).load() is None
    else:
        assert not store.path.exists() and other.load() is None
    store.clear()
    assert store.load() is None and not store.path.exists()


def test_the_window_manages_plugins_through_core(github, tmp_path, monkeypatch):
    core = CoreAPI(tmp_path, data_dir=tmp_path)
    plugin = core.app.plugins._plugins["github"]
    plugin._api = GitHubApi(github.url, github.url)
    act = lambda **params: core.dispatch({"method": "plugin_action", "params": {"plugin_id": "github", **params}})
    [status] = act(action="add", source="them/open")["plugins"]
    assert status["sources"][0]["id"] == "Them/Open" and status["sign_in"]["state"] == "signed_out"
    assert core.dispatch({"method": "plugins"})["plugins"] == [status]
    assert "github:read" in core.app.brain.system_prompt()
    for bad in ({"action": "status"}, {"action": "add"}, {"action": "allow", "source": 1}, {}):
        with pytest.raises(CoreAPIRequestError):
            act(**bad)
    act(action="block", source="Them/Open")
    assert "github:read" not in core.app.brain.system_prompt()
    core.shutdown()


def test_the_brain_reads_a_repository_and_reports_it(github, make):
    from types import SimpleNamespace

    from app.core.brain import MainAI
    from app.core.models import AIRequest
    from app.core.turn import Turn

    plugin, catalog, _ = make(room=5_000)
    github.files["src/big.py"] = "def read_the_part(value): return value\n" * 3_000
    plugin.add("them/open")
    delegation = SimpleNamespace(catalog=catalog, capabilities=list, skill_catalog=list)
    brain = MainAI(None, None, delegation)
    turn, seen = Turn(), []
    turn.on_report = seen.append
    call = {"kind": "tool", "target": "github:read", "arguments": {"repo": "Them/Open", "path": "src/big.py", "question": None}}
    request = AIRequest("read it", metadata={"turn": turn})
    result = brain._execute_delegation(request, call)
    assert result.status == "ok" and seen[0]["stage"] == "plugin:github"
    shown = brain._add_result_turn(request, AIRequest("read it"), call, result).metadata["chat_messages"][-1]["content"]
    assert len(shown) > 8_500 and "[result truncated]" not in shown  # More than an ordinary tool may use.


@pytest.mark.parametrize(
    ("message", "tool", "arguments"),
    [
        ("لخص لي مشروع open اللي في GitHub", "read", {}),
        ("في مستودعopen، كيف يتأكد الكود من كلمة السر؟", "read", {}),
        ("what does src/login.py do in them/open?", "read", {"path": "src/login.py"}),
        ("وش آخر التعديلات في open", "commits", {}),
        ("What were the last commits in https://github.com/them/open", "commits", {}),
        ("لخص الـ issues في open", "issues", {"kind": "issues", "state": "open"}),
        ("اعرض كل الـ pull requests المقفلة في open", "issues", {"kind": "pulls", "state": "closed"}),
        ("اشرح issue رقم 3 في open", "issues", {"number": 3}),
        ("اقرا مشروعي", "read", {}),
    ],
)
def test_a_message_about_a_repository_says_what_to_read(github, make, message, tool, arguments):
    plugin, _, manager = make()
    assert manager.look_ups(message, []) == []  # Nothing is allowed yet.
    plugin.add("them/open")
    [call] = manager.look_ups(message, [])
    assert (call["kind"], call["target"]) == ("tool", f"github:{tool}")
    assert {"repo": "Them/Open", **arguments}.items() <= call["arguments"].items()
    assert "open" not in call["arguments"].get("question", "").lower()


def test_only_messages_about_a_repository_read_it(github, make):
    plugin, _, manager = make()
    signed_in(github, plugin)
    plugin.add("them/open")
    plugin.allow("me/shop", True)
    for message in ("وش عاصمة اليابان؟", "reopen the opened door", "open-source", "وش في me/notes", "اقرا مشروعي"):
        assert manager.look_ups(message, []) == [], message
    repos = lambda message, earlier=(): [call["arguments"]["repo"] for call in manager.look_ups(message, list(earlier))]
    assert repos("قارن shop مع open") == ["me/shop", "Them/Open"]
    assert repos("ووين الدالة اللي تحسب الضريبة؟", ["لخص shop"]) == ["me/shop"]
    assert repos("شرايك فيه؟", ["سؤال ثاني", "سؤال ثالث", "لخص shop"]) == []


def test_a_question_whose_words_are_not_in_the_code_shows_the_project(github, make):
    plugin, catalog, _ = make()
    plugin.add("them/open")
    assert "A small store" in catalog.execute("github:read", repo="Them/Open", question="وش فايدته")
    answer = catalog.execute("github:read", repo="Them/Open", question="password with Node.js", path="Node.js")
    assert "no file Node.js" in answer and "check_password" in answer


def test_the_model_answers_from_the_repository_without_asking_for_it(github, tmp_path, monkeypatch):
    from app.core import orchestrator

    monkeypatch.setattr(orchestrator, "search_words", lambda ask, question, sample, turn, language="": "password, login")
    core = CoreAPI(tmp_path, data_dir=tmp_path)
    app = core.app
    app.plugins._plugins["github"]._api = GitHubApi(github.url, github.url)
    app.plugins.act("github", "add", "them/open")
    monkeypatch.setattr(app.brain, "resolve_main_model", lambda: "m")
    monkeypatch.setattr(app.model_manager, "context_window", lambda _=None: 32_768)
    monkeypatch.setattr(app, "ensure_chat_model", lambda: "m")
    monkeypatch.setattr(app.brain, "_route_vision", lambda request, _model: (request, None))
    seen = []

    def answer(request, _model):
        seen.append(request.metadata["chat_messages"])
        yield "تمام"

    monkeypatch.setattr(app.router, "run_stream", answer)
    assert "".join(app.chat_stream("كيف يتأكد open من كلمة السر؟")) == "تمام"
    shown = seen[0][-1]["content"]
    assert "def check_password" in shown and "not from memory" in shown and shown.endswith("كيف يتأكد open من كلمة السر؟")
    github.refuse = (429, {"Retry-After": "600"})
    "".join(app.chat_stream("لخص open"))
    assert "status: error" in seen[-1][-1]["content"] and "10 minutes" in seen[-1][-1]["content"]
    github.refuse = None
    "".join(app.chat_stream("وش عاصمة اليابان؟", conversation_id=app.new_chat()))
    assert len(seen[-1]) == 1
    core.shutdown()


def _snapshot(files: dict[str, str]) -> Snapshot:
    return Snapshot("me/shop", COMMIT, {path: RepoFile(len(text), text) for path, text in files.items()})


def test_the_file_about_a_question_is_shown_whole():
    """From half a file the model invents the names in the other half."""
    filler = "\n".join(f"    value_{number} = compute({number})" for number in range(90))
    files = {
        ".devcontainer/a.json": '{"signature": "expired"}',
        "src/timed.py": f"# signature expired timestamp\ndef first():\n{filler}\n\ndef unsign(max_age):\n    if elapsed > max_age: raise Late\n",
        "tests/test_timed.py": "def test_signature_expired_timestamp(): pass\n" * 40,
    }
    shown = _snapshot(files).about(query("signature expired timestamp").terms, 6_000)
    assert "raise Late" in shown and "value_45" in shown


def test_a_file_too_long_to_show_whole_still_names_its_functions():
    filler = "\n".join(f"    value_{number} = compute({number})" for number in range(900))
    files = {"src/timed.py": f"def first():  # signature expired\n{filler}\n\ndef unsign(max_age):\n    pass\n"}
    shown = _snapshot(files).about(query("signature expired").terms, 1_500)
    assert "def unsign(max_age):" in shown and "value_450 " not in shown
    assert estimate_tokens(shown) <= 1_600


def test_the_sign_in_button_works_in_a_new_install(tmp_path):
    settings = CoreConfig()
    plugin = GitHubPlugin(tmp_path, settings.github_client_id, settings.github_app_slug)
    assert plugin.status().sign_in.state == "signed_out"
    assert GitHubPlugin(tmp_path).status().sign_in.state == "unavailable"

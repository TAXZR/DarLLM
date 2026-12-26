"""The GitHub plugin: the model reads the repositories that the user allowed.

A public repository works without an account. For private ones the user signs in
and chooses on GitHub which repositories DarLLM may see. Whatever GitHub would
let DarLLM reach, a repository is read only while it is allowed here too.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.core.passages import LongText, choose, fold, query
from app.core.store_recovery import atomic_write_text, quarantine_corrupt_store
from app.core.token_budget import estimate_tokens, fit_ends, fit_start
from app.plugins.base import (
    LookUp,
    Plugin,
    PluginError,
    PluginStatus,
    PluginTool,
    Source,
)
from app.plugins.github.account import GitHubAccount
from app.plugins.github.api import GitHubApi
from app.plugins.github.snapshot import Snapshot, read_archive
from app.plugins.secret_store import SecretStore

logger = logging.getLogger(__name__)

MAX_ALLOWED = 20  # Their names are in every prompt.
_PART = r"[A-Za-z0-9_.-]{1,100}"
_NAME = re.compile(rf"({_PART})/({_PART}?)(?:\.git)?/?")
_LINK = re.compile(rf"(?:https?://)?(?:www\.)?github\.com/({_PART})/({_PART}?)(?:\.git)?(?:[/?#].*)?", re.IGNORECASE)
_REF = re.compile(r"(?!.*\.\.)[\w./@+-]{1,200}")

# What a message asks for, in folded letters (see ``fold``).
_NUMBER = re.compile(r"(?:issues?|pull requests?|\bprs?\b|ايشو|تذكره)\s*(?:رقم\s*)?#?\s*(\d{1,7})\b|(?<!\w)#(\d{1,7})\b")
_PULLS = re.compile(r"pull requests?|\bprs?\b|طلبات? الدمج")
_ISSUES = re.compile(r"\bissues?\b|(?:ال)?ايشوز?|(?:ال)?تذاكر")
_COMMITS = re.compile(
    r"\bcommits?\b|كوميت|سجل التعديلات|اخر (?:ال)?(?:تعديل|تحديث|تغيير)|(?:وش|ايش|شنو|ماذا) (?:الي |اللي )?(?:تغير|تعدل)"
    r"|what(?:'s| has| is)? (?:changed|new)|(?:latest|last|recent) (?:changes|updates)"
)
_MINE = re.compile(
    r"مشروعي|مستودعي|(?:ال|ل|بال|هال)مستودع|(?:ال)?ريبو|قيت ?هب|جيت ?هب|\bgit ?hub\b|\bmy (?:project|repo|code)|\b(?:the|this) repo"
)
_PATH = re.compile(r"(?<![\w./:-])[A-Za-z0-9_][\w./-]*\.[A-Za-z]\w{0,7}(?![\w/])", re.ASCII)
_NOISE_WORDS = re.compile(r"\bgit ?hub\b|\brepo(?:sitory)?\b|\bproject\b|(?:ال)?مستودع(?:ي|ات)?|(?:ال)?مشروعي?", re.IGNORECASE)


def repo_name(text: str) -> str:
    """Return "owner/name" from a name or a link."""
    match = _LINK.fullmatch(text.strip()) or _NAME.fullmatch(text.strip())
    if match is None or {".", ".."} & set(match.groups()):
        raise PluginError("plugin_bad_name", "This is not the name of a GitHub repository.")
    return f"{match[1]}/{match[2]}"


class GitHubPlugin(Plugin):
    id = "github"
    name = "GitHub"

    def __init__(self, data_dir: Path, client_id: str = "", app_slug: str = "", api: GitHubApi | None = None) -> None:
        folder = Path(data_dir) / "data" / "plugins"
        self._store = folder / "github.json"
        self._api = api or GitHubApi()
        self._app_slug = app_slug
        self._lock = threading.RLock()
        self._sources: dict[str, Source] = self._load()
        self._snapshots: OrderedDict[tuple[str, str], Snapshot] = OrderedDict()
        self._account = GitHubAccount(
            self._api, client_id if app_slug else "", SecretStore(folder / "github.key"), self._account_changed
        )

    # What the user sees and decides

    def status(self) -> PluginStatus:
        with self._lock:
            sources = [Source(item.id, item.private, item.allowed, item.added) for item in self._sources.values()]
        sources.sort(key=lambda item: item.id.lower())
        sign_in = self._account.status()
        choose_url = f"{self._api.web}/apps/{self._app_slug}/installations/new" if sign_in.state == "signed_in" else None
        return PluginStatus(self.id, self.name, sign_in, sources, choose_url)

    def sign_in(self) -> None:
        self._account.sign_in()

    def sign_out(self) -> None:
        """End the sign-in, or give up waiting for one."""
        if not self._account.signed_in:
            self._account.cancel()
            return
        self._account.sign_out()
        self._account_changed()

    def _account_changed(self) -> None:
        """After a sign-in, show what it brings. After a sign-out, forget all of it."""
        if self._account.signed_in:
            try:
                self.refresh()
            except PluginError as exc:
                logger.warning("The repositories could not be listed after signing in: %s", exc)
            return
        with self._lock:
            self._sources = {key: item for key, item in self._sources.items() if item.added}
            self._snapshots.clear()
            self._save()
        self.changed()

    def refresh(self) -> None:
        token = self._account.token()
        if token is None:
            return
        offered: dict[str, bool] = {}
        for installation in self._pages("/user/installations", "installations", token):
            path = f"/user/installations/{int(installation['id'])}/repositories"
            for repo in self._pages(path, "repositories", token):
                offered[str(repo["full_name"])] = bool(repo.get("private"))
        with self._lock:
            if not self._account.signed_in:
                return
            known = self._sources
            self._sources = {key: item for key, item in known.items() if item.added}
            for name, private in offered.items():
                old = known.get(name.lower())
                self._sources[name.lower()] = Source(name, private, bool(old and old.allowed), bool(old and old.added))
            self._save()
        self.changed()

    def allow(self, source: str, allowed: bool) -> None:
        with self._lock:
            item = self._sources.get(source.lower())
            if item is None:
                raise PluginError("plugin_not_found", "There is no such repository in the list.")
            if allowed and not item.allowed:
                self._check_room()
            item.allowed = allowed
            if not allowed:
                self._forget(item.id)
            self._save()
        self.changed()

    def add(self, source: str) -> None:
        name = repo_name(source)
        with self._lock:
            self._check_room()
        found = self._call(name, lambda token: self._api.get(f"/repos/{name}", token), public=True)
        name = str(found["full_name"])
        with self._lock:
            old = self._sources.get(name.lower())
            self._sources[name.lower()] = Source(name, bool(found.get("private")), True, old.added if old else True)
            self._save()
        self.changed()

    def remove(self, source: str) -> None:
        with self._lock:
            item = self._sources.get(source.lower())
            if item is None or not item.added:
                raise PluginError("plugin_not_found", "There is no such repository in the list.")
            del self._sources[source.lower()]
            self._forget(item.id)
            self._save()
        self.changed()

    def close(self) -> None:
        self._account.cancel()

    def _check_room(self) -> None:
        if sum(item.allowed for item in self._sources.values()) >= MAX_ALLOWED:
            raise PluginError("plugin_too_many", f"Only {MAX_ALLOWED} repositories can be allowed at once.")

    def _forget(self, repo: str) -> None:
        for key in [key for key in self._snapshots if key[0] == repo]:
            del self._snapshots[key]

    def _load(self) -> dict[str, Source]:
        try:
            stored = json.loads(self._store.read_text(encoding="utf-8"))["sources"]
            items = [
                Source(repo_name(item["id"]), *(item[key] is True for key in ("private", "allowed", "added")))
                for item in stored
            ]
        except FileNotFoundError:
            return {}
        except OSError:
            logger.exception("The list of allowed repositories could not be read; nothing is allowed.")
            return {}
        except (ValueError, KeyError, TypeError, RecursionError, PluginError):
            quarantine_corrupt_store(self._store)
            return {}
        return {item.id.lower(): item for item in items}

    def _save(self) -> None:
        self._store.parent.mkdir(parents=True, exist_ok=True)
        sources = [
            {"id": item.id, "private": item.private, "allowed": item.allowed, "added": item.added}
            for item in self._sources.values()
        ]
        atomic_write_text(self._store, json.dumps({"sources": sources}, ensure_ascii=False, indent=2))

    # What the model may do

    def tools(self, result_tokens: Callable[[], int]) -> list[PluginTool]:
        with self._lock:
            allowed = sorted(item.id for item in self._sources.values() if item.allowed)
        if not allowed:
            return []
        repo = {"type": "string", "enum": allowed}
        text = {"type": "string"}
        kept = "Read-only. "
        return [
            PluginTool(
                "read",
                "read a repository",
                kept + "Read the code and documents of a GitHub repository. With only repo: what the project is, its "
                "files and its classes. With question: the parts of the code about it; write names and English "
                "words that the code would use. With path: that file or folder.",
                {"repo": repo, "question": text, "path": text, "ref": {**text, "description": "branch or commit"}},
                lambda **arguments: self._read(result_tokens(), **arguments),
                required=("repo",),
            ),
            PluginTool(
                "issues",
                "read issues and pull requests",
                kept + "List the issues or pull requests of a GitHub repository, or read one with its comments by number.",
                {
                    "repo": repo,
                    "number": {"type": "integer"},
                    "kind": {"type": "string", "enum": ["issues", "pulls"]},
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                },
                lambda **arguments: self._issues(result_tokens(), **arguments),
                required=("repo",),
            ),
            PluginTool(
                "commits",
                "read the history",
                kept + "List the latest commits of a GitHub repository, or show what one commit changed.",
                {"repo": repo, "commit": text, "path": text, "ref": {**text, "description": "branch"}},
                lambda **arguments: self._commits(result_tokens(), **arguments),
                required=("repo",),
            ),
        ]

    def look_ups(self, message: str, earlier: list[str]) -> list[LookUp]:
        with self._lock:
            allowed = [item.id for item in self._sources.values() if item.allowed]
        repos = _named(message, allowed)
        if not repos and len(allowed) == 1 and _MINE.search(fold(message)):
            repos = allowed
        for before in earlier[:2]:  # "And where is that function?" is still about the same one.
            repos = repos or _named(before, allowed)
        return [_look_up(repo, message) for repo in repos[:2]]

    def _call(self, repo: str, ask: Callable[[str | None], Any], *, public: bool = False) -> Any:
        """Ask GitHub about one repository, with the sign-in when there is one.

        The sign-in may not cover a public repository that the user added by name.
        """
        if not public:
            with self._lock:
                item = self._sources.get(repo.lower())
                if item is None or not item.allowed:
                    raise PluginError("plugin_not_allowed", f"The user has not allowed the repository {repo}.")
                public = item.added
        try:
            token = self._account.token()
        except PluginError:
            if not public:
                raise
            token = None
        try:
            return ask(token)
        except PluginError as exc:
            if token is not None and exc.code == "plugin_signed_out":  # Taken back on GitHub's own page.
                self._account.sign_out(exc.code)
                self._account_changed()
            if token is None or not public or exc.code not in {"plugin_not_found", "plugin_signed_out"}:
                raise
            return ask(None)

    def _pages(self, path: str, key: str, token: str, limit: int = 1_000) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in range(1, limit // 100 + 1):
            items = self._api.get(path, token, per_page=100, page=page)[key]
            found += items
            if len(items) < 100:
                break
        return found

    def _snapshot(self, repo: str, ref: str) -> Snapshot:
        def load(token: str | None) -> Snapshot:
            # Asked each time, so a repository that GitHub no longer shares is not read from memory either.
            commit = self._api.text(
                f"/repos/{repo}/commits/{quote(ref or 'HEAD', safe='')}", token, accept="application/vnd.github.sha"
            ).strip()
            if re.fullmatch(r"[0-9a-f]{40,64}", commit) is None:
                raise PluginError("plugin_failed", "GitHub sent an answer that makes no sense.")
            with self._lock:
                known = self._snapshots.get((repo, commit))
                if known is not None:
                    self._snapshots.move_to_end((repo, commit))
                    return known
            with self._api.open(f"/repos/{repo}/tarball/{commit}", token) as reply:
                return read_archive(reply, repo, commit)

        snapshot = self._call(repo, load)
        with self._lock:
            item = self._sources.get(repo.lower())
            if item is not None and item.allowed:
                self._snapshots[repo, snapshot.commit] = snapshot
                while len(self._snapshots) > 3:
                    self._snapshots.popitem(last=False)
        return snapshot

    def _read(self, room: int, repo: str, question: str = "", path: str = "", ref: str = "") -> str:
        repo = self._known(repo)
        snapshot = self._snapshot(repo, _checked_ref(ref))
        head = f"Repository {repo}{f', {ref}' if ref else ''}, commit {snapshot.commit[:10]}."
        if not snapshot.whole:
            head += " It is too large to read completely, so some files are missing here. Say so to the user."
        room -= estimate_tokens(head) + 60
        folder = path.strip().strip("/").removeprefix("./")
        if folder.strip(".") and question.strip() and not snapshot.find(folder) and not snapshot.tree(folder):
            head += f" It has no file {folder}."  # Perhaps not meant as a file, as in "Node.js".
        elif folder.strip("."):
            return f"{head}\n{self._file(snapshot, path, question, room)}"
        wanted = query(question)
        # Words that the code does not have say nothing, so then the whole project is shown.
        if wanted.asked and not wanted.whole and snapshot.index.scores(wanted.terms):
            names = fit_start(snapshot.tree(limit=60), room // 6)
            left = room - estimate_tokens(names)
            found = snapshot.about(wanted.terms, left)
            return f"{head}\nFiles:\n{names}\n\nThe parts about the question:\n{fit_start(found, left)}"
        parts = [head]
        readme = snapshot.readme()
        if readme:
            parts.append(f"--- File: {readme[0]} ---\n{fit_ends(readme[1], room * 35 // 100)}")
        parts.append(f"Files:\n{fit_start(snapshot.tree(limit=150), room // 5)}")
        setup = "\n".join(f"--- File: {name} ---\n{text}" for name, text in list(snapshot.setup_files().items())[:3])
        parts.append(fit_start(setup, room // 8))
        left = room - sum(estimate_tokens(part) for part in parts[1:])
        parts.append(f"Classes and functions:\n{fit_start(snapshot.outline(), left)}")
        return "\n\n".join(part for part in parts if part.strip())

    @staticmethod
    def _file(snapshot: Snapshot, path: str, question: str, room: int) -> str:
        folder = path.strip().strip("/").removeprefix("./")
        if folder not in snapshot.files and any(name.startswith(folder + "/") for name in snapshot.files):
            return f"Files in {folder}:\n{fit_start(snapshot.tree(folder), room)}"
        found = snapshot.find(path)
        if not found:
            return f"There is no file {path}. The files:\n{fit_start(snapshot.tree(), room // 2)}"
        if len(found) > 1:
            return "Several files have this name. Ask again with one of these paths:\n" + "\n".join(found[:30])
        item = snapshot.files[found[0]]
        if item.text is None:
            return f"{found[0]} is not a text file, or it is too large to read ({item.size} bytes)."
        text = f"--- File: {found[0]} ---\n{item.text}"
        if estimate_tokens(text) <= room:
            return text
        note = "The file is long. These are parts of it:\n"
        return note + fit_start(choose([LongText(text)], query(question or "summary"), room)[0], room)

    def _issues(self, room: int, repo: str, number: int | None = None, kind: str = "issues", state: str = "open") -> str:
        repo = self._known(repo)
        if number is not None:
            return self._issue(room, repo, int(number))
        items = self._call(
            repo,
            lambda token: self._api.get(
                f"/repos/{repo}/{kind}", token, state=state, sort="updated", direction="desc", per_page=100
            ),
        )
        full = len(items) == 100
        if kind == "issues":  # GitHub counts pull requests as issues.
            items = [item for item in items if "pull_request" not in item]
        what = "pull requests" if kind == "pulls" else "issues"
        chosen = "" if state == "all" else f"{state} "
        if not items:
            return f"{repo} has no {chosen}{what}{' among its latest 100 entries' if full else ''}."
        # The titles matter most, so the texts share what the titles leave.
        titles = [_title(item) for item in items]
        head = f"{len(items)}{' or more' if full else ''} {chosen}{what} of {repo}, latest change first:"
        left = room - estimate_tokens(head) - sum(estimate_tokens(title) + 2 for title in titles)
        share = min(150, left // len(items))
        lines = [head]
        for title, item in zip(titles, items):
            body = " ".join(str(item.get("body") or "").split()) if share > 20 else ""
            lines.append(f"- {title}" + (f"\n  {fit_start(body, share)}" if body else ""))
        return fit_start("\n".join(lines), room)

    def _issue(self, room: int, repo: str, number: int) -> str:
        def load(token: str | None) -> tuple[dict, list, list]:
            path = f"/repos/{repo}/issues/{number}"
            issue = self._api.get(path, token)
            comments = self._api.get(f"{path}/comments", token, per_page=100) if issue.get("comments") else []
            files = (
                self._api.get(f"/repos/{repo}/pulls/{number}/files", token, per_page=100)
                if "pull_request" in issue
                else []
            )
            return issue, comments, files

        issue, comments, files = self._call(repo, load)
        kind = "Pull request" if "pull_request" in issue else "Issue"
        text = [f"{kind} of {repo}: {_title(issue)}", fit_ends(str(issue.get("body") or "(no text)"), room // 3)]
        said = "\n".join(f"{_who(item)}, {_day(item.get('created_at'))}: {item.get('body') or ''}" for item in comments)
        if said:
            text.append(f"Comments ({issue.get('comments')}):\n{fit_ends(said, room // 3)}")
        if files:
            text.append(_changes(files, room - sum(estimate_tokens(part) for part in text)))
        return fit_start("\n\n".join(text), room)

    def _commits(self, room: int, repo: str, commit: str = "", path: str = "", ref: str = "") -> str:
        repo = self._known(repo)
        if commit.strip():
            wanted = quote(_checked_ref(commit), safe="")
            item = self._call(repo, lambda token: self._api.get(f"/repos/{repo}/commits/{wanted}", token))
            head = f"Commit {str(item['sha'])[:10]} of {repo}, {_commit_by(item)}\n{item['commit'].get('message') or ''}"
            head = fit_start(head, room // 3)
            return f"{head}\n\n{_changes(item.get('files') or [], room - estimate_tokens(head) - 5)}"
        items = self._call(
            repo,
            lambda token: self._api.get(
                f"/repos/{repo}/commits", token, per_page=40, path=path.strip("/ ") or None, sha=_checked_ref(ref) or None
            ),
        )
        lines = [f"The latest commits of {repo}{f' that changed {path}' if path else ''}, newest first:"]
        for item in items:
            title = str(item["commit"].get("message") or "").partition("\n")[0]
            lines.append(f"- {str(item['sha'])[:10]}, {_commit_by(item)}: {title}")
        return fit_start("\n".join(lines) if items else f"{repo} has no such commits.", room)

    def _known(self, repo: str) -> str:
        """Return the name as GitHub writes it."""
        with self._lock:
            item = self._sources.get(repo.lower())
        if item is None or not item.allowed:
            raise PluginError("plugin_not_allowed", f"The user has not allowed the repository {repo}.")
        return item.id


def _named(text: str, repos: list[str]) -> list[str]:
    """Return the repositories that ``text`` names, with or without their owner."""
    found = []
    for repo in repos:
        name = re.sub(r"\\-|_", "[-_ ]", re.escape(repo.partition("/")[2]))
        # Arabic letters may touch the name, as in "بمستودعshop"; Latin ones make it another word.
        place = re.search(rf"(?<![A-Za-z0-9_.-]){name}(?![A-Za-z0-9_-])", text, re.IGNORECASE)
        whole = re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(repo)}(?![A-Za-z0-9_-])", text, re.IGNORECASE)
        if place or whole:
            found.append((not whole, (whole or place).start(), repo))
    # The same name under two owners: the one written with its owner is meant.
    exact = [item for item in found if not item[0]]
    return [repo for _, _, repo in sorted(exact or found, key=lambda item: item[1])]


def _look_up(repo: str, message: str) -> LookUp:
    text = fold(message)
    if number := _NUMBER.search(text):
        return LookUp("issues", {"repo": repo, "number": int(number[1] or number[2])})
    pulls = _PULLS.search(text)
    if pulls or _ISSUES.search(text):
        state = "closed" if re.search(r"closed|merged|مقفل|مغلق|مسكر|مدموج", text) else "all" if re.search(r"\ball\b|\bكل\b|جميع", text) else "open"
        return LookUp("issues", {"repo": repo, "kind": "pulls" if pulls else "issues", "state": state})
    if _COMMITS.search(text):
        return LookUp("commits", {"repo": repo})
    owner, _, name = repo.partition("/")
    rest = re.sub(rf"(?:https?://)?(?:github\.com/)?(?:{re.escape(owner)}/)?{re.escape(name)}", " ", message, flags=re.IGNORECASE)
    arguments = {"repo": repo, "question": " ".join(_NOISE_WORDS.sub(" ", rest).split())}
    if path := _PATH.search(rest):
        arguments["path"] = path[0]
    return LookUp("read", arguments)


def _checked_ref(ref: str) -> str:
    ref = ref.strip()
    if ref and _REF.fullmatch(ref) is None:
        raise ValueError("ref must be the name of a branch, a tag or a commit.")
    return ref


def _who(item: dict[str, Any]) -> str:
    return str((item.get("user") or {}).get("login") or "someone")


def _day(moment: Any) -> str:
    return str(moment or "")[:10]


def _title(item: dict[str, Any]) -> str:
    labels = ", ".join(str(label.get("name")) for label in item.get("labels") or [] if isinstance(label, dict))
    state = "merged" if (item.get("pull_request") or item).get("merged_at") else item.get("state")
    details = [str(state), f"by {_who(item)}", f"updated {_day(item.get('updated_at'))}"]
    if labels:
        details.append(f"labels: {labels}")
    if item.get("comments"):
        details.append(f"{item['comments']} comments")
    return f"#{item.get('number')} {item.get('title')} ({'; '.join(details)})"


def _commit_by(item: dict[str, Any]) -> str:
    author = item["commit"].get("author") or {}
    return f"{_day(author.get('date'))} by {author.get('name') or _who({'user': item.get('author')})}"


def _changes(files: list[dict[str, Any]], room: int) -> str:
    """Name every changed file, and show as much of the changes as fits."""
    names = "\n".join(
        f"- {item.get('filename')} ({item.get('status')}, +{item.get('additions', 0)} -{item.get('deletions', 0)})"
        for item in files
    )
    names = fit_start(names, room // 2)
    left = room - estimate_tokens(names) - 20
    patches = "\n".join(f"--- File: {item['filename']} ---\n{item['patch']}" for item in files if item.get("patch"))
    return f"Changed files:\n{names}\n\nChanges:\n{fit_start(patches, left)}"

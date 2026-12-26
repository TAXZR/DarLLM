"""Looks on Hugging Face for models that the built-in engine can run and the device can hold.

No account is needed. The specs of the device are never sent: what suits it is worked
out here. Nothing that is found was tested by us, unlike the built-in list.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from http.client import HTTPException
from itertools import chain, zip_longest
from pathlib import Path
from typing import Any

from app.core.config import get_config
from app.core.errors import NoConnection
from app.core.model_system.catalog import GB, CatalogFile, CatalogModel
from app.core.model_system.gguf import InvalidGGUF, read_values
from app.core.model_system.gguf_library import SHARD

logger = logging.getLogger(__name__)

SITE = "https://huggingface.co"
_TIMEOUT = 15
_MAX_REPLY = 30_000_000
_HEADER = 512 * 1024  # The start of a model file: what it is, before its vocabulary.
_SHOWN = 12
_LOOK_AT = 24  # Each one costs two or three small requests.
_AT_ONCE = 8

_CHAT = {"text-generation", "image-text-to-text", "any-to-any"}
# From the best balance of size and quality to the ones that will do.
_QUANTS = ("Q4_K_M", "Q4_K_XL", "Q4_K_L", "Q4_K_S", "Q4_0", "IQ4_XS", "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0")
_QUANT = re.compile(rf"(?:^|[-_.])(?:UD-)?({'|'.join(_QUANTS)})(?=$|[-_.])", re.IGNORECASE)
_HELPER = re.compile(r"mmproj|mtp|dflash|eagle|draft|imatrix|lora|embed|vocab|ngram|controlvector", re.IGNORECASE)
# Copies whose limits were taken out. They are found by name, but not suggested.
_UNLOCKED = re.compile(r"uncensored|abliterat|heretic|obliterat|unbound|unfiltered|refusal|nsfw", re.IGNORECASE)
_LICENSES = {"apache-2.0": "Apache 2.0", "mit": "MIT", "other": "خاصة"}


def to_catalog(models: list[CatalogModel]) -> str:
    """Write models the way parse_catalog reads them."""
    return json.dumps({"version": 1, "models": [asdict(model) for model in models]}, ensure_ascii=False)


def _short(name: str) -> str:
    """Return a name that is the same for every copy of a model."""
    name = re.sub(r"[-_.]?(gguf|it|instruct|qat.*|q\d.*)$", "", name.rpartition("/")[2].lower())
    return re.sub(r"[^a-z0-9]", "", re.sub(r"[-_.](it|instruct|qat.*|gguf)$", "", name))


def _bases(repo: dict) -> list[str]:
    base = (repo.get("cardData") or {}).get("base_model") or []
    return [item for item in ([base] if isinstance(base, str) else base) if isinstance(item, str)]


def choose_files(names: Iterable[str]) -> list[str]:
    """Pick the files of one good version of the model: a single file, or every part in order."""
    versions: dict[str, dict[str, list[str]]] = {}
    for name in names:
        stem, dot, kind = name.rpartition(".")
        if kind.lower() != "gguf" or _HELPER.search(name):
            continue
        whole = SHARD.sub("", stem)
        quant = _QUANT.search(whole.rpartition("/")[2])
        if quant:
            versions.setdefault(quant[1].upper(), {}).setdefault(whole, []).append(name)
    for quant in _QUANTS:
        for _, files in sorted(versions.get(quant, {}).items(), key=lambda item: (len(item[0]), item[0])):
            files.sort()
            shard = SHARD.search(files[0].rpartition(".")[0])
            if len(files) == (int(shard[2]) if shard else 1):
                return files
    return []


def choose_projector(names: Iterable[str]) -> str | None:
    found = [name for name in names if "mmproj" in name.lower() and name.lower().endswith(".gguf")]
    order = ("F16", "BF16", "Q8_0")

    def rank(name: str) -> tuple:
        stem = re.split(r"[-_.]", name.upper().replace("Q8_0", "Q80"))
        return next((i for i, kind in enumerate(order) if kind.replace("_", "") in stem), len(order)), len(name), name

    return min(found, key=rank, default=None)


def needs(info: dict[str, Any], size: int, files: int, context: int) -> tuple[int, int] | None:
    """Work out the memory that a model takes, and the weights that one word needs, from its header.

    ``size`` is the model alone and ``files`` includes its projector. This is an
    estimate: for the built-in list it is close to what was measured.
    """
    kind = info.get("general.architecture")

    def value(name: str, default: Any = 0) -> Any:
        return info.get(f"{kind}.{name}", default)

    def by_layer(name: str, default: Any) -> list:
        found = value(name, default)
        return found if isinstance(found, list) and len(found) == layers else [found if not isinstance(found, list) else default] * layers

    layers, width, heads = value("block_count"), value("embedding_length"), value("attention.head_count")
    heads = max(heads, default=0) if isinstance(heads, list) else heads
    if not all(isinstance(item, int) and 0 < item < 10**6 for item in (layers, width, heads)) or layers > 1000:
        return None
    # What the model remembers of the conversation: two numbers of two bytes for each of these.
    context = min(context, value("context_length") or context)
    window = value("attention.sliding_window") or context
    every = value("full_attention_interval") or 1
    remembered = 0
    slides = by_layer("attention.sliding_window_pattern", False)
    recurrent = by_layer("attention.recurrent_layers", False)
    for layer, own in enumerate(by_layer("attention.head_count_kv", heads)):
        if recurrent[layer] or (layer + 1) % every:
            continue
        end = "_swa" if slides[layer] else ""
        length = sum(
            value(f"attention.{part}_length{end}") or value(f"attention.{part}_length") or width // heads
            for part in ("key", "value")
        )
        remembered += 2 * own * length * (min(context, window + 1024) if slides[layer] else context)
    memory = files + remembered + int(0.7 * GB)

    # In a mixture of experts, one word only goes through a few of them. And in big
    # lookup tables, one word only reads its own rows.
    experts, used = value("expert_count"), value("expert_used_count")
    in_experts = 0
    if experts and used:
        dense = value("leading_dense_block_count")
        in_experts = 3 * width * value("expert_feed_forward_length") * experts * max(0, layers - dense)
    in_tables = value("embedding_length_per_layer_input") * sum(value("ple.head_vocab_sizes", None) or [])
    total = max(info.get("parameters") or 0, int((in_experts + in_tables) * 1.03), 1)
    idle = in_tables + (in_experts * (1 - min(1, used / experts)) if in_experts else 0)
    return memory, max(1, int(size * (1 - idle / total)))


class ModelSearch:
    def __init__(self, engine: Path) -> None:
        self.engine = Path(engine)
        self.site = SITE
        self._library: bytes | None = None

    def find(
        self, text: str, known: list[CatalogModel], suits: Callable[[CatalogModel], object], room: int | None = None
    ) -> list[CatalogModel]:
        """Return the models to show. Those in ``known``, and those that do not suit, are left out.

        ``room`` is the most memory that the device can give, so hopeless ones cost no request.
        """
        orders = ["downloads"] if text else ["trendingScore", "downloads"]
        with ThreadPoolExecutor(_AT_ONCE, thread_name_prefix="darllm-search") as pool:
            replies = list(pool.map(lambda order: self._repos(text, order), orders))
            mixed = [repo for repo in chain.from_iterable(zip_longest(*replies)) if repo]
            chosen = self._worth_a_look(mixed, bool(text), {_short(model.name) for model in known}, room)
            found = list(pool.map(self._describe, chosen))
        models = [model for model in found if model]
        if chosen and not models and all(item is False for item in found):
            raise NoConnection("The site did not say anything about its models.")
        return [model for model in models if suits(model)][:_SHOWN]

    # The site

    def _open(self, url: str, limit: int, headers: dict[str, str] | None = None) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": "DarLLM", **(headers or {})})
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            return response.read(limit)

    def _repos(self, text: str, order: str) -> list[dict]:
        wanted = ("gguf", "siblings", "cardData", "gated", "pipeline_tag", "downloads")
        query = [("filter", "gguf"), ("sort", order), ("limit", "100"), *(("expand[]", name) for name in wanted)]
        if text:
            query.append(("search", text))
        try:
            reply = json.loads(self._open(f"{self.site}/api/models?{urllib.parse.urlencode(query)}", _MAX_REPLY))
        except (OSError, HTTPException, ValueError) as exc:
            raise NoConnection(f"The search did not work: {exc}") from exc
        if not isinstance(reply, list):
            raise NoConnection("The site answered with something else than a list.")
        return [repo for repo in reply if isinstance(repo, dict) and isinstance(repo.get("id"), str)]

    def _worth_a_look(self, repos: list[dict], by_name: bool, seen: set[str], room: int | None) -> list[dict]:
        """Drop what the engine cannot run, and further copies of the same model, before asking for more."""
        chosen, ids = [], set()
        for repo in repos:
            gguf = repo.get("gguf") or {}
            names = [str(file.get("rfilename")) for file in repo.get("siblings") or []]
            if (
                repo["id"] in ids
                or repo.get("gated")
                or repo.get("pipeline_tag") not in {*_CHAT, None}
                or not gguf.get("chat_template")
                or not self._can_run(str(gguf.get("architecture") or ""))
                or not choose_files(names)
                # Our smallest versions keep more than half a byte for each number of the model.
                or (room and int(gguf.get("total") or 0) // 2 > room)
            ):
                continue
            if not by_name:
                same = {_short(name) for name in (*_bases(repo), repo["id"])}
                if same & seen or _UNLOCKED.search(repo["id"]):
                    continue
                seen = seen | same
            ids.add(repo["id"])
            chosen.append(repo)
        return chosen[:_LOOK_AT]

    def _can_run(self, architecture: str) -> bool:
        """The library of the engine holds the name of every kind of model it knows."""
        if self._library is None:
            for name in ("llama.dll", "libllama.so"):
                path = self.engine.parent / name
                if path.is_file():
                    self._library = path.read_bytes()
                    break
            else:
                self._library = b""
                logger.warning("The engine's library is missing, so models are not checked against it.")
        return bool(architecture) and (not self._library or f"{architecture}\0".encode() in self._library)

    def _describe(self, repo: dict) -> CatalogModel | None | bool:
        """Return the model, None when it cannot be offered, or False when the site did not answer."""
        address = f"{self.site}/api/models/{urllib.parse.quote(repo['id'])}?blobs=true"
        try:
            detail = json.loads(self._open(address, _MAX_REPLY))
            files = {file["rfilename"]: file for file in detail["siblings"] if file.get("lfs")}
            parts = [self._file(repo["id"], detail["sha"], files[name]) for name in choose_files(files)]
            if not parts:
                return None
            eye = choose_projector(files)
            projector = self._file(repo["id"], detail["sha"], files[eye]) if eye else None
            info = self._header(parts[0])
        except (OSError, HTTPException) as exc:
            logger.info("%s could not be looked at: %s", repo["id"], exc)
            return False
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.info("%s is described in an unknown way: %r", repo["id"], exc)
            return None
        try:
            info["parameters"] = int((repo.get("gguf") or {}).get("total") or 0)
            size = sum(part.size for part in parts)
            found = needs(info, size, size + (projector.size if projector else 0), get_config().model_context_window)
        except (ValueError, TypeError, ArithmeticError) as exc:
            logger.info("The header of %s is unusual: %r", repo["id"], exc)
            return None
        if not found:
            return None
        owner, _, name = repo["id"].rpartition("/")
        name = re.sub(r"[-_.]gguf$", "", name, flags=re.IGNORECASE)
        license_id = str((repo.get("cardData") or {}).get("license") or "")
        return CatalogModel(
            id=_folder_name(repo["id"]),
            name=re.sub(r"[^A-Za-z0-9 ._-]", "-", name)[:64].strip(" .-_") or "model",
            maker=(owner or repo["id"])[:100],
            about=repo["id"][:500],
            license=_LICENSES.get(license_id, license_id)[:100] or "غير مذكورة",
            license_url=f"https://huggingface.co/{urllib.parse.quote(repo['id'])}",
            memory=found[0],
            active=found[1],
            model=parts[0],
            projector=projector,
            more=tuple(parts[1:]),
        )

    def _file(self, repo_id: str, commit: str, file: dict) -> CatalogFile:
        if not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(r"[0-9a-f]{64}", file["lfs"]["sha256"]):
            raise ValueError("no fixed version")
        size = file["size"]
        if type(size) is not int or size <= 0:
            raise ValueError("no size")
        path = f"{urllib.parse.quote(repo_id)}/resolve/{commit}/{urllib.parse.quote(file['rfilename'])}"
        return CatalogFile(f"{self.site}/{path}", size, file["lfs"]["sha256"])

    def _header(self, file: CatalogFile) -> dict[str, Any]:
        start = self._open(file.url, _HEADER, {"Range": f"bytes=0-{_HEADER - 1}"})
        info: dict[str, Any] = {}
        try:
            for key, value in read_values(io.BytesIO(start), file.size):
                info[key] = value
        except InvalidGGUF:
            pass  # Only the start is here, so it ends in the middle of something.
        return info


def _folder_name(repo_id: str) -> str:
    """Return an id that is safe as a folder name and belongs to this one repository."""
    plain = re.sub(r"[^a-z0-9]+", "-", repo_id.lower()).strip("-")[:50].strip("-")
    return f"{plain or 'model'}-{hashlib.sha256(repo_id.encode()).hexdigest()[:8]}"

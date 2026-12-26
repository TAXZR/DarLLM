from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DelegationRequest:
    kind: str
    target: str
    arguments: dict[str, Any]
    reason: str = ""


class DelegationProtocol:
    """Structured delegation protocol with legacy XML compatibility."""

    _XML = re.compile(r"<darllm-delegate>(.*?)</darllm-delegate>", re.DOTALL)
    _FIELDS = frozenset("kind type target arguments reason skill_id model_id capability task plan steps metadata goal".split())
    _KINDS = {"tool", "skill", "agent", "specialist"}
    _FENCE = re.compile(r"```[ \t]*(?:json)?[ \t]*\r?\n?\s*(?=\{)", re.IGNORECASE)
    _FENCE_PREFIX = re.compile(r"`{1,2}|```[ \t]*(?:j|js|jso|json)?\s*", re.IGNORECASE)
    MAX_ENVELOPE = 65536

    @staticmethod
    def _unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate delegation field")
            result[key] = value
        return result

    @classmethod
    def _can_be_directive(cls, prefix: str) -> bool:
        raw = prefix.lstrip()
        if not raw or "<darllm-delegate>".startswith(raw) or raw.startswith("<darllm-delegate>"):
            return True
        if not raw.startswith("{"):
            return False
        decoder = json.JSONDecoder()
        rest = raw[1:].lstrip()
        try:
            while rest:
                key, end = decoder.raw_decode(rest)
                if not isinstance(key, str) or key not in cls._FIELDS:
                    return False
                rest = rest[end:].lstrip()
                if not rest.startswith(":"):
                    break
                value, end = decoder.raw_decode(rest[1:].lstrip())
                if key in {"kind", "type"} and isinstance(value, str) and value.strip().lower() not in cls._KINDS:
                    return False
                # Recompute relative to the value, whose leading whitespace was stripped.
                rest = rest[1:].lstrip()[end:].lstrip()
                if not rest.startswith(","):
                    break
                rest = rest[1:].lstrip()
        except (ValueError, RecursionError):
            pass
        return True

    @classmethod
    def _classify_parts(cls, chunks):
        """Release ordinary text once it cannot satisfy the top-level envelope grammar."""
        pending = ""
        inspect_at = 0
        visible = False
        for piece in chunks:
            chunk = str(piece)
            if not chunk:
                continue
            if visible:
                yield "visible", chunk
                continue
            remaining = cls.MAX_ENVELOPE - len(pending)
            pending += chunk[:remaining]
            if len(pending) >= inspect_at:
                visible = not cls._can_be_directive(pending)
                inspect_at = min(cls.MAX_ENVELOPE, max(len(pending) * 2, 1))
            if visible:
                yield "visible", pending + chunk[remaining:]
                pending = ""
            elif len(chunk) > remaining:
                raise ValueError("Possible delegation envelope exceeds its size limit.")
        if pending.strip():
            yield "directive", pending

    @classmethod
    def stream_parts(cls, chunks):
        pending = ""
        hidden = False
        for mode, text in cls._classify_parts(chunks):
            if mode == "directive":
                yield mode, text
                return
            pending += text
            while pending:
                marker = "</darllm-delegate>" if hidden else "<darllm-delegate"
                before, found, after = pending.partition(marker)
                if found:
                    if before and not hidden:
                        yield "visible", before
                    pending = after
                    hidden = not hidden
                    continue
                keep = next((n for n in range(min(len(marker)-1, len(pending)), 0, -1)
                             if pending.endswith(marker[:n])), 0)
                cut = len(pending) - keep
                if cut and not hidden:
                    yield "visible", pending[:cut]
                pending = pending[cut:]
                break
        if pending and not hidden:
            yield "visible", pending

    @staticmethod
    def _envelope_start(text: str, line_is_blank: bool) -> int:
        """Return where a line opens a code fence or a JSON object, or -1."""
        position = 0
        while True:
            line, newline, _ = text[position:].partition("\n")
            if line_is_blank:
                body = line.lstrip(" \t")
                if body.startswith(("{", "```")) or (not newline and body in {"`", "``"}):
                    return position + len(line) - len(body)
            if not newline:
                return -1
            position += len(line) + 1
            line_is_blank = True

    @classmethod
    def _may_be_fenced_envelope(cls, held: str) -> bool:
        if len(held) > cls.MAX_ENVELOPE:
            return False
        if cls._FENCE_PREFIX.fullmatch(held):
            return True
        opening = cls._FENCE.match(held)
        body = held[opening.end():] if opening else held
        if not body.startswith("{"):
            return False
        inner = body[1:].lstrip()
        return (not inner or inner.startswith('"')) and cls._can_be_directive(body)

    @classmethod
    def unfence(cls, text: str) -> str:
        """Remove the Markdown code fence that some models put around the envelope."""
        body = str(text or "").strip()
        opening = cls._FENCE.match(body)
        if opening is None:
            return body
        return body[opening.end():].removesuffix("```").strip()

    @classmethod
    def split_trailing(cls, parts):
        """Separate an envelope that ends a message from the prose before it.

        Models often introduce a delegation with a sentence or a code fence. Only
        a complete envelope with nothing after it counts, so JSON that is quoted
        inside an answer stays visible. Yields ("trailing", original text).
        """
        pending = ""
        holding = False
        line_is_blank = True
        for mode, text in parts:
            if mode != "visible":
                if pending:
                    yield "visible", pending
                    pending = ""
                yield mode, text
                continue
            pending += text
            released = ""
            while pending:
                if holding:
                    if cls._may_be_fenced_envelope(pending):
                        break
                    holding = False
                    size = 3 if pending.startswith("```") else 1
                    released, pending = released + pending[:size], pending[size:]
                    line_is_blank = False
                    continue
                start = cls._envelope_start(pending, line_is_blank)
                holding = start >= 0
                before = pending[:start] if holding else pending
                pending = pending[start:] if holding else ""
                released += before
                last_line = before.rpartition("\n")[2]
                line_is_blank = not last_line.strip() and (line_is_blank or "\n" in before)
            if released:
                yield "visible", released
        if pending:
            complete = cls.parse(cls.unfence(pending)) is not None
            yield ("trailing" if complete else "visible"), pending

    @classmethod
    def parse(cls, text: str) -> DelegationRequest | None:
        raw = str(text or "").strip()
        if len(raw) > cls.MAX_ENVELOPE:
            return None
        payload: Any = None
        if raw.startswith("{") and raw.endswith("}"):
            # Models sometimes drop closing braces after a nested plan. Only "}" is
            # added, so a reply that was cut off inside its steps list stays invalid.
            for closing in ("", "}", "}}"):
                try:
                    payload = json.loads(raw + closing, object_pairs_hook=cls._unique_fields)
                    break
                except (ValueError, RecursionError):
                    payload = None
        if payload is None:
            match = cls._XML.fullmatch(raw)
            if not match:
                return None
            try:
                payload = json.loads(match.group(1).strip(), object_pairs_hook=cls._unique_fields)
            except (ValueError, RecursionError):
                return None
        if not isinstance(payload, dict) or not payload.keys() <= cls._FIELDS:
            return None
        if any(str(payload[k]).strip().lower() not in cls._KINDS for k in ("kind", "type") if k in payload):
            return None
        kind = str(payload.get("kind") or payload.get("type") or "").strip().lower()
        target = str(payload.get("target") or payload.get("skill_id") or "").strip()
        if kind == "specialist" and not target:
            target = str(payload.get("capability") or "").strip().lower()
        if kind == "agent" and not target:
            target = "plan"
        if kind not in {"skill", "specialist", "tool", "agent"} or not target:
            return None
        raw_args = payload.get("arguments")
        if kind == "agent":
            if "plan" in payload:
                raw_args = payload["plan"]
            elif raw_args is None and isinstance(payload.get("steps"), list):
                raw_args = {
                    key: payload[key]
                    for key in ("goal", "steps", "metadata")
                    if key in payload
                }
        if raw_args is None:
            raw_args = payload.get("task") if kind == "specialist" else {}
        if kind in {"tool", "agent"} and not isinstance(raw_args, dict):
            return None
        if kind == "specialist":
            if isinstance(raw_args, dict):
                arguments = dict(raw_args)
            else:
                arguments = {"task": str(raw_args or "").strip()}
            if payload.get("model_id"):
                arguments["model_id"] = str(payload["model_id"])
            if payload.get("capability"):
                arguments["capability"] = str(payload["capability"]).strip().lower()
        elif isinstance(raw_args, dict):
            arguments = dict(raw_args)
        else:
            return None
        return DelegationRequest(
            kind=kind,
            target=target,
            arguments=arguments,
            reason=str(payload.get("reason") or "").strip(),
        )

    @classmethod
    def render_contract(cls) -> str:
        return (
            "Output exactly one JSON object when delegating. No XML, markdown, or user-facing text. "
            "Schema: {\"kind\":\"skill|tool|specialist|agent\",\"target\":\"registered-id-or-capability\","
            "\"arguments\":{...},\"reason\":\"optional\"}. "
            "For specialists, arguments may contain task and optional model_id. "
            "For an Agent, target must be \"plan\" and arguments itself is the plan object "
            "with goal and a non-empty steps array. Each step has id, action, target, arguments, "
            "and depends_on when it references a prior step result. "
            "A result reference uses \"$step:STEP_ID.result\" and may select JSON data with "
            "safe .field or [0] selectors, such as \"$step:search.result[0].path\". "
            "After an ordinary delegation result, answer the user directly. Replan after an Agent failure "
            "only when the application explicitly allows it in the supplied context."
        )

    @classmethod
    def clean(cls, text: str) -> str:
        cleaned = cls._XML.sub("", str(text or "")).split("<darllm-delegate", 1)[0]
        raw = cleaned.strip()
        if raw.startswith("{"):
            if len(raw) > cls.MAX_ENVELOPE:
                return "" if cls._can_be_directive(raw[:cls.MAX_ENVELOPE]) else raw
            try:
                payload = json.loads(raw)
                if (isinstance(payload, dict) and payload.keys() <= cls._FIELDS
                        and str(payload.get("kind") or payload.get("type")).lower() in cls._KINDS):
                    return ""
            except (ValueError, RecursionError):
                if cls._can_be_directive(raw):
                    return ""
        if raw and "<darllm-delegate>".startswith(raw):
            return ""
        return cleaned.strip()

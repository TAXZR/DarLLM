"""Hold the plugins and keep their tools in the catalog that the model sees."""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import asdict
from typing import Any

from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.plugins.base import Plugin, PluginTool


class PluginManager:
    # Those that name a source, then those that do not.
    SOURCE_ACTIONS = frozenset({"allow", "block", "add", "remove"})
    ACTIONS = SOURCE_ACTIONS | {"sign_in", "sign_out", "refresh"}

    def __init__(
        self, plugins: Iterable[Plugin], catalog: CapabilityCatalog, result_tokens: Callable[[], int]
    ) -> None:
        self._plugins = {plugin.id: plugin for plugin in plugins}
        self._catalog = catalog
        self._result_tokens = result_tokens
        self._lock = threading.Lock()
        for plugin in self._plugins.values():
            plugin.changed = self.sync
        self.sync()

    def status(self) -> list[dict[str, Any]]:
        return [asdict(plugin.status()) for plugin in self._plugins.values()]

    def act(self, plugin_id: str, action: str, source: str = "") -> None:
        plugin = self._plugins[plugin_id]
        if action not in self.ACTIONS:
            raise ValueError(f"Unknown plugin action: {action}")
        if action in {"allow", "block"}:
            plugin.allow(source, action == "allow")
        elif action in self.SOURCE_ACTIONS:
            getattr(plugin, action)(source)
        else:
            getattr(plugin, action)()

    def look_ups(self, message: str, earlier: list[str]) -> list[dict[str, Any]]:
        """Return the calls to make before the model answers, in the form in which it makes them."""
        calls = []
        for plugin in self._plugins.values():
            for wanted in plugin.look_ups(message, earlier):
                target = f"{plugin.id}:{wanted.tool}"
                spec = self._catalog.maybe_get(target)
                # Only the user's own approval may start anything else.
                if spec is not None and spec.permission == "safe":
                    calls.append({"kind": "tool", "target": target, "arguments": dict(wanted.arguments)})
        return calls

    def sync(self) -> None:
        """Offer the model exactly the tools that the plugins have now."""
        with self._lock:
            offered = {}
            for plugin in self._plugins.values():
                for tool in plugin.tools(self._result_tokens):
                    spec = _spec(plugin, tool)
                    offered[spec.id] = (spec, tool.run)
            for spec in self._catalog.by_kind("tool"):
                if spec.metadata.get("plugin") and spec.id not in offered:
                    self._catalog.remove(spec.id)
            for spec, run in offered.values():
                self._catalog.replace(spec, _executor(run))

    def close(self) -> None:
        for plugin in self._plugins.values():
            plugin.close()


def _spec(plugin: Plugin, tool: PluginTool) -> CapabilitySpec:
    return CapabilitySpec(
        id=f"{plugin.id}:{tool.name}",
        kind="tool",
        name=f"{plugin.name}: {tool.title}",
        description=tool.description,
        input_schema={
            "type": "object",
            "required": list(tool.required),
            "properties": tool.parameters,
            "additionalProperties": False,
        },
        output_schema={"type": "string"},
        permission=tool.permission,
        metadata={"plugin": plugin.id},
    )


def _executor(run: Callable[..., str]) -> Callable[..., str]:
    def execute(__capability_confirmed: bool = False, **arguments: Any) -> str:
        return run(**arguments)

    return execute

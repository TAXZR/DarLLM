import base64
import logging
import shutil
import threading
from pathlib import Path
from typing import Iterator

from app.core.about_model import about
from app.core.brain import MainAI
from app.core.config import get_config
from app.core.capabilities.catalog import CapabilityCatalog
from app.core.delegation import DelegationHub
from app.core import mind_map, own_name, repeats
from app.core.errors import ModelBusy, NoChatModel
from app.core.model_manager import ModelManager
from app.core.models import AIRequest, AIResponse
from app.core.prompt_manager import PromptManager
from app.core.router import AIRouter
from app.core.runtime_policy import ModelPolicy, model_can_fulfill
from app.core.conversations import ConversationManager
from app.core.image_manager import ImageManager
from app.core.file_manager import FileManager
from app.core.attachment_text import fit_files, read_files, with_files
from app.core.file_answers import FileAnswers
from app.core.file_reader import FileReader
from app.core.file_types import IMAGE_EXTENSIONS, RECORDINGS, UnreadableFile
from app.core.passages import is_polite, query
from app.core.file_search import FileSearchEngine
from app.core.confirmation import ConfirmationBroker, ConfirmationRequired
from app.core.path_policy import PathPolicy
from app.core.token_budget import estimate_tokens, fit_ends
from app.core.search_words import search_words
from app.core.turn import Turn, TurnStopped
from app.core.agent_service import AgentService
from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_mode import BrainAgentMode
from app.core.memory import MemoryManager
from app.core.automation import AutomationManager
from app.core.automation_scheduler import AutomationScheduler
from app.core.model_offers import ModelOffers
from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.core.model_system.onnx_runtime import OnnxRuntime
from app.core.model_system.gguf_library import ModelFolder, PackageStore
from app.edit.service import FileTools
from app.edit.steps import kind
from app.edit.video import Tool
from app.media import draw
from app.media.listen import Listener
from app.media.speak import speak
from app.media.store import MediaModels
from app.plugins.github.plugin import GitHubPlugin
from app.plugins.manager import PluginManager
from app.providers.llama_cpp import LlamaCppPackages, LlamaCppProvider, built_in_sources
from app.providers.llama_placement import Placement
from app.providers.llama_server import LlamaServer
from app.providers.local_runtime import LocalRuntimeProvider
from app.reader.client import ask
from app.reader.pdf_files import PdfFiles
from app.services.resource_monitor import ResourceMonitor
from app.services.service_manager import ServiceManager
from app.skills.registry import SkillRegistry
from app.web.search import Found, WebSearch
from app.web.settings import WebSettings


logger = logging.getLogger(__name__)

# The sentences that introduce attached files in a message.
PROMPT_WORDING_TOKENS = 500
# How many messages later "what color is it?" still means the picture. Each time costs the model a new look.
PICTURE_REACH = 3
# How to look for something in the files of a project.
SOURCE_LANGUAGE = "English, in program code: names of functions, classes and settings"

class Orchestrator:
    def __init__(
        self,
        base_dir: Path,
        *,
        data_dir: Path | None = None,
        agent_max_attempts: int | None = None,
    ) -> None:
        config = get_config()
        self.base_dir = Path(base_dir).resolve()
        self.data_dir = Path(data_dir or self.base_dir).resolve()
        if agent_max_attempts is None:
            agent_max_attempts = config.max_agent_attempts
        self.model_manager = ModelManager(self.data_dir)
        self.service_manager = ServiceManager()
        self.resource_monitor = ResourceMonitor()
        self.skill_registry = SkillRegistry(self.base_dir, data_dir=self.data_dir)
        self.conversations = ConversationManager(self.data_dir)
        self.session_id = self.conversations.current_id()
        self.image_manager = ImageManager(self.data_dir)
        self.file_manager = FileManager(self.data_dir)
        self.path_policy = PathPolicy(self.data_dir)
        self.pdf_engine = PdfFiles(self.data_dir)
        self.media = MediaModels(
            config.media_dir(self.base_dir), config.downloaded_engines(self.base_dir), self.data_dir
        )
        self.file_reader = FileReader(
            self.data_dir, config.tesseract(self.base_dir), Listener(self.media)
        )
        self.file_tools = FileTools(
            self.path_policy.workspace / "attachments", Tool(self.media.engines_dir, self.media.engines["editing"])
        )
        self.file_search = FileSearchEngine(self.pdf_engine, base_dir=self.data_dir)
        self.file_search.path_policy = self.path_policy
        self.confirmation = ConfirmationBroker()
        self.memory = MemoryManager(self.data_dir)
        self.automation = AutomationManager(self.data_dir)
        self.automation_scheduler = AutomationScheduler(self.automation, self._run_automation)
        self.prompt_manager = PromptManager(self.data_dir)
        self.capabilities = CapabilityCatalog()
        self.router = AIRouter(self.model_manager, self.prompt_manager)
        self._register_core_capabilities()
        self.local_runtime = LocalRuntimeProvider()
        self.file_answers = FileAnswers(self)
        self._discovery_lock = threading.Lock()
        self._discovery_pending = False
        self.onnx_runtime = OnnxRuntime(self.model_manager.package_manager)
        self.models_dir = config.models_dir(self.base_dir)
        self.llama_server = LlamaServer(
            config.llama_server(self.base_dir),
            idle_seconds=config.engine_idle_seconds,
            start_timeout=config.engine_start_timeout,
            cache_mb=config.engine_cache_mb,
        )
        self.built_in_engine = LlamaCppProvider(self.llama_server, built_in_sources(self.models_dir))
        self.model_offers = ModelOffers(
            self.models_dir, self.llama_server.executable, self.data_dir, self.refresh_models
        )
        packages = self.model_manager.package_manager
        # Imported models need Ollama only where the built-in engine is missing.
        self.package_local_runtime = (
            LlamaCppPackages(self.llama_server, PackageStore(packages))
            if self.llama_server.installed
            else PackageLocalRuntime(packages, self.local_runtime)
        )
        self.model_manager.package_manager.set_runtime_remover(self.package_local_runtime.remove_runtime)
        self.model_manager.package_manager.set_runtime_validator(self.package_local_runtime.validate_package)
        self.plugins = PluginManager(
            [GitHubPlugin(self.data_dir, config.github_client_id, config.github_app_slug)],
            self.capabilities,
            self._tool_result_tokens,
        )
        self.web_settings = WebSettings(self.data_dir)
        self.web = WebSearch(key=self.web_settings.key)
        self.delegation = DelegationHub(
            self.model_manager,
            self.run_skill,
            self.search_skills,
            self.list_skills,
            self.prompt_manager,
            self.capabilities,
        )
        self.agent_service = AgentService(
            max_steps=config.max_agent_steps,
            max_attempts=agent_max_attempts,
            max_step_seconds=config.agent_step_timeout,
        )
        self.agent_service.configure_checkpoints(self.data_dir)
        self.agent_boundary = BrainAgentBoundary(
            self.agent_service,
            {
                "skill": self._agent_skill,
                "specialist": self._agent_specialist,
                "tool": self._agent_tool,
            },
            validate_plan=self._validate_agent_plan,
        )
        self.agent_mode = BrainAgentMode(self.agent_boundary)
        self.brain = MainAI(
            self.model_manager,
            self.router,
            self.delegation,
            self.prompt_manager,
            confirmation_broker=self.confirmation,
            agent_mode=self.agent_mode,
        )

    def _tool_result_tokens(self) -> int:
        window = self.model_manager.context_window(self.brain.resolve_main_model())
        return get_config().tool_result_tokens(window)

    def _register_core_capabilities(self) -> None:
        """Register deterministic local data capabilities in the unified catalog."""
        from app.core.capabilities.catalog import CapabilitySpec

        specs = [
            CapabilitySpec(
                id="file:inspect",
                kind="tool",
                name="File Inspector",
                description="Inspect a local file and return basic metadata.",
                input_schema={"type":"object","required":["path"],"properties":{"path":{"type":"string"}}},
                output_schema={"type":"object"},
                permission="safe",
                metadata={"domain":"files"},
            ),
            CapabilitySpec(
                id="file:ingest",
                kind="tool",
                name="File Ingest",
                description="Copy a local file into DarLLM's managed workspace.",
                input_schema={"type":"object","required":["path"],"properties":{"path":{"type":"string"}}},
                output_schema={"type":"object"},
                permission="confirm",
                metadata={"domain":"files"},
            ),
            CapabilitySpec(
                id="file:search",
                kind="tool",
                name="File Search",
                description="Search managed local files by filename or text content.",
                input_schema={"type":"object","required":["query"],"properties":{"query":{"type":"string"},"root":{"type":"string"},"max_results":{"type":"integer"}}},
                output_schema={"type":"array"},
                permission="safe",
                metadata={"domain":"files"},
            ),
            CapabilitySpec(
                id="pdf:extract",
                kind="tool",
                name="PDF Text Extractor",
                description="Extract text and metadata from a PDF document.",
                input_schema={"type":"object","required":["path"],"properties":{"path":{"type":"string"},"max_chars":{"type":"integer"}}},
                output_schema={"type":"object"},
                permission="safe",
                metadata={"domain":"documents"},
            ),
            CapabilitySpec(
                id="image:inspect",
                kind="tool",
                name="Image Inspector",
                description="Inspect supported image metadata such as format and dimensions.",
                input_schema={"type":"object","required":["path"],"properties":{"path":{"type":"string"}}},
                output_schema={"type":"object"},
                permission="safe",
                metadata={"domain":"images"},
            ),
            CapabilitySpec(
                id="image:ingest",
                kind="tool",
                name="Image Ingest",
                description="Copy a supported image into DarLLM's managed image workspace.",
                input_schema={"type":"object","required":["path"],"properties":{"path":{"type":"string"}}},
                output_schema={"type":"object"},
                permission="confirm",
                metadata={"domain":"images"},
            ),
            CapabilitySpec(
                id="memory:read",
                kind="tool",
                name="Memory Read",
                description="Read the user-controlled saved memory profile.",
                input_schema={"type":"object","properties":{}},
                output_schema={"type":"object"},
                permission="safe",
                metadata={"domain":"memory"},
            ),
            CapabilitySpec(
                id="memory:context",
                kind="tool",
                name="Memory Context",
                description="Build the enabled user-memory context for prompt use.",
                input_schema={"type":"object","properties":{}},
                output_schema={"type":"object"},
                permission="safe",
                metadata={"domain":"memory"},
            ),
        ]
        executors = {
            "file:inspect": lambda path, **_: self.inspect_file(path),
            "file:ingest": lambda path, **_: self.ingest_file(path),
            "file:search": lambda query, root=None, max_results=20, **_: self.search_files(query, root, int(max_results)),
            "pdf:extract": lambda path, max_chars=300_000, **_: self.extract_pdf(path, int(max_chars)),
            "image:inspect": lambda path, **_: self.image_manager.inspect(self.path_policy.resolve_managed(path)),
            "image:ingest": lambda path, **_: self.image_manager.ingest(self.path_policy.resolve_managed(path)),
            "memory:read": lambda **_: self.memory.get(),
            "memory:context": lambda **_: {"context": self.memory.prompt_context()},
        }
        for spec in specs:
            metadata = dict(spec.metadata)
            metadata["core_tool"] = True
            spec = CapabilitySpec(
                id=spec.id,
                kind=spec.kind,
                name=spec.name,
                description=spec.description,
                input_schema=spec.input_schema,
                output_schema=spec.output_schema,
                permission=spec.permission,
                metadata=metadata,
            )
            self.capabilities.replace(spec, executors[spec.id])

    def _validate_agent_plan(self, plan) -> None:
        """Reject unavailable or privileged targets before any plan step runs."""
        for step in plan.steps:
            if step.action == "tool":
                spec = self.capabilities.maybe_get(step.target)
                if spec is None or spec.kind != "tool":
                    raise ValueError(f"Agent tool '{step.target}' is not registered.")
                if spec.permission != "safe":
                    raise PermissionError(
                        f"Agent cannot execute tool '{step.target}' with permission '{spec.permission}'."
                    )
            elif step.action == "skill":
                skill = self.skill_registry.get(step.target)
                if skill.permission != "safe":
                    raise PermissionError(
                        f"Agent cannot execute skill '{step.target}' with permission '{skill.permission}'."
                    )
            elif step.action == "specialist":
                candidates = self.delegation.resolve(step.target, kinds={"specialist"})
                if not candidates:
                    raise ValueError(f"Agent specialist '{step.target}' is not registered.")
                requested_model = str(step.arguments.get("model_id") or "").strip()
                available_models = {
                    str(candidate.metadata.get("model_id") or "")
                    for candidate in candidates
                }
                if requested_model and requested_model not in available_models:
                    raise ValueError(
                        f"Model '{requested_model}' is not registered for specialist '{step.target}'."
                    )

    def _agent_tool(self, target: str, **arguments):
        reserved = {"confirmed", "__capability_confirmed"}.intersection(arguments)
        if reserved:
            raise PermissionError(
                "Agent plans cannot provide capability confirmation controls."
            )
        return self.capabilities.execute(target, **arguments)

    def _agent_skill(self, target: str, **arguments):
        return self.run_skill(target, arguments=arguments, confirmed=False)

    def _agent_specialist(self, target: str, **arguments):
        task = str(arguments.pop("task", "")).strip()
        model_id = str(arguments.pop("model_id", "")).strip()
        candidates = self.delegation.resolve(target, kinds={"specialist"})
        if model_id:
            candidate_ids = {str(item.metadata.get("model_id") or "") for item in candidates}
            if model_id not in candidate_ids:
                raise ValueError(f"Model '{model_id}' is not registered for specialist '{target}'.")
        elif candidates:
            model_id = str(candidates[0].metadata.get("model_id") or "")
        if not model_id:
            raise ValueError(f"No specialist model is available for '{target}'.")
        request = AIRequest(task or target, metadata={"agent_step": True})
        response = self.delegation.run_specialist(request, target, model_id, task=task or target)
        return self.delegation.specialist_response(response)

    def _run_automation(self, item: dict):
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Automation prompt is empty.")
        self.discover_if_pending()
        response = self.brain.run(
            AIRequest(
                prompt,
                metadata={
                    "automation_id": str(item.get("id") or ""),
                    "automation_run": True,
                    "look_ups": self._look_ups(prompt, [], Turn()),
                },
            )
        )
        return response

    def start(self) -> None:
        self.skill_registry.discover()
        self.file_answers.forget_picture()
        # Providers are the application integration boundary. Optional local
        # runtimes extend the model ecosystem but do not replace provider-owned
        # models or become an implicit generation router.
        if self.llama_server.installed:
            self.model_manager.register_provider(self.built_in_engine.runtime_id, self.built_in_engine, refresh=False)
        else:
            logger.warning("The built-in engine is missing: %s", self.llama_server.executable)
        self.model_manager.register_provider("local-runtime", self.local_runtime, refresh=False)
        self.model_manager.register_provider("package-local", self.package_local_runtime, refresh=False)
        self.model_manager.register_runtime("onnx", self.onnx_runtime, refresh=False)
        self.model_manager.register_runtime("gguf", self.package_local_runtime, refresh=False)
        self.service_manager.register("local-runtime", self.local_runtime)
        self._discovery_pending = True
        self.delegation.refresh_catalog()
        self._register_core_capabilities()
        # Startup is valid before a chat model is installed; Main AI resolution
        # is deferred until the first operation that actually needs a model.
        # A conversation is created when one is needed, not on every launch.
        self.session_id = self.conversations.current_id()
        self.automation_scheduler.start()

    def shutdown(self) -> None:
        self.model_offers.downloads.pause()
        self.media.downloads.pause()
        self.file_tools.tool.pause()
        self.plugins.close()
        self.automation_scheduler.stop()
        self.agent_service.shutdown()
        self.llama_server.stop()
        self.service_manager.stop_all()

    def set_main_model(self, model_id: str | None) -> None:
        self.brain.set_main_model(model_id)
        self._refresh_main_model_view()

    def reload_base_prompt(self) -> str:
        """Reload the shared prompt without restarting the application."""
        return self.prompt_manager.reload()

    def _refresh_main_model_view(self) -> None:
        self.brain.main_model_id = self.model_manager.main_model_id

    def main_model(self):
        return self.model_manager.get(self.brain.resolve_main_model())

    def refresh_models(self) -> None:
        with self._discovery_lock:
            self._discover_models()

    def _discover_models(self) -> None:
        self.model_manager.refresh()
        self.delegation.refresh_catalog()
        # An engine that was still starting may have models, so look again next time.
        self._discovery_pending = bool(
            self.model_manager.unavailable and not self.model_manager.models_for_capability("chat")
        )

    def discover_if_pending(self) -> None:
        with self._discovery_lock:
            if self._discovery_pending:
                self._discover_models()

    def models(self):
        return self.model_manager.installed()

    def model(self, model_id: str):
        return self.model_manager.get(model_id)

    def refresh_capabilities(self):
        self.delegation.refresh_catalog()
        return self.capabilities.all()

    def runtime_health(self) -> bool:
        return any(self.model_manager.provider_health().values())

    def engine_status(self) -> dict[str, str | None]:
        """Say whether a question can be answered now, whichever engine would do it."""
        health = self.model_manager.provider_health()
        self.model_manager.note_health(health)
        if not any(health.values()):
            return {"state": "no_engine", "model": None}
        try:
            model = self.model_manager.get(self.ensure_chat_model())
        except NoChatModel:
            return {"state": "no_model", "model": None}
        return {"state": "ready" if health.get(model.provider) else "no_engine", "model": model.name}

    def engine_placement(self) -> Placement | None:
        """Say where the chat model is now: on the graphics card, in the RAM, or both.

        None while it is not loaded, and for a model that another program runs.
        """
        loaded = self.llama_server.loaded()
        try:
            model = self.model_manager.available_twin(self.main_model())
        except (NoChatModel, KeyError):
            return None
        # Another model may be loaded, such as one that looked at a picture.
        if loaded is None or model.location != str(loaded.model):
            return None
        # The card's name and its memory are specs of this device, which the user may keep to themselves.
        return self.llama_server.placement(look=bool(self.model_offers.allowed()))

    def model_weight(self) -> dict | None:
        """Say whether the chat model is too heavy for this device. None when its files are not here to look at."""
        try:
            model = self.main_model()
        except (NoChatModel, KeyError):
            return None
        # Ollama's models are weighed by the same files that the built-in engine reads.
        same = [model, *(other for other in self.models() if other.metadata.get("same_as") == model.id)]
        for engine in (self.built_in_engine, self.package_local_runtime):
            found = next((item for item in same if engine.can_handle(item)), None)
            if found and isinstance(engine, LlamaCppProvider):
                return self.model_offers.weigh(engine.local_model(found.id))
        return None

    def retry_card(self) -> None:
        """Let go of the chat model, so that the next question tries the graphics card again."""
        loaded = self.llama_server.loaded()
        if loaded is None:
            return
        self.llama_server.unload(loaded.model)
        if self.llama_server.loaded() == loaded:
            raise ModelBusy("This model is answering now. Try again when it is done.")

    def model_list(self) -> dict:
        return self.model_offers.listing({model.id for model in self.models()})

    def remove_model_file(self, model_id: str) -> None:
        """Delete a model that is in the models folder. Models of other programs stay."""
        if self.model(model_id).source != ModelFolder.source:
            raise PermissionError("Only models in the models folder can be deleted here.")
        self.model_manager.remove_model(model_id)

    def new_chat(self) -> str:
        conversation_id = self.conversations.new_conversation()
        self.session_id = conversation_id
        return conversation_id

    def list_conversations(self):
        return self.conversations.conversations()

    def select_chat(self, conversation_id: str) -> str:
        wanted = str(conversation_id or "").strip()
        if not wanted:
            raise ValueError("A valid conversation_id is required.")
        self.conversations.select(wanted)
        self.session_id = wanted
        return wanted

    def current_chat(self):
        current = self.conversations.current()
        return current

    def ensure_chat_model(self) -> str:
        """Resolve a usable Main AI model or fail clearly when none is installed."""
        self.discover_if_pending()
        try:
            return self.brain.resolve_main_model()
        except NoChatModel as exc:
            raise NoChatModel(
                "No AI model is installed. Install a chat model before starting a conversation."
            ) from exc

    @staticmethod
    def _build_request(message: str, attachments: list[str], mode: str, system_context: str, chat_messages: list[dict[str, str]]) -> AIRequest:
        attachment_lines = []
        for raw_path in attachments:
            path = Path(str(raw_path))
            try:
                size = path.stat().st_size
            except OSError:
                size = None
            label = path.name
            suffix = path.suffix.lower().lstrip(".") or "file"
            detail = f"{label} ({suffix}"
            if size is not None:
                detail += f", {size} bytes"
            detail += ")"
            attachment_lines.append(f"- {detail}")
        attachment_context = (
            "User attachments in this message:\n"
            + ("\n".join(attachment_lines) if attachment_lines else "- none")
        )
        enriched_context = system_context + "\n\n" + attachment_context
        return AIRequest(
            message=message,
            # Other files already reached the model as text.
            attachments=[item for item in attachments if Path(str(item)).suffix.lower() in IMAGE_EXTENSIONS],
            mode=mode,
            metadata={
                "chat_messages": chat_messages,
                "system_context": enriched_context,
                "attachment_context": attachment_context,
            },
        )

    def prepare_attachments(self, attachments: list[str] | None) -> list[str]:
        return [str(self.path_policy.resolve_managed(path)) for path in (attachments or [])]

    def attachment_preview(self, path: str, page: int = 0) -> dict:
        managed = self.path_policy.resolve_managed(path)
        if managed.suffix.lower() in RECORDINGS and managed.is_file():
            text = self.file_reader.kept(managed)
            if text:
                return {"kind": "text", "text": text}
        if not managed.is_file():
            raise FileNotFoundError(managed.name)
        try:
            return ask("preview", [managed], page=page)
        except UnreadableFile as exc:
            return {"kind": "none", "problem": exc.code}

    def media_list(self) -> dict:
        return self.media.listing(self.model_offers.device())

    def speak(self, text: str, part: int) -> dict:
        """Return one piece of the text as speech, and how many pieces there are."""
        sound, parts = speak(self.media, text, part, Turn())
        return {"audio": base64.b64encode(sound).decode("ascii"), "parts": parts}

    def _fit_prompt(
        self,
        messages: list[dict[str, str]],
        attachments: list[str],
        system_context: str,
        conversation_id: str | None,
        turn: Turn,
    ) -> list[dict[str, str]]:
        """Add the files to the last message and keep the whole prompt within the model's room.

        The question matters most, then the files, then the oldest turns.
        """
        question = messages[-1]["content"]
        config = get_config()
        window = self.model_manager.context_window(self.brain.resolve_main_model())
        room = max(1_000, config.prompt_tokens(window) - estimate_tokens(system_context) - PROMPT_WORDING_TOKENS)
        last = messages[-1]
        # A file keeps some room even beside a very long message.
        last["content"] = fit_ends(last["content"], room * 3 // 4 if attachments else room)
        left = room - estimate_tokens(last["content"])
        files = read_files(attachments, lambda path: self.file_reader.read(path, turn))
        earlier = [item["content"] for item in messages[:-1] if item["role"] == "user"][-2:]
        shown = fit_files(
            files or self._recent_files(question, conversation_id, turn),
            left,
            lambda records, tokens: self.file_reader.search(
                records, tokens, query(question, earlier), lambda sample: self._search_words(question, sample, turn)
            ),
        )
        last["content"] = with_files(last["content"], shown)
        used = sum(estimate_tokens(item["content"]) for item in messages)
        while len(messages) > 1 and used > room + PROMPT_WORDING_TOKENS:
            used -= estimate_tokens(messages.pop(0)["content"])
        return shown if files else []

    def _recent_files(self, question: str, conversation_id: str | None, turn: Turn) -> list[dict[str, str]]:
        """Return the whole text of earlier files. The conversation itself keeps only what was shown."""
        records = self.conversations.recent_files(conversation_id)
        for record in records:
            path = self.path_policy.workspace / str(record.get("path") or "")
            if record.pop("unread", False) and path.is_file():
                if path.suffix.lower() in RECORDINGS and is_polite(question) and self.file_reader.kept(path) is None:
                    continue  # Listening takes minutes, which "thanks" is not worth.
                record.update(read_files([path], lambda file: self.file_reader.read(file, turn))[0])
                continue
            if not record.get("text") or not path.is_file():
                continue
            try:
                record["text"] = self.file_reader.read(self.path_policy.resolve_managed(path), turn)
            except TurnStopped:
                raise
            except Exception:
                logger.warning("An earlier file could not be read again.", exc_info=True)
        return records

    def _recent_pictures(self, question: str, conversation_id: str | None) -> list[str]:
        """Return the pictures that a question without files may be about, for a model that sees them."""
        if is_polite(question):
            return []
        pictures = [
            path for path in self.file_answers.last(conversation_id, PICTURE_REACH) if Path(path).suffix.lower() in IMAGE_EXTENSIONS
        ]
        if pictures and model_can_fulfill(self.main_model(), ModelPolicy.for_request(pictures)):
            return pictures
        return []

    def _search_words(self, question: str, sample: str, turn: Turn, language: str = "") -> str | None:
        turn.report("search", 0)
        model_id = self.brain.resolve_main_model()
        return search_words(lambda request: self.router.run_stream(request, model_id), question, sample, turn, language)

    def _look_ups(self, message: str, earlier: list[str], turn: Turn) -> list[dict]:
        """Return what the plugins should read before the model answers."""
        calls = self.plugins.look_ups(message, earlier)
        for call in calls:
            question = call["arguments"].get("question")
            if not question or not query(question).asked or query(question).whole:
                continue
            # The question may be in Arabic and the code in English.
            offered = self._search_words(question, question, turn, SOURCE_LANGUAGE)
            if offered is None:
                del call["arguments"]["question"]
            elif offered:
                call["arguments"]["question"] = f"{question} {offered}"
        return calls

    def _look_on_the_web(
        self, message: str, attachments: list[str], look_ups: list[dict], conversation_id: str | None, turn: Turn
    ) -> Found:
        """Search the web for the message. Nothing leaves the device while the user has it off."""
        if not self.web_settings.enabled or attachments or look_ups or mind_map.wanted(message) or own_name.instructions(message):
            return Found()
        before = self.conversations.history(conversation_id)
        # An answer may quote a file, the memory or a plugin, and none of that may end up in a query.
        private = bool(
            self.conversations.last_files(conversation_id)
            or self.memory.prompt_context()
            or any(source["allowed"] for plugin in self.plugins.status() for source in plugin["sources"])
        )
        earlier = [item["content"] for item in before[-4:] if item["role"] == "user" or not private]
        model_id = self.brain.resolve_main_model()
        return self.web.look(
            message, earlier, lambda request: self.router.run_stream(request, model_id), turn,
            self._tool_result_tokens() - PROMPT_WORDING_TOKENS,
        )

    def _begin_turn(
        self,
        message: str,
        attachments: list[str] | None,
        mode: str,
        conversation_id: str | None,
        resume_pending: bool,
        turn: Turn,
    ) -> AIRequest:
        """Store the user's message and return the request that answers it."""
        model = self.model_manager.models.get(self.ensure_chat_model())
        attachments = self.prepare_attachments(attachments)
        memory_context = self.memory.prompt_context()
        system_context = self.brain.system_prompt() + (about(model) if model else "")
        if memory_context:
            system_context += "\n\nSaved user memory (use only when relevant):\n" + memory_context
        # A retry after user confirmation continues the message already stored.
        resume = resume_pending and self.conversations.is_pending(message, conversation_id)
        if any(map(kind, attachments or [item["path"] for item in self.conversations.last_files(conversation_id)])):
            system_context += (
                "\n\nYou cannot change or convert files in this answer, so never say that you did. DarLLM has tools for "
                "PDFs, pictures, videos and sounds. If the user wants a file changed, tell them to attach it and press "
                "the tools button beside the message box, or to say in one short message what to do with it."
            )
        before = self.conversations.history(conversation_id)
        # The same words with another file are another question.
        repeated = repeats.Hint() if attachments else repeats.hint(message, before[:-1] if resume else before)
        if repeated.kind not in {"question", "still"}:  # Then the meaning is above, and it would only be told again.
            system_context += own_name.instructions(message)
        system_context += mind_map.instructions(message, self.conversations.last_answer(conversation_id))
        if self.media.current("images") and not mind_map.wanted(message):
            system_context += (
                "\n\nYou cannot draw in this answer. If the user asks you to make a picture, tell them to press the "
                "drawing button beside the message box and send the request again."
            )
        earlier_pictures = [] if attachments else self._recent_pictures(message, conversation_id)
        if earlier_pictures:
            system_context += "\n\nThe picture you see is from earlier in this conversation. Use it only if the message is about it."
        chat_messages = self.conversations.chat_messages(message, conversation_id, skip_pending=resume)
        files = self._fit_prompt(chat_messages, attachments, system_context + repeated.note, conversation_id, turn)
        chat_messages[-1]["content"] += repeated.note
        request = self._build_request(message, attachments, mode, system_context, chat_messages)
        request.attachments += earlier_pictures
        request.metadata["turn"] = turn
        request.metadata["conversation_id"] = conversation_id or self.conversations.current_id()
        request.metadata["sampling"] = repeated.sampling
        asked_before = [item["content"] for item in chat_messages[:-1] if item["role"] == "user"][::-1]
        request.metadata["look_ups"] = self._look_ups(message, asked_before, turn)
        found = Found() if resume else self._look_on_the_web(message, attachments, request.metadata["look_ups"], conversation_id, turn)
        if found.state != "none":
            chat_messages[-1]["content"] += found.note
            request.metadata["web"] = found.record()
            # Whoever wrote those pages must not get the model to use a tool.
            request.metadata["sealed"] = True
            turn.report("web_done", len(found.sources), web=found.record())
        if not resume:
            # Relative, so that moving the project folder does not lose the files.
            stored = [
                {**item, "path": Path(item["path"]).relative_to(self.path_policy.workspace).as_posix()}
                for item in files
            ]
            self.conversations.add_message("user", message, conversation_id, files=stored)
        return request

    def chat(
        self,
        message: str,
        attachments: list[str] | None = None,
        mode: str = "auto",
        conversation_id: str | None = None,
        resume_pending: bool = False,
    ) -> AIResponse:
        turn = Turn()
        request = self._begin_turn(message, attachments, mode, conversation_id, resume_pending, turn)
        response = self.brain.run(request)
        response.text = self.brain.clean_visible_text(response.text)
        response.metadata["cut"] = turn.cut
        self.conversations.add_message(
            "assistant", response.text, conversation_id, cut=turn.cut, web=request.metadata.get("web")
        )
        return response

    def chat_stream(
        self,
        message: str,
        attachments: list[str] | None = None,
        mode: str = "auto",
        conversation_id: str | None = None,
        resume_pending: bool = False,
        turn: Turn | None = None,
        steps: list[dict] | None = None,
    ) -> Iterator[str]:
        turn = turn or Turn()
        if mode in draw.MODES and not attachments and mind_map.wanted(message):
            mode = "auto"  # The drawing button is on, but a model that draws cannot write.
        if mode in draw.MODES:
            yield from self.file_answers.draw(message, attachments, draw.MODES[mode], conversation_id, turn)
            return
        if steps or not resume_pending:
            files = self.file_answers.meant(attachments, conversation_id)
            try:
                steps = steps or self.file_answers.read_order(message, files, turn)
            except TurnStopped:
                self.file_answers.store_unanswered(message, attachments, conversation_id)
                return
            if steps:
                yield from self.file_answers.edit(message, attachments, files, steps, conversation_id, turn)
                return
        try:
            request = self._begin_turn(message, attachments, mode, conversation_id, resume_pending, turn)
        except TurnStopped:  # While a file was read, for example.
            if not (resume_pending and self.conversations.is_pending(message, conversation_id)):
                self.file_answers.store_unanswered(message, attachments, conversation_id)
            return
        collected: list[str] = []
        finished = False  # Also when the engine fails or the window goes away in the middle.
        try:
            for chunk in self.brain.stream(request):
                # brain.stream already removed delegation envelopes. Cleaning a
                # single chunk would strip the spaces and newlines between chunks.
                if chunk:
                    collected.append(chunk)
                    yield chunk
            finished = True
        except ConfirmationRequired:
            # The retry answers this message; an introduction is not an answer.
            collected.clear()
            raise
        except TurnStopped:
            pass  # What was written so far is the answer.
        finally:
            answer = "".join(collected).strip()
            if answer:
                self.conversations.add_message(
                    "assistant", answer, conversation_id, cut=turn.cut or turn.stopped or not finished, web=request.metadata.get("web")
                )

    def keep_question(
        self, message: str, attachments: list[str] | None, mode: str, conversation_id: str | None, resume_pending: bool, **_: object
    ) -> None:
        """Store a message that was stopped before its turn came. The screen shows it already."""
        if not (resume_pending and self.conversations.is_pending(message, conversation_id)):
            self.file_answers.store_unanswered(message, attachments, conversation_id, mode)

    def delete_chat(self, conversation_id: str) -> None:
        """Delete a conversation with the files that came with it."""
        self.file_answers.delete(self.conversations.delete(conversation_id))
        try:
            self.agent_service.checkpoints.remove_conversation(conversation_id)
        except (OSError, RuntimeError):
            logger.warning("The steps of a deleted conversation could not be removed.", exc_info=True)
        if self.session_id == conversation_id:
            self.session_id = self.conversations.current_id()

    def is_clear_order(self, message: str, attachments: list[str], conversation_id: str | None) -> bool:
        """Return whether the tools can answer this without any chat model."""
        return self.file_answers.is_clear_order(message, attachments, conversation_id)

    def keep_picture(self, png: bytes, title: str) -> dict[str, str]:
        return self.file_answers.keep_picture(png, title)

    def list_skills(self):
        return self.skill_registry.list()

    def search_skills(self, query: str):
        return self.skill_registry.search(query)

    def run_skill(self, skill_id: str, arguments: dict | None = None, confirmed: bool = False):
        return self.skill_registry.execute(skill_id, arguments=arguments, confirmed=confirmed)

    def run_skill_chain(self, steps: list[dict], initial_input=None, confirmed: bool = False):
        return self.skill_registry.execute_chain(steps, initial_input=initial_input, confirmed=confirmed)

    def ingest_file(self, path: str):
        managed_path = self.path_policy.resolve_managed(path)
        return self.file_manager.ingest(managed_path)

    def inspect_file(self, path: str):
        p = self.path_policy.resolve_managed(path)
        if not p.exists():
            raise FileNotFoundError(f"File does not exist: {p}")
        return {"path": str(p), "name": p.name, "extension": p.suffix.lower(), "is_file": p.is_file(), "size_bytes": p.stat().st_size if p.is_file() else None}

    def extract_pdf(self, path: str, max_chars: int = 300_000):
        return self.pdf_engine.extract_text(self.path_policy.resolve_managed(path), max_chars=max_chars)

    def search_files(self, query: str, root: str | None = None, max_results: int = 20):
        query = str(query or "").strip()
        if not query:
            raise ValueError("Search query must not be empty.")
        if len(query) > 4096:
            raise ValueError("Search query exceeds the size limit.")
        if not 1 <= int(max_results) <= 100:
            raise ValueError("max_results must be between 1 and 100.")
        search_root = self.path_policy.workspace if root is None else self.path_policy.resolve_search_root(root)
        return self.file_search.search(query, search_root, max_results=int(max_results))

    def resources(self) -> dict:
        return self.resource_monitor.snapshot()

    def storage_usage(self) -> dict[str, float | int | str]:
        """Return DarLLM data usage and capacity for the containing filesystem."""
        root = self.data_dir.resolve()
        used_bytes = 0
        for path in root.rglob("*"):
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                used_bytes += path.stat().st_size
            except OSError:
                continue
        total, _used, free = shutil.disk_usage(str(root))
        return {
            "data_bytes": used_bytes,
            "data_gb": round(used_bytes / (1024 ** 3), 3),
            "disk_total_gb": round(total / (1024 ** 3), 1),
            "disk_free_bytes": free,
            "disk_free_gb": round(free / (1024 ** 3), 1),
        }

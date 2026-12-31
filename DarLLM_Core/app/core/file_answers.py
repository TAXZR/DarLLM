"""Answers that are files: a picture that was drawn, or files that were changed. Also what happens to them later."""
from __future__ import annotations

import logging
import re
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.errors import NoChatModel
from app.core.file_types import IMAGE_EXTENSIONS
from app.core.turn import Turn, TurnStopped
from app.edit import words
from app.edit.steps import EditProblem
from app.media import draw

if TYPE_CHECKING:
    from app.core.orchestrator import Orchestrator

logger = logging.getLogger(__name__)

PICTURE_ANSWER = "تفضل الصورة."


class FileAnswers:
    def __init__(self, app: Orchestrator) -> None:
        self.app = app

    @property
    def folder(self) -> Path:
        """Each file here has a folder of its own, named at random."""
        return self.app.path_policy.workspace / "attachments"

    def delete(self, files: list[dict[str, str]]) -> None:
        """Delete the files of a conversation that is gone, unless another one shows them too."""
        used = {self._home(item) for item in self.app.conversations.files()}
        for home in {self._home(item) for item in files} - used - {None}:
            try:
                for path in home.iterdir():
                    self.app.file_reader.forget(path)
                shutil.rmtree(home)
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("The files of a deleted conversation are still there.", exc_info=True)

    def _home(self, item: dict[str, str]) -> Path | None:
        """Return the folder of a file, or None when it is not one of those that DarLLM made."""
        path = Path(self.app.path_policy.workspace / str(item.get("path") or "")).resolve()
        folder = self.folder.resolve()
        return path.parent if path.parent.parent == folder else None

    def store_unanswered(
        self, message: str, attachments: list[str] | None, conversation_id: str | None, mode: str = "auto"
    ) -> None:
        """Keep a message that was stopped before its answer began, so that neither it nor its files are lost."""
        files = [self.stored(path) for path in self.app.prepare_attachments(attachments)]
        self.app.conversations.add_message("user", message, conversation_id, files=files, mode=mode if mode in draw.MODES else None)

    def draw(
        self, message: str, attachments: list[str] | None, shape: str, conversation_id: str | None, turn: Turn
    ) -> Iterator[str]:
        """Answer with a picture. It is kept with the attachments, so the screens can show and open it."""
        files = self.app.prepare_attachments(attachments)
        pictures = [path for path in files if Path(path).suffix.lower() in IMAGE_EXTENSIONS]
        self.app.discover_if_pending()
        try:
            chat_model = self.app.brain.resolve_main_model()
        except NoChatModel:
            chat_model = None
        model = draw.check(self.app.media, message, pictures, len(pictures) < len(files), chat_model is not None)
        earlier = self.app.conversations.last_answer(conversation_id)
        self.app.conversations.add_message(
            "user", message, conversation_id, files=[self.stored(path) for path in files], mode=f"image:{shape}"
        )
        try:
            prompt = message
            if chat_model and (not message.isascii() or draw.refers_back(message, earlier)):
                # Those that read Arabic still miss words: a camel was asked for, and people came.
                turn.report("draw_words", 0)
                prompt = draw.in_english(
                    lambda request: self.app.router.run_stream(request, chat_model), message, turn, model.english,
                    change=bool(pictures), earlier=earlier,
                )
            target = self.folder / uuid.uuid4().hex[:16] / "image.png"
            with self.app.router.gate.alone(turn):
                self._free_chat_memory(chat_model)
                draw.draw(self.app.media, model, prompt, shape, pictures[0] if pictures else None, target, turn)
        except TurnStopped:
            return
        self.app.conversations.add_message("assistant", PICTURE_ANSWER, conversation_id, files=[self.stored(target)])
        turn.report("files", 1, 1, files=[{"path": str(target), "name": target.name}])
        yield PICTURE_ANSWER

    def sent_with(self, question: dict, answer: dict | None) -> dict:
        """Return the files and the mode of a stored question, to send it again with other words."""
        workspace = self.app.path_policy.workspace
        # Until 1.0.0 a question did not say that it asked for a picture, but its answer does.
        drawn = answer and answer.get("content") == PICTURE_ANSWER and answer.get("files")
        return {
            "attachments": [str(workspace / item["path"]) for item in question.get("files") or [] if item.get("path")],
            "mode": question.get("mode") or ("image:square" if drawn else "auto"),
        }

    def _free_chat_memory(self, chat_model: str | None) -> None:
        """A picture needs the memory that the chat model holds. The model comes back with the next question."""
        self.app.llama_server.free()
        # Ollama keeps its model for minutes after an answer.
        if getattr(self.app.model_manager.models.get(chat_model), "provider", "") == "local-runtime":
            self.app.local_runtime.unload(chat_model)

    def meant(self, attachments: list[str] | None, conversation_id: str | None) -> list[str]:
        return self.app.prepare_attachments(attachments) or self.last(conversation_id)

    def is_clear_order(self, message: str, attachments: list[str], conversation_id: str | None) -> bool:
        """Return whether the tools can answer this without any chat model."""
        return bool(words.clear_order(message, self.meant(attachments, conversation_id)))

    def last(self, conversation_id: str | None, reach: int | None = None) -> list[str]:
        """Return the files that "it" may mean when the user attached none."""
        paths = []
        for item in self.app.conversations.last_files(conversation_id, reach):
            path = self.app.path_policy.workspace / str(item.get("path") or "")
            if item.get("path") and path.is_file():
                paths.append(str(self.app.path_policy.resolve_managed(path)))
        return paths

    def read_order(self, message: str, files: list[str], turn: Turn) -> list[dict]:
        """Return what the user asks to do to the files, or [] for an ordinary question."""
        clear = words.clear_order(message, files)
        if clear or not words.may_be_order(message, files):
            return clear
        self.app.discover_if_pending()
        turn.report("edit_words", 0)
        model_id = self.app.brain.resolve_main_model()
        return words.read(
            lambda request: self.app.router.run_stream(request, model_id), message,
            [self.app.file_tools.describe(path, turn) for path in files], turn,
        )

    def edit(
        self, message: str, attachments: list[str] | None, files: list[str], steps: list[dict],
        conversation_id: str | None, turn: Turn,
    ) -> Iterator[str]:
        """Answer with new files. They are kept with the attachments, so the screens can show and save them."""
        sent = self.app.prepare_attachments(attachments)
        self.app.conversations.add_message("user", message, conversation_id, files=[self.stored(path) for path in sent])
        made: list[Path] = []
        try:
            answer, made = self.app.file_tools.run(steps, files, turn)
        except TurnStopped:
            return
        except EditProblem as exc:
            answer = str(exc)
        self.app.conversations.add_message("assistant", answer, conversation_id, files=[self.stored(path) for path in made])
        if made:
            turn.report("files", 1, 1, files=[{"path": str(path), "name": path.name} for path in made])
        yield answer

    def keep_picture(self, png: bytes, title: str) -> dict[str, str]:
        """Keep a picture that the screen drew, a mind map, until the user has saved it somewhere.

        The next one takes its place, because no conversation shows it.
        """
        # It is only kept here. What opens it later is the program that the user chooses.
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or b"IEND" not in png[-12:]:
            raise ValueError("This is not a whole PNG picture.")
        name = " ".join(re.sub(r'[\x00-\x1f<>:"/\\|?*]', " ", title).split())[:60].strip(". ") or "mind map"
        self.forget_picture()
        target = self._to_save / f"{name}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png)
        return {"path": str(target), "name": target.name}

    @property
    def _to_save(self) -> Path:
        return self.folder / "to-save"

    def forget_picture(self) -> None:
        shutil.rmtree(self._to_save, ignore_errors=True)

    def stored(self, path: str | Path) -> dict[str, str]:
        """Describe a file for the conversation. Relative, so that moving the project folder does not lose it."""
        path = Path(path)
        stored = {"name": path.name, "path": path.relative_to(self.app.path_policy.workspace).as_posix(), "text": "", "problem": ""}
        # Nobody needed the text yet. A later question about the file does.
        return stored if path.suffix.lower() in IMAGE_EXTENSIONS else {**stored, "unread": True}

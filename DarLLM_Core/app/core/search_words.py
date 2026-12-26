"""Ask the chat model which words to look for in a long file.

The search compares words, so it cannot know that a question in Arabic is
answered by an English lecture, or that "الموعد" may stand there as "date".
The model the user already has knows. Without its help the search still works.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator

from app.core.models import AIRequest
from app.core.turn import Turn, TurnStopped

logger = logging.getLogger(__name__)

MAX_LETTERS = 300
_ARABIC = re.compile("[\u0620-\u064a]")
_LATIN = re.compile("[A-Za-z]")
_INSTRUCTIONS = (
    "You prepare a word search in a long file. You never answer the question.\n"
    "Write 6 to 12 single words that probably stand beside the answer in the file: translations, synonyms, "
    "singular and plural. Every word must be in the language of the file, also when the question is in another. "
    "Separate them with commas. Write nothing else.\n"
    "If the question is about the whole file, such as a summary, write only: ALL\n\n"
    "Examples:\n"
    "Language of the file: English\nQuestion: متى موعد المقابلة؟\nWords: interview, appointment, date, time, schedule, meeting\n\n"
    "Language of the file: Arabic\nQuestion: كم سعر الاشتراك؟\nWords: السعر، الاشتراك، رسوم، تكلفة، ريال، شهريا، سنويا\n\n"
    "Language of the file: English\nQuestion: وش يتكلم عنه الملف؟\nWords: ALL"
)


def _language(sample: str) -> str:
    arabic, latin = len(_ARABIC.findall(sample)), len(_LATIN.findall(sample))
    if min(arabic, latin) * 4 > max(arabic, latin):
        return "Arabic and English, so write words in both"
    return "Arabic" if arabic > latin else "English"


def search_words(ask: Callable[[AIRequest], Iterator[str]], question: str, sample: str, turn: Turn, language: str = "") -> str | None:
    """Return words to add to the search, "" for none, or None for a question about the whole file.

    ``language`` is for a file whose language is known; otherwise its ``sample`` tells.
    """
    aside = Turn()  # Its length limit must not mark the real answer as cut.
    turn.on_stop(aside.stop)
    # The file's own text is not shown: the model would copy its headings instead of thinking.
    message = f"Language of the file: {language or _language(sample)}\nQuestion: {question[:1000]}\nWords:"
    request = AIRequest(message=message, metadata={
        "base_prompt_applied": True,
        "system_context": _INSTRUCTIONS,
        "chat_messages": [{"role": "user", "content": message}],
        "turn": aside,
    })
    answer = ""
    try:
        words = ask(request)
        try:
            for chunk in words:
                answer += chunk
                if len(answer) > MAX_LETTERS:
                    break
        finally:
            if hasattr(words, "close"):
                words.close()
    except TurnStopped:
        turn.check()
    except Exception:
        logger.warning("The model offered no search words.", exc_info=True)
    turn.check()
    answer = answer.strip()
    if re.fullmatch(r"\W*ALL\W*", answer):
        return None
    return answer[:MAX_LETTERS]

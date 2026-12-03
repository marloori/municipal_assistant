"""Chat state in memory, keyed by the `chat_id` cookie (technical documentation §2.1; D-029).

The contract keeps the chat context in an HTTP cookie: clearing it starts a new chat.
The cookie holds only a random id made by the server; the history stays here.

- **Ids are always made by the server.** An unknown or expired id from a client (an
  old cookie after a restart, or a made-up value) starts a new chat with a new id, so
  a client cannot choose the id of a chat (no session fixation).
- **History:** only the user's messages and the assistant's replies, never tool
  results or passages. The newest `max_messages` are kept.
- **Bounds:** chats expire after `max_age_s` without use, and at most `max_chats` are
  kept (the oldest go first), because `/chat` is open to anyone.
- **A letter** (D-048): at most one per chat, its extracted text only (never the file).
  It goes with the chat: on "New chat", sign-out, expiry or eviction it is forgotten.

In memory, one process: the documented limit of a single-instance pilot. A restart
starts every chat again, as the AI notice v1 says ("kept only in the server's memory").
"""

import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from municipal_assistant.agent.model import Message
from municipal_assistant.ingestion.letter import Letter


@dataclass
class _Chat:
    history: list[Message] = field(default_factory=list)
    used_at: float = 0.0
    letter: Letter | None = None


class ChatSessions:
    def __init__(
        self,
        *,
        max_chats: int = 5_000,
        max_messages: int = 12,
        max_age_s: float = 2 * 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_chats = max_chats
        self._max_messages = max_messages
        self._max_age_s = max_age_s
        self._clock = clock
        self._chats: OrderedDict[str, _Chat] = OrderedDict()
        self._lock = threading.Lock()

    def resolve(self, chat_id: str | None) -> tuple[str, bool]:
        """The chat for a cookie value: (id, is_new). Unknown or expired ids get a new chat."""
        with self._lock:
            now = self._clock()
            if chat_id:
                chat = self._chats.get(chat_id)
                if chat is not None:
                    if now - chat.used_at <= self._max_age_s:
                        chat.used_at = now
                        self._chats.move_to_end(chat_id)
                        return chat_id, False
                    del self._chats[chat_id]  # expired
            new_id = secrets.token_urlsafe(24)
            self._chats[new_id] = _Chat(used_at=now)
            while len(self._chats) > self._max_chats:
                self._chats.popitem(last=False)
            return new_id, True

    def history(self, chat_id: str) -> list[Message]:
        """A copy of the chat's earlier messages (empty for an unknown chat)."""
        with self._lock:
            chat = self._chats.get(chat_id)
            return [dict(m) for m in chat.history] if chat else []

    def append(self, chat_id: str, user_text: str, assistant_text: str) -> None:
        with self._lock:
            chat = self._chats.get(chat_id)
            if chat is None:
                return
            chat.history.extend(
                [
                    {"role": "user", "content": user_text},
                    {"role": "assistant", "content": assistant_text},
                ]
            )
            del chat.history[: -self._max_messages]
            chat.used_at = self._clock()

    def attach_letter(self, chat_id: str, letter: Letter) -> None:
        """Attach a letter to the chat, replacing any earlier one (D-048)."""
        with self._lock:
            chat = self._chats.get(chat_id)
            if chat is not None:
                chat.letter = letter
                chat.used_at = self._clock()

    def letter(self, chat_id: str) -> Letter | None:
        """The chat's letter, or None."""
        with self._lock:
            chat = self._chats.get(chat_id)
            return chat.letter if chat else None

    def clear(self, chat_id: str | None) -> None:
        """Forget a chat (new chat, sign-out)."""
        if chat_id:
            with self._lock:
                self._chats.pop(chat_id, None)

    def __len__(self) -> int:
        return len(self._chats)

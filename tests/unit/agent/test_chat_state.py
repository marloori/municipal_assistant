"""Chat state in memory (D-029): server-made ids, expiry, bounds, history."""

from municipal_assistant.agent.chat_state import ChatSessions


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_missing_cookie_starts_a_new_chat_with_a_server_made_id():
    sessions = ChatSessions()
    chat_id, is_new = sessions.resolve(None)
    assert is_new and len(chat_id) >= 32
    assert sessions.resolve(chat_id) == (chat_id, False)


def test_a_made_up_id_is_never_adopted():
    """No session fixation: the client cannot choose the id of a chat."""
    chat_id, is_new = ChatSessions().resolve("chosen-by-the-client")
    assert is_new and chat_id != "chosen-by-the-client"


def test_an_idle_chat_expires():
    clock = Clock()
    sessions = ChatSessions(max_age_s=60, clock=clock)
    chat_id, _ = sessions.resolve(None)
    sessions.append(chat_id, "hello", "hi")
    clock.now = 61
    new_id, is_new = sessions.resolve(chat_id)
    assert is_new and new_id != chat_id
    assert sessions.history(chat_id) == []


def test_the_number_of_chats_is_bounded():
    sessions = ChatSessions(max_chats=2)
    first, _ = sessions.resolve(None)
    sessions.resolve(None)
    sessions.resolve(None)
    assert len(sessions) == 2
    assert sessions.resolve(first)[1] is True  # the oldest was dropped


def test_history_keeps_texts_only_and_the_newest_messages():
    sessions = ChatSessions(max_messages=4)
    chat_id, _ = sessions.resolve(None)
    for n in range(3):
        sessions.append(chat_id, f"question {n}", f"answer {n}")
    assert sessions.history(chat_id) == [
        {"role": "user", "content": "question 1"},
        {"role": "assistant", "content": "answer 1"},
        {"role": "user", "content": "question 2"},
        {"role": "assistant", "content": "answer 2"},
    ]


def test_history_is_a_copy():
    sessions = ChatSessions()
    chat_id, _ = sessions.resolve(None)
    sessions.append(chat_id, "q", "a")
    sessions.history(chat_id).clear()
    assert len(sessions.history(chat_id)) == 2


def test_clear_forgets_the_chat():
    sessions = ChatSessions()
    chat_id, _ = sessions.resolve(None)
    sessions.clear(chat_id)
    assert sessions.resolve(chat_id)[1] is True
    sessions.append("unknown", "q", "a")  # ignored, no error

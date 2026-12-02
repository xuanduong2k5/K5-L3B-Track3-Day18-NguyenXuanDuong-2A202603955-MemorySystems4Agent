from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import estimate_tokens
from model_provider import build_chat_model


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """TODO CP2: implement Agent A.

    Requirements:
    - Within-session memory only
    - No persistent `User.md`
    - Should forget long-term facts across new threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: return the agent response and token accounting.

        Pseudocode:
        - If a live agent exists, call the live path.
        - Otherwise use a deterministic offline path.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """

        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.sessions.get(thread_id, SessionState()).token_usage

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.sessions.get(thread_id, SessionState()).prompt_tokens_processed

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: implement a simple offline behavior.

        Suggested behavior:
        - Store the new user message in the session
        - Generate a short deterministic reply
        - Update token counts
        - Never remember facts across different thread ids
        """

        from memory_store import extract_profile_updates

        session = self.sessions.setdefault(thread_id, SessionState())
        prompt = "\n".join(
            f"{item['role']}: {item['content']}" for item in session.messages
        )
        prompt = f"{prompt}\nuser: {message}".strip()
        session.prompt_tokens_processed += estimate_tokens(prompt)
        prior_user_text = " ".join(
            item["content"] for item in session.messages if item["role"] == "user"
        )
        facts = extract_profile_updates(f"{prior_user_text} {message}")
        lowered = message.casefold()
        requested = []
        for key, cues in (
            ("name", ("tên",)),
            ("location", ("ở đâu", "nơi ở", "đang ở")),
            ("profession", ("nghề", "công việc")),
            ("response_style", ("style", "trả lời", "kiểu trả lời")),
            ("favorite_drink", ("đồ uống", "uống gì")),
            ("favorite_food", ("món ăn",)),
            ("pet", ("nuôi con gì", "thú cưng")),
        ):
            if any(cue in lowered for cue in cues) and facts.get(key):
                requested.append(facts[key])
        response = (
            "Mình nhớ: " + "; ".join(requested) + "."
            if requested
            else "Mình đã ghi nhận thông tin trong cuộc trò chuyện này."
        )
        session.messages.append({"role": "user", "content": message})
        session.messages.append({"role": "assistant", "content": response})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        return {"response": response, "prompt_tokens": estimate_tokens(prompt), "mode": "offline"}

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        return None

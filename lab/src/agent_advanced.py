from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any

from config import LabConfig, load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens, extract_profile_candidates
from model_provider import build_chat_model, message_text


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """TODO CP3: implement Agent B / Advanced Agent.

    Required memory layers:
    1. within-session memory
    2. persistent `User.md`
    3. compact memory for long threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}

        if not math.isfinite(self.config.confidence_threshold) or not 0 <= self.config.confidence_threshold <= 1:
            raise ValueError("confidence_threshold must be between 0 and 1")
        self.decay_max_age: timedelta | None = None
        self.clock = lambda: datetime.now(timezone.utc)
        self.langchain_agent = (
            self._maybe_build_langchain_agent()
            if not force_offline and self.config.live_mode
            else None
        )

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: route between offline mode and live mode.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """

        if self.langchain_agent is not None:
            return self._reply_live(user_id, thread_id, message)
        return self._reply_offline(user_id, thread_id, message)

    def enable_decay(self, max_age: timedelta) -> None:
        """Enable age-based expiration for facts confirmed while decay is enabled."""
        if max_age <= timedelta(0):
            raise ValueError("max_age must be positive")
        self.decay_max_age = max_age

    def _prepare_turn(self, user_id: str, thread_id: str, message: str) -> int:
        now = self.clock() if self.decay_max_age is not None else None
        if now is not None:
            self.profile_store.decay_facts(user_id, now, self.decay_max_age)
        for key, (value, confidence) in extract_profile_candidates(message).items():
            if confidence >= self.config.confidence_threshold:
                self.profile_store.upsert_fact(user_id, key, value, confirmed_at=now)
        self.compact_memory.append(thread_id, "user", message)
        return self._estimate_prompt_context_tokens(user_id, thread_id)

    def _finish_turn(
        self, thread_id: str, message: str, response: str, prompt_tokens: int, mode: str
    ) -> dict[str, Any]:
        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_tokens[thread_id] = self.token_usage(thread_id) + (
            estimate_tokens(message) + estimate_tokens(response)
        )
        self.thread_prompt_tokens[thread_id] = self.prompt_token_usage(thread_id) + prompt_tokens
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": mode}

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return self.compact_memory.compaction_count(thread_id)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: implement the deterministic advanced path.

        Pseudocode:
        1. Extract stable profile facts from the incoming message.
        2. Persist those facts into `User.md`.
        3. Append the message into compact memory.
        4. Estimate prompt-context load from `User.md` + summary + recent messages.
        5. Generate a response that can answer long-term recall questions.
        6. Append the assistant reply and update token counters.
        """

        prompt_tokens = self._prepare_turn(user_id, thread_id, message)
        response = self._offline_response(user_id, thread_id, message)
        return self._finish_turn(thread_id, message, response, prompt_tokens, "offline")

    def _reply_live(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        previous = deepcopy(self.compact_memory.state.get(thread_id))
        completed = False
        try:
            self._prepare_turn(user_id, thread_id, message)
            context = self.compact_memory.context(thread_id)
            system = (
                "Trả lời trung thực dựa trên hồ sơ và ngữ cảnh. "
                "Nếu không có thông tin thì nói không biết.\n"
                f"Hồ sơ:\n{self.profile_store.read_text(user_id)}\n"
                f"Tóm tắt:\n{context['summary']}"
            )
            messages = [("system", system)]
            for item in context["messages"]:
                role = "human" if item["role"] == "user" else "ai"
                messages.append((role, item["content"]))
            prompt_tokens = estimate_tokens("\n".join(f"{role}: {text}" for role, text in messages))
            response = message_text(self.langchain_agent.invoke(messages))
            if not response.strip():
                raise ValueError("Live model returned an empty response")
            result = self._finish_turn(thread_id, message, response, prompt_tokens, "live")
            completed = True
            return result
        finally:
            if not completed:
                if previous is None:
                    self.compact_memory.state.pop(thread_id, None)
                else:
                    self.compact_memory.state[thread_id] = previous

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """TODO CP3: estimate the context carried into one turn.

        Hint:
        - Include `User.md`
        - Include compact summary text
        - Include recent kept messages
        """

        profile = self.profile_store.read_text(user_id)
        context = self.compact_memory.context(thread_id)
        messages = context["messages"]
        recent = "\n".join(
            f"{item['role']}: {item['content']}" for item in messages
        )
        return estimate_tokens(
            f"User profile:\n{profile}\nSummary:\n{context['summary']}\nRecent messages:\n{recent}"
        )

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """TODO CP3: return a deterministic answer using persisted memory.

        Make sure the advanced agent can answer questions like:
        - "Mình tên gì?"
        - "Hiện tại mình làm nghề gì?"
        - "Nhắc lại style trả lời mình thích"
        - questions in the long stress dataset
        """

        facts = self.profile_store.facts(user_id)
        lowered = message.casefold()
        requested = []
        for key, cues in (
            ("name", ("tên",)),
            ("location", ("ở đâu", "nơi ở", "đang ở", "hiện ở", "đang sống", "nơi mình đang sống", "còn ở")),
            ("profession", ("nghề", "công việc")),
            ("response_style", ("style", "trả lời", "kiểu trả lời", "bullet")),
            ("favorite_drink", ("đồ uống", "uống gì")),
            ("favorite_food", ("món ăn",)),
            ("pet", ("nuôi con gì", "thú cưng", "con gì")),
            ("interests", ("quan tâm", "sở thích kỹ thuật")),
        ):
            value = facts.get(key)
            if value and any(cue in lowered for cue in cues):
                requested.append(value)
        if not requested:
            requested = [
                facts[key]
                for key in ("name", "profession", "location", "response_style")
                if facts.get(key)
            ]
        if requested:
            return "Mình nhớ: " + "; ".join(dict.fromkeys(requested)) + "."
        return "Mình chưa có thông tin đó trong hồ sơ."

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        return build_chat_model(self.config.model)

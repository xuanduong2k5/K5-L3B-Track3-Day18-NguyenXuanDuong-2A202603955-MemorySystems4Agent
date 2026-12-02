from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}


def estimate_tokens(text: str) -> int:
    """Estimate tokens consistently from UTF-8 text length."""
    normalized = (text or "").strip()
    return (len(normalized) + 3) // 4 if normalized else 0


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`.

    TODO CP1:
    - Map each user id to one markdown file
    - Support read / write / edit operations
    - Optionally expose helpers like `facts()` or `upsert_fact()`
    """

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        if not user_id or user_id in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]+", user_id):
            raise ValueError("user_id must contain only letters, numbers, '.', '_' or '-'.")
        root = self.root_dir.resolve()
        path = (root / user_id / "User.md").resolve()
        if not path.is_relative_to(root):
            raise ValueError("user_id resolves outside the profile directory.")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        content = self.read_text(user_id)
        if not search_text or search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    def facts(self, user_id: str) -> dict[str, str]:
        facts: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            match = re.match(r"^- ([a-z_]+):\s*(.*)$", line)
            if match:
                facts[match.group(1)] = match.group(2).strip()
        return facts

    def upsert_fact(
        self, user_id: str, key: str, value: str, confirmed_at: datetime | None = None
    ) -> None:
        if confirmed_at is not None and confirmed_at.utcoffset() is None:
            raise ValueError("confirmed_at must be timezone-aware")
        facts = self.facts(user_id)
        if key == "response_style" and facts.get(key):
            value = "; ".join(
                dict.fromkeys(
                    part.strip()
                    for part in (facts[key] + "; " + value).split(";")
                    if part.strip()
                )
            )
        facts[key] = value
        lines = ["# User profile", ""]
        for field in PROFILE_FIELDS:
            if facts.get(field):
                lines.append(f"- {field}: {facts[field]}")
        for field, fact in facts.items():
            if field not in PROFILE_FIELDS and fact:
                lines.append(f"- {field}: {fact}")
        self.write_text(user_id, "\n".join(lines) + "\n")
        if confirmed_at is not None:
            timestamps = self._read_confirmations(user_id)
            timestamps[key] = confirmed_at.astimezone(timezone.utc).isoformat()
            self._write_confirmations(user_id, timestamps)
        elif self._confirmations_path(user_id).exists():
            timestamps = self._read_confirmations(user_id)
            if key in timestamps:
                del timestamps[key]
                self._write_confirmations(user_id, timestamps)

    def _confirmations_path(self, user_id: str) -> Path:
        root = self.root_dir.resolve()
        path = self.path_for(user_id).with_name("confirmations.json").resolve()
        if not path.is_relative_to(root):
            raise ValueError("Confirmation metadata resolves outside the profile directory.")
        return path

    def _read_confirmations(self, user_id: str) -> dict[str, str]:
        path = self._confirmations_path(user_id)
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in data.items()
        ):
            raise ValueError("Invalid profile confirmation metadata")
        return data

    def _write_confirmations(self, user_id: str, timestamps: dict[str, str]) -> None:
        path = self._confirmations_path(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(timestamps, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    def decay_facts(self, user_id: str, now: datetime, max_age: timedelta) -> list[str]:
        """Expire confirmed facts older than max_age; untracked facts remain untouched."""
        if now.utcoffset() is None or max_age <= timedelta(0):
            raise ValueError("now must be timezone-aware and max_age must be positive")
        facts = self.facts(user_id)
        timestamps = self._read_confirmations(user_id)
        expired = []
        for key, timestamp in timestamps.items():
            confirmed = datetime.fromisoformat(timestamp)
            if confirmed.utcoffset() is None:
                raise ValueError("Confirmation timestamp must be timezone-aware")
            if key in facts and now - confirmed > max_age:
                expired.append(key)
        if expired:
            content = self.read_text(user_id)
            for key in expired:
                content = re.sub(rf"^- {re.escape(key)}:.*(?:\n|$)", "", content, flags=re.MULTILINE)
                del timestamps[key]
            self.write_text(user_id, content)
            self._write_confirmations(user_id, timestamps)
        return expired


def extract_profile_candidates(message: str) -> dict[str, tuple[str, float]]:
    """Assign conservative heuristic confidence to extracted facts by sentence."""
    candidates: dict[str, tuple[str, float]] = {}
    for sentence in split_sentences(message):
        uncertain = re.search(
            r"\b(?:có thể|có lẽ|hình như|dường như|chưa chắc|không chắc|"
            r"có khả năng|giả sử)\b",
            sentence,
            flags=re.IGNORECASE,
        )
        confidence = 0.4 if uncertain else 0.95
        for key, value in extract_profile_updates(sentence).items():
            if key not in candidates or confidence >= candidates[key][1]:
                candidates[key] = (value, confidence)
    return candidates


def extract_profile_updates(message: str) -> dict[str, str]:
    """Extract a small set of stable, structured profile facts."""
    updates: dict[str, str] = {}

    for sentence in split_sentences(message):
        lowered = sentence.casefold()
        if "?" in sentence or "là gì" in lowered or "con gì" in lowered or "nơi đi họp" in lowered:
            continue

        name = re.search(r"\b(?:tên(?: mình)?|mình tên)\s+là\s+([^,.!?]+)", sentence, re.IGNORECASE)
        if name:
            updates["name"] = normalize_text(name.group(1))

        for location, location_index in find_known_locations(sentence):
            escaped = re.escape(location)
            positive = re.search(
                rf"(?:sống\s+ở|ở|cư trú\s+ở)\s+(?:hiện\s+)?(?:tại\s+)?{escaped}\b|"
                rf"(?:hiện|đang)\s+ở\s+{escaped}\b|"
                rf"làm việc\s+ở\s+{escaped}\b|"
                rf"nơi ở(?: hiện tại)?\s+(?:là|đã cập nhật.*?sang)\s+{escaped}\b",
                sentence,
                re.IGNORECASE,
            )
            clause_start = max(sentence.rfind(",", 0, location_index), sentence.rfind(";", 0, location_index)) + 1
            clause_prefix = sentence[clause_start:location_index]
            if positive and not re.search(r"\b(?:không|chỉ|đi họp|bay ra)\b", clause_prefix, re.IGNORECASE):
                updates["location"] = location

        profession_pattern = re.compile(
            r"(?:\bmình\s+(?:đang\s+)?làm(?! việc)|\bchuyển\s+sang|"
            r"\bnghề nghiệp(?: hiện tại)?(?: của mình)?\s+(?:thì\s+)?(?:vẫn\s+)?là|"
            r"\bnghề của mình(?: hiện tại)?\s+(?:thì\s+)?(?:vẫn\s+)?là)"
            r"\s+(?:a\s+|an\s+)?([A-Za-z][A-Za-z0-9+#./ -]*?)"
            r"(?=\s+(?:cho|với|ở|tại|và|nhưng|không|nữa)\b|[,;.!?]|$)",
            re.IGNORECASE,
        )
        for profession in profession_pattern.finditer(sentence):
            prefix = sentence[:profession.start()].rsplit(",", 1)[-1].casefold()
            value = normalize_text(profession.group(1)).strip(" -")
            if (
                value
                and "không còn" not in prefix
                and "chỉ là" not in prefix
                and "câu đùa" not in lowered
            ):
                updates["profession"] = value

        drink = re.search(
            r"(?:đồ uống yêu thích(?: của mình)? là|mình thích uống|mình vẫn uống)\s+([^,.!?]+)",
            sentence,
            re.IGNORECASE,
        )
        if drink:
            updates["favorite_drink"] = normalize_text(drink.group(1)).rstrip(".")

        food = re.search(r"món ăn yêu thích(?: của mình)? là\s+([^,.!?]+)", sentence, re.IGNORECASE)
        if food:
            updates["favorite_food"] = normalize_text(food.group(1)).rstrip(".")

        pet = re.search(r"\bnuôi\s+(?:một\s+bé\s+)?([A-Za-zÀ-ỹ][A-Za-zÀ-ỹ0-9 -]*)", sentence, re.IGNORECASE)
        if pet and "không nuôi" not in lowered:
            updates["pet"] = normalize_text(pet.group(1)).strip(" .")

        if "trả lời" in lowered and any(
            marker in lowered for marker in ("ngắn gọn", "bullet", "ví dụ", "trade-off", "tradeoff")
        ):
            style = []
            if re.search(r"\d+\s*bullet", lowered):
                style.append(re.search(r"\d+\s*bullet", lowered).group(0))
            if "ngắn gọn" in lowered:
                style.append("ngắn gọn")
            if "ví dụ thực chiến" in lowered or "ví dụ thực tế" in lowered:
                style.append("có ví dụ thực chiến")
            elif "ví dụ" in lowered:
                style.append("có ví dụ")
            if "trade-off" in lowered or "tradeoff" in lowered:
                style.append("ưu tiên trade-off")
            if style:
                updates["response_style"] = "; ".join(dict.fromkeys(style))

        if "mình thích" in lowered and any(word in lowered for word in ("python", "mlops", "ai ứng dụng", "rag")):
            updates["interests"] = sentence

    return updates


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Summarize old text while retaining extracted profile facts across compactions."""
    prior_summary = " ".join(
        message.get("content", "") for message in messages if message.get("role") == "summary"
    )
    text_messages = [message for message in messages if message.get("role") != "summary"]
    facts: dict[str, str] = {}
    for key, value in re.findall(r"(?:^|\s| \| )([a-z_]+):\s*([^|]+)", prior_summary):
        if key in PROFILE_FIELDS and value.strip():
            facts[key] = value.strip()
    facts.update(extract_profile_updates(prior_summary + " " + " ".join(
        message.get("content", "") for message in text_messages
    )))
    lines = [f"{key}: {value}" for key, value in facts.items()]
    if not lines:
        snippets = [
            normalize_text(message.get("content", ""))[:120]
            for message in text_messages
            if normalize_text(message.get("content", ""))
        ]
        lines = list(dict.fromkeys(snippets[-max_items:]))
    return " | ".join(lines[:max_items])


@dataclass
class CompactMemoryManager:
    """TODO CP1: implement compact memory for long threads.

    Goal:
    - Keep recent messages in full
    - When the thread grows too large, move older content into a summary
    - Track how many compactions happened for benchmarking
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self.state.setdefault(
            thread_id, {"messages": [], "summary": "", "compactions": 0}
        )
        messages = thread["messages"]
        messages.append({"role": role, "content": content})
        combined = str(thread["summary"]) + " " + " ".join(item["content"] for item in messages)
        if estimate_tokens(combined) > self.threshold_tokens and len(messages) > self.keep_messages:
            split_at = len(messages) - max(0, self.keep_messages)
            old_messages = messages[:split_at]
            summary_input = []
            if thread["summary"]:
                summary_input.append({"role": "summary", "content": str(thread["summary"])})
            summary_input.extend(old_messages)
            thread["summary"] = summarize_messages(summary_input)
            thread["messages"] = messages[split_at:]
            thread["compactions"] = int(thread["compactions"]) + 1

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if thread is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": list(thread["messages"]),
            "summary": str(thread["summary"]),
            "compactions": int(thread["compactions"]),
        }

    def compaction_count(self, thread_id: str) -> int:
        return int(self.state.get(thread_id, {}).get("compactions", 0))

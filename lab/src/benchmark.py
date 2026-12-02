from __future__ import annotations

import argparse
import json
import tempfile
import time
from dataclasses import dataclass
from dataclasses import replace
from pathlib import Path
from typing import Any
import unicodedata

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Load a benchmark dataset and reject malformed top-level data."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError(f"Expected a JSON array of conversations in {path}")
    return data


def recall_points(answer: str, expected: list[str]) -> float:
    """Score normalized expected substrings: all, partial, or no facts recalled."""
    if not expected:
        return 0.0
    normalized_answer = unicodedata.normalize("NFC", answer or "").casefold()
    found = sum(
        1
        for item in expected
        if unicodedata.normalize("NFC", item).casefold() in normalized_answer
    )
    if found == len(expected):
        return 1.0
    return 0.5 if found else 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Offline proxy: 4 points for recall quality and 1 for a non-empty answer."""
    return 4.0 * recall_points(answer, expected) + (1.0 if answer.strip() else 0.0)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """TODO CP4: evaluate one agent over many conversations.

    Pseudocode:
    1. For each conversation: feed its turns, then immediately ask its recall questions.
    2. Track `agent tokens only`.
    3. Track `prompt tokens processed`.
    4. Give EVERY recall question its own fresh thread. Include those turns in token totals.
    5. Compute average recall and quality.
    6. Record memory file growth and compaction count.
    """

    user_ids = list(dict.fromkeys(str(item["user_id"]) for item in conversations))
    initial_memory = {user_id: agent.memory_file_size(user_id) for user_id in user_ids}
    recall_scores: list[float] = []
    quality_scores: list[float] = []
    touched_threads: set[str] = set()
    agent_tokens = 0
    prompt_tokens = 0

    def run_turn(user_id: str, thread_id: str, text: str) -> str:
        nonlocal agent_tokens, prompt_tokens
        previous_tokens = agent.token_usage(thread_id)
        previous_prompt = agent.prompt_token_usage(thread_id)
        result = agent.reply(user_id, thread_id, text)
        if not isinstance(result, dict) or not isinstance(result.get("response"), str):
            raise TypeError("Agent reply must return a dict containing a string 'response'.")
        agent_tokens += agent.token_usage(thread_id) - previous_tokens
        prompt_tokens += agent.prompt_token_usage(thread_id) - previous_prompt
        touched_threads.add(thread_id)
        return result["response"]

    for conversation in conversations:
        user_id = str(conversation["user_id"])
        conversation_id = str(conversation["id"])
        training_thread = f"{conversation_id}:training"
        for turn in conversation.get("turns", []):
            run_turn(user_id, training_thread, str(turn))
        for index, recall in enumerate(conversation.get("recall_questions", [])):
            thread_id = f"{conversation_id}:recall:{index}"
            answer = run_turn(user_id, thread_id, str(recall["question"]))
            expected = [str(item) for item in recall.get("expected_contains", [])]
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    denominator = len(recall_scores)
    recall_score = sum(recall_scores) / denominator if denominator else 0.0
    response_quality = sum(quality_scores) / denominator if denominator else 0.0
    memory_growth = sum(
        max(0, agent.memory_file_size(user_id) - initial_memory[user_id])
        for user_id in user_ids
    )
    compactions = sum(agent.compaction_count(thread_id) for thread_id in touched_threads)
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=agent_tokens,
        prompt_tokens_processed=prompt_tokens,
        recall_score=recall_score,
        response_quality=response_quality,
        memory_growth_bytes=memory_growth,
        compactions=compactions,
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Format benchmark rows as a Markdown table."""
    headers = (
        "Agent",
        "Agent tokens only",
        "Prompt tokens processed",
        "Cross-session recall",
        "Response quality",
        "Memory growth (bytes)",
        "Compactions",
    )
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                (
                    row.agent_name,
                    str(row.agent_tokens_only),
                    str(row.prompt_tokens_processed),
                    f"{row.recall_score:.3f}",
                    f"{row.response_quality:.2f}",
                    str(row.memory_growth_bytes),
                    str(row.compactions),
                )
            )
            + " |"
        )
    return "\n".join(lines)


def main() -> None:
    """TODO CP4: run both benchmark suites.

    Required benchmark sections:
    - Standard benchmark from `lab/raw-data/conversations.json`
    - Long-context stress benchmark from `lab/raw-data/advanced_long_context.json`

    Compare:
    - Baseline
    - Advanced

    Keep the same output columns as listed in README.md:
    - Agent tokens only
    - Prompt tokens processed
    - Cross-session recall
    - Response quality
    - Memory growth (bytes)
    - Compactions
    """

    config = load_config(Path(__file__).resolve().parents[2])

    suites = (
        ("Standard benchmark", config.data_dir / "conversations.json"),
        ("Long-context stress benchmark", config.data_dir / "advanced_long_context.json"),
    )
    for title, dataset_path in suites:
        conversations = load_conversations(dataset_path)
        with tempfile.TemporaryDirectory(prefix="memory-lab-") as temp_dir:
            suite_config = replace(config, state_dir=Path(temp_dir))
            rows = [
                run_agent_benchmark(
                    "Baseline",
                    BaselineAgent(suite_config, force_offline=True),
                    conversations,
                    suite_config,
                ),
                run_agent_benchmark(
                    "Advanced",
                    AdvancedAgent(suite_config, force_offline=True),
                    conversations,
                    suite_config,
                ),
            ]
        print(f"## {title}\n")
        print(format_rows(rows))
        print()


def live_demo() -> None:
    """Compare offline and live responses using synthetic facts and isolated state."""
    config = load_config(Path(__file__).resolve().parents[2])
    if not config.live_mode:
        raise RuntimeError("Live mode is disabled; configure a local provider before using --live-demo.")
    training = "Mình tên là Lan Anh. Mình đang sống ở Nha Trang."
    question = "Mình tên gì và đang sống ở đâu?"
    expected = ["Lan Anh", "Nha Trang"]
    print(f"Provider: {config.model.provider}; model: {config.model.model_name}")
    print("Synthetic input only; scores use substring matching and tokens are estimates.")
    print(f"Training: {training}")
    print(f"Question: {question}")
    for mode in ("offline", "live"):
        with tempfile.TemporaryDirectory(prefix=f"memory-lab-{mode}-") as temp_dir:
            demo_config = replace(config, state_dir=Path(temp_dir))
            offline = mode == "offline"
            started = time.perf_counter()
            writer = AdvancedAgent(demo_config, force_offline=offline)
            writer.reply("demo", "training", training)
            reader = AdvancedAgent(demo_config, force_offline=offline)
            result = reader.reply("demo", "recall", question)
            elapsed = time.perf_counter() - started
            if result.get("mode") != mode:
                raise RuntimeError(f"Expected {mode} mode, got {result.get('mode')!r}")
            score = recall_points(result["response"], expected)
            tokens = writer.token_usage("training") + reader.token_usage("recall")
            prompt = writer.prompt_token_usage("training") + reader.prompt_token_usage("recall")
            print(f"\n{mode.upper()}: {result['response']}")
            print(f"Recall: {score:.1f}; agent tokens: {tokens}; prompt tokens: {prompt}; elapsed: {elapsed:.2f}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run offline benchmarks or the optional live demo.")
    parser.add_argument("--live-demo", action="store_true", help="Compare offline and configured live model.")
    args = parser.parse_args()
    if args.live_demo:
        live_demo()
    else:
        main()

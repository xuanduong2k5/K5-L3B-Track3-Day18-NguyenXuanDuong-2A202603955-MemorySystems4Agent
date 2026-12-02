from __future__ import annotations

from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore


def make_config(tmp_path: Path):
    """TODO CP5: build an isolated config for tests."""

    config = load_config(tmp_path)
    config.state_dir = tmp_path / "runtime"
    config.compact_threshold_tokens = 120
    config.compact_keep_messages = 2
    return config


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """TODO CP5: verify `User.md` can be created, updated, and edited."""

    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("student") == ""
    path = store.write_text("student", "# Profile\n- location: Huế\n")
    assert path.exists()
    assert store.edit_text("student", "Huế", "Đà Nẵng")
    assert store.read_text("student") == "# Profile\n- location: Đà Nẵng\n"
    assert not store.edit_text("student", "unknown", "replacement")
    assert store.file_size("student") == path.stat().st_size


def test_compact_trigger(tmp_path: Path) -> None:
    """TODO CP5: verify long threads trigger compaction."""

    manager = CompactMemoryManager(threshold_tokens=50, keep_messages=2)
    manager.append("thread-a", "user", "Mình tên là An.")
    for index in range(8):
        manager.append("thread-a", "user", "Bối cảnh dài để kiểm tra compact. " * 12 + str(index))
    context = manager.context("thread-a")
    assert manager.compaction_count("thread-a") > 0
    assert len(context["messages"]) <= 2
    assert "An" in context["summary"]
    assert manager.compaction_count("thread-b") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """TODO CP5: verify advanced remembers across sessions and baseline does not."""

    config = make_config(tmp_path)
    advanced = AdvancedAgent(config, force_offline=True)
    baseline = BaselineAgent(config, force_offline=True)
    advanced.reply("student", "learn", "Mình tên là An. Mình đang sống ở Đà Nẵng.")
    baseline.reply("student", "learn", "Mình tên là An. Mình đang sống ở Đà Nẵng.")

    restarted = AdvancedAgent(config, force_offline=True)
    advanced_answer = restarted.reply("student", "fresh", "Mình tên gì và đang sống ở đâu?")["response"]
    baseline_answer = baseline.reply("student", "fresh", "Mình tên gì?")["response"]
    assert "An" in advanced_answer and "Đà Nẵng" in advanced_answer
    assert "An" not in baseline_answer

    restarted.reply("student", "correction", "Mình không còn ở Đà Nẵng, giờ mình chuyển sang sống ở Huế.")
    corrected = restarted.reply("student", "recall", "Hiện tại mình đang ở đâu?")["response"]
    assert "Huế" in corrected and "Đà Nẵng" not in corrected


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """TODO CP5: compare prompt load of baseline vs advanced on a long thread."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    for index in range(24):
        message = f"Turn {index}: " + "technical context grows over time. " * 12
        baseline.reply("reader", "long", message)
        advanced.reply("reader", "long", message)

    assert advanced.compaction_count("long") > 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long")

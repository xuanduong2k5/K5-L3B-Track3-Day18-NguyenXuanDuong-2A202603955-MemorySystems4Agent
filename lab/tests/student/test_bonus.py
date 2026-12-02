from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import agent_advanced
import benchmark
from agent_advanced import AdvancedAgent
from config import load_config
from memory_store import UserProfileStore, estimate_tokens


def test_confidence_threshold_controls_profile_updates(tmp_path):
    config = load_config(tmp_path)
    config.confidence_threshold = 0.7
    agent = AdvancedAgent(config, force_offline=True)
    agent.reply("person", "learn", "Mình đang sống ở Huế.")
    agent.reply("person", "learn", "Có thể mình đang sống ở Nha Trang.")
    assert agent.profile_store.facts("person")["location"] == "Huế"
    assert "Huế" in agent.reply("person", "recall", "Mình đang ở đâu?")["response"]

    config.confidence_threshold = 0.4
    agent.reply("person", "learn", "Có thể mình đang sống ở Nha Trang.")
    assert agent.profile_store.facts("person")["location"] == "Nha Trang"
    agent.reply("person", "learn", "Mình đang sống ở Đà Nẵng.")
    assert agent.profile_store.facts("person")["location"] == "Đà Nẵng"


def test_confidence_validation(tmp_path):
    config = load_config(tmp_path)
    config.confidence_threshold = float("nan")
    with pytest.raises(ValueError, match="confidence_threshold"):
        AdvancedAgent(config, force_offline=True)


def test_decay_requires_opt_in_and_respects_reconfirmation_and_restart(tmp_path):
    config = load_config(tmp_path)
    agent = AdvancedAgent(config, force_offline=True)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    agent.clock = lambda: now
    agent.reply("person", "learn", "Mình tên là An.")
    agent.enable_decay(timedelta(days=30))
    agent.reply("person", "learn", "Mình đang sống ở Huế.")
    now += timedelta(days=20)
    agent.reply("person", "confirm", "Mình đang sống ở Huế.")
    now += timedelta(days=20)

    restarted = AdvancedAgent(config, force_offline=True)
    restarted.clock = lambda: now
    restarted.enable_decay(timedelta(days=30))
    assert "Huế" in restarted.reply("person", "fresh", "Mình đang ở đâu?")["response"]
    now += timedelta(days=11)
    answer = restarted.reply("person", "new", "Mình đang ở đâu?")["response"]
    assert "Huế" not in answer
    assert restarted.profile_store.facts("person")["name"] == "An"


def test_decay_metadata_is_user_isolated_and_validated(tmp_path):
    store = UserProfileStore(tmp_path / "profiles")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.upsert_fact("a", "location", "Huế", confirmed_at=now)
    store.upsert_fact("b", "location", "Nha Trang", confirmed_at=now)
    assert store.decay_facts("a", now + timedelta(days=31), timedelta(days=30)) == ["location"]
    assert store.facts("a") == {}
    assert store.facts("b")["location"] == "Nha Trang"
    with pytest.raises(ValueError):
        store.decay_facts("b", datetime(2026, 1, 1), timedelta(days=30))


def test_update_without_decay_clears_old_expiration_metadata(tmp_path):
    store = UserProfileStore(tmp_path / "profiles")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.upsert_fact("a", "location", "Huế", confirmed_at=now)
    store.upsert_fact("a", "location", "Đà Nẵng")
    assert store.decay_facts("a", now + timedelta(days=31), timedelta(days=30)) == []
    assert store.facts("a")["location"] == "Đà Nẵng"


def test_live_mode_uses_provider_and_profile_without_network(tmp_path, monkeypatch):
    config = load_config(tmp_path)
    config.live_mode = True
    calls = []

    class FakeModel:
        def invoke(self, messages):
            calls.append(messages)
            return "Tên của bạn là An."

    def build(configured_model):
        assert configured_model is config.model
        return FakeModel()

    monkeypatch.setattr(agent_advanced, "build_chat_model", build)
    agent = AdvancedAgent(config)
    result = agent.reply("person", "learn", "Mình tên là An.")
    assert result["mode"] == "live"
    assert result["response"] == "Tên của bạn là An."
    assert "name: An" in calls[0][0][1]
    assert calls[0][-1] == ("human", "Mình tên là An.")
    assert agent.token_usage("learn") > 0
    expected_prompt = "\n".join(f"{role}: {text}" for role, text in calls[0])
    assert agent.prompt_token_usage("learn") == estimate_tokens(expected_prompt)

    offline = AdvancedAgent(config, force_offline=True)
    assert offline.reply("person", "fresh", "Mình tên gì?")["mode"] == "offline"
    assert len(calls) == 1


def test_live_model_errors_are_not_silently_replaced(tmp_path, monkeypatch):
    config = load_config(tmp_path)
    config.live_mode = True

    class FailingModel:
        def invoke(self, messages):
            raise RuntimeError("model unavailable")

    monkeypatch.setattr(agent_advanced, "build_chat_model", lambda config: FailingModel())
    agent = AdvancedAgent(config)
    with pytest.raises(RuntimeError, match="model unavailable"):
        agent.reply("person", "learn", "Xin chào")
    assert agent.compact_memory.context("learn")["messages"] == []
    assert agent.token_usage("learn") == 0


def test_live_demo_compares_modes_using_isolated_profiles(tmp_path, monkeypatch, capsys):
    config = load_config(tmp_path)
    config.live_mode = True
    monkeypatch.setattr(benchmark, "load_config", lambda *args: config)

    class FakeModel:
        def invoke(self, messages):
            return "Lan Anh sống ở Nha Trang."

    monkeypatch.setattr(agent_advanced, "build_chat_model", lambda config: FakeModel())
    benchmark.live_demo()
    output = capsys.readouterr().out
    assert "OFFLINE:" in output and "LIVE:" in output
    assert output.count("Recall: 1.0") == 2
    assert not list(config.state_dir.rglob("User.md"))

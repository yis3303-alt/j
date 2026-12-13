import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app import analyzer
from app.analyzer import score_news


def test_urgent():
    score, level = score_news("Emergency rate decision")
    assert score >= 80 and level == "breaking"


def test_digest():
    assert score_news("Company expands office")[1] == "digest"


@pytest.mark.parametrize(
    "headline",
    [
        "Software awards announced",
        "New warehouse opens",
        "Offices are staffed",
        "FedEx fleet expansion",
        "A warm winter",
    ],
)
def test_english_keywords_must_match_words(headline):
    assert score_news(headline) == (35, "digest")


@pytest.mark.parametrize(
    ("headline", "score"),
    [
        ("New sanctions announced", 90),
        ("Attacks disrupt supply", 90),
        ("Fed降息", 70),
        ("Interest rates on hold", 70),
        ("原油供应紧急事件", 90),
    ],
)
def test_alert_keywords(headline, score):
    assert score_news(headline)[0] == score


def test_demo_never_sends_headlines_for_translation(monkeypatch):
    monkeypatch.setattr(analyzer.settings, "openai_api_key", "test-only")
    client = MagicMock()
    monkeypatch.setattr(analyzer, "AsyncOpenAI", client)
    result = asyncio.run(
        analyzer.enrich(
            {
                "title": "[SIMULATED] Oil supply",
                "entitlement": "simulated",
                "title_zh": "【模拟数据】示例",
            }
        )
    )
    client.assert_not_called()
    assert result["title_zh"] == "【模拟数据】示例"


@pytest.mark.parametrize("content", ["not-json", "[]", None, '{"summary_zh": ""}'])
def test_invalid_translation_preserves_metadata(monkeypatch, content):
    monkeypatch.setattr(analyzer.settings, "openai_api_key", "test-only")
    client = MagicMock()
    monkeypatch.setattr(analyzer, "AsyncOpenAI", client)
    api = client.return_value.__aenter__.return_value
    choice = SimpleNamespace(message=SimpleNamespace(content=content))
    api.chat.completions.create = AsyncMock(return_value=SimpleNamespace(choices=[choice]))
    item = {"title": "Sample headline", "entitlement": "metadata_only"}
    result = asyncio.run(analyzer.enrich(item))
    assert result["title_zh"] == "Sample headline"
    assert result["summary_zh"] == "当前仅显示新闻元数据。"
    api.chat.completions.create.assert_awaited_once()

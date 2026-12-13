import asyncio
import json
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


@pytest.fixture
def client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(analyzer, "AsyncOpenAI", client)
    monkeypatch.setattr(
        analyzer,
        "settings",
        SimpleNamespace(ai_provider="openai", openai_api_key="openai-test-only", openai_model="mock-openai"),
    )
    return client


def mock_completion(client, content):
    api = client.return_value.__aenter__.return_value
    choice = SimpleNamespace(message=SimpleNamespace(content=content))
    api.chat.completions.create = AsyncMock(return_value=SimpleNamespace(choices=[choice]))
    return api.chat.completions.create


@pytest.mark.parametrize("provider", ["gemini", "openai"])
def test_demo_never_sends_headlines_for_translation(client, provider):
    analyzer.settings.ai_provider = provider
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


@pytest.mark.parametrize("provider", ["gemini", "openai"])
def test_disallowed_feed_keeps_local_scoring_without_ai(client, provider):
    analyzer.settings.ai_provider = provider
    item = {"title": "Emergency", "entitlement": "metadata_only"}
    result = asyncio.run(analyzer.enrich(item, allow_ai=False))
    client.assert_not_called()
    assert result["title_zh"] == "Emergency"
    assert result["impact_score"] == 90


@pytest.mark.parametrize(
    ("provider", "api_key", "model"),
    [("unknown", "unused", "unused"), ("gemini", " ", "mock"), ("gemini", "mock", "")],
)
def test_unavailable_provider_does_not_fall_back_to_openai(client, provider, api_key, model):
    analyzer.settings.ai_provider = provider
    analyzer.settings.gemini_api_key = api_key
    analyzer.settings.gemini_model = model
    result = asyncio.run(analyzer.enrich({"title": "Headline", "entitlement": "metadata_only"}))
    assert result["title_zh"] == "Headline"
    client.assert_not_called()


@pytest.mark.parametrize("provider", ["gemini", "openai"])
def test_selected_provider_receives_only_the_headline(monkeypatch, client, provider):
    if provider == "gemini":
        monkeypatch.setattr(
            analyzer,
            "settings",
            SimpleNamespace(
                ai_provider="gemini", gemini_api_key="gemini-test-only", gemini_model="mock-gemini"
            ),
        )
    create = mock_completion(client, '{"title_zh":" 市场收盘 ","summary_zh":" 市场今日收盘。 "}')
    item = {"title": "Markets close", "url": "https://publisher.test/private", "entitlement": "metadata_only"}
    result = asyncio.run(analyzer.enrich(item))
    assert result["title_zh"] == "市场收盘"
    assert result["summary_zh"] == "市场今日收盘。"
    options = client.call_args.kwargs
    assert options["api_key"] == f"{provider}-test-only"
    if provider == "gemini":
        assert options["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai/"
    else:
        assert "base_url" not in options
    create.assert_awaited_once()
    request = create.await_args.kwargs
    assert request["model"] == f"mock-{provider}"
    assert json.loads(request["messages"][1]["content"]) == {"headline": "Markets close"}
    assert item["url"] not in str(request)
    assert options["api_key"] not in str(request)


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "[]",
        None,
        '{"summary_zh": ""}',
        '{"title_zh":"部分结果","summary_zh":null}',
        '{"title_zh":"标题","summary_zh":"摘要","impact_score":90}',
        '{"title_zh":"标题","summary_zh":"[点击](https://fake.test/)"}',
        '{"title_zh":"标题","summary_zh":"<@all>"}',
        '{"title_zh":"标题","summary_zh":"openai-test-only"}',
    ],
)
def test_invalid_translation_preserves_metadata(client, content):
    create = mock_completion(client, content)
    item = {"title": "Sample headline", "entitlement": "metadata_only"}
    result = asyncio.run(analyzer.enrich(item))
    assert result["title_zh"] == "Sample headline"
    assert result["summary_zh"] == "当前仅显示新闻元数据。"
    assert result["impact_score"] == 35
    create.assert_awaited_once()


def test_provider_error_omits_secrets_and_keeps_metadata(client, capsys):
    create = mock_completion(client, None)
    create.side_effect = analyzer.OpenAIError("upstream request failed with openai-test-only")
    result = asyncio.run(analyzer.enrich({"title": "Headline", "entitlement": "metadata_only"}))
    assert result["title_zh"] == "Headline"
    assert result["summary_zh"] == "当前仅显示新闻元数据。"
    captured = capsys.readouterr()
    assert "openai-test-only" not in captured.out + captured.err + str(result)

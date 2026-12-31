"""OpenRouter provider tests. No test uses the network."""

import asyncio
import json

import pytest

from elara_agent import llm, openrouter
from elara_agent.schemas import BriefDraft

DRAFT = {
    "brief": {
        "client_name": "Testco", "what_client_sells": "Leather", "buyer_types": [], "products": [],
        "countries": [], "company_size": "any", "roles_to_contact": [], "exclude": [],
        "number_wanted": 5, "notes": "",
    },
    "questions": [],
}


def body(content: str) -> dict:
    return {
        "model": "some/model:free",
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0},
    }


def test_defaults_are_free_and_private():
    request = openrouter.build_request(BriefDraft, "sys", "usr", 1000)
    assert request["models"] and all(m.endswith(":free") for m in request["models"])
    assert request["provider"]["data_collection"] == "deny"


def test_schema_is_strict_at_every_level():
    schema = openrouter.strict_schema(BriefDraft)
    for obj in (schema, schema["$defs"]["Brief"]):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])


def test_fenced_json_is_accepted():
    reply = openrouter.read_reply(200, body("```json\n" + json.dumps(DRAFT) + "\n```"))
    assert openrouter.validate(reply, BriefDraft).brief.client_name == "Testco"


@pytest.mark.parametrize("text", ["", "Sorry, no.", '{"brief": {}}'])
def test_bad_output_gives_a_clear_error(text):
    with pytest.raises(openrouter.OpenRouterError):
        openrouter.validate(openrouter.read_reply(200, body(text)), BriefDraft)


@pytest.mark.parametrize(
    "status, data, expected",
    [
        (401, {"error": {"code": 401, "message": "x"}}, "OPENROUTER_API_KEY"),
        (200, {"error": {"code": 429, "message": "x"}}, "limit"),  # an error inside a 200
        (404, {"error": {"code": 404, "message": "x"}}, "ALLOW_DATA_COLLECTION"),
    ],
)
def test_errors_say_what_to_do(status, data, expected):
    with pytest.raises(openrouter.OpenRouterError, match=expected):
        openrouter.read_reply(status, data)


def test_parse_uses_openrouter_and_logs_the_call_even_if_the_answer_is_bad(conn, monkeypatch):
    replies = [json.dumps(DRAFT), "not json"]

    async def fake(*args):
        return openrouter.read_reply(200, body(replies.pop(0)))

    monkeypatch.setattr(llm.settings, "provider", "openrouter")
    monkeypatch.setattr(openrouter, "complete", fake)

    def call():
        return asyncio.run(llm.parse(conn, output=BriefDraft, system="s", user="u", purpose="brief", chat="c"))

    assert call().brief.number_wanted == 5
    with pytest.raises(openrouter.OpenRouterError):
        call()
    rows = conn.execute("SELECT model, input_tokens, cost_usd FROM llm_calls").fetchall()
    assert [tuple(r) for r in rows] == [("some/model:free", 100, 0)] * 2


def test_busy_host_is_retried_but_own_limit_is_not(monkeypatch):
    calls = []
    busy = {"error": {"code": 429, "message": "x", "metadata": {"provider_name": "Host"}}}
    answers = [busy, body("{}"), {"error": {"code": 429, "message": "daily limit"}}]

    async def fake(*args):
        calls.append(1)
        return openrouter.read_reply(200, answers.pop(0))

    monkeypatch.setattr(openrouter, "_send", fake)
    monkeypatch.setattr(openrouter, "BUSY_WAITS", (0, 0))
    assert asyncio.run(openrouter.complete(BriefDraft, "s", "u", 10)).text == "{}"
    assert len(calls) == 2
    with pytest.raises(openrouter.OpenRouterError, match="50 a day"):
        asyncio.run(openrouter.complete(BriefDraft, "s", "u", 10))
    assert len(calls) == 3


def test_missing_key_message_names_the_right_key(monkeypatch):
    monkeypatch.setattr(llm.settings, "provider", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert "OPENROUTER_API_KEY" in llm.missing_key()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-value")
    assert llm.missing_key() is None

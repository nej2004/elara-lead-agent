"""OpenRouter as a stand-in for Claude, so the chat can be tested on free models.

Used only when ELARA_PROVIDER=openrouter. Results show that the app works, not how
good Claude's briefs are.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .config import settings

T = TypeVar("T", bound=BaseModel)

URL = "https://openrouter.ai/api/v1/chat/completions"
BUSY_WAITS = (10, 30, 60, 120)  # seconds before each retry when a free host is busy


class OpenRouterError(RuntimeError):
    """A failed call, with a message fit to show in the chat."""


class AccountProblem(OpenRouterError):
    """The key, balance or daily limit stops every call, so a run should pause."""


class HostBusy(OpenRouterError):
    """The model's host is overloaded; worth retrying. Not the account's own limit."""


@dataclass
class Reply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float  # what OpenRouter charged; 0 for free models


def strict_schema(output: type[BaseModel]) -> dict:
    """The model's JSON schema with every object closed and every field required."""

    def close(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for child in node.values():
                close(child)
        elif isinstance(node, list):
            for child in node:
                close(child)

    schema = output.model_json_schema()
    close(schema)
    return schema


def build_request(output: type[BaseModel], system: str, user: str, max_tokens: int) -> dict:
    return {
        "models": settings.openrouter_models,  # tried in order if one is busy or down
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": output.__name__, "strict": True, "schema": strict_schema(output)},
        },
        "provider": {
            "require_parameters": True,
            "data_collection": "allow" if settings.openrouter_allow_data_collection else "deny",
        },
    }


def explain_error(status: int, detail: str) -> str:
    hints = {
        401: "OpenRouter rejected the key. Check OPENROUTER_API_KEY in .env.",
        402: "OpenRouter says the account's balance is too low for this request.",
        429: "The free model's limit was reached (20 requests a minute and 50 a day on a free account). "
        "Wait a minute, or try again tomorrow if the daily limit is used up.",
    }
    hint = hints.get(status)
    if status == 404:
        hint = "OpenRouter found no host for these models that fits the settings."
        if not settings.openrouter_allow_data_collection:
            hint += (
                " The app only uses hosts that don't store or train on prompts. For a test with made-up data, "
                "set ELARA_OPENROUTER_ALLOW_DATA_COLLECTION=true in .env and restart."
            )
    return f"{hint or 'OpenRouter returned an error.'} (HTTP {status}: {detail[:300]})"


def read_reply(status: int, data: dict) -> Reply:
    """Turn a response body into a Reply. OpenRouter can also put an error in a 200 response."""
    error = data.get("error")
    if status != 200 or error:
        error = error if isinstance(error, dict) else {"message": str(error or "no details")}
        code = error.get("code")
        if code == 429 and (error.get("metadata") or {}).get("provider_name"):
            raise HostBusy(
                "The free model is busy right now; this is not your own daily limit. Try again in a few minutes, "
                "or set other models in ELARA_OPENROUTER_MODELS."
            )
        code = code if isinstance(code, int) else status
        message = str(error.get("message"))
        if code == 429 and "per-min" in message:
            raise HostBusy("OpenRouter's limit of 20 free requests a minute was reached. Wait a minute and try again.")
        kind = AccountProblem if code in (401, 402, 429) else OpenRouterError
        raise kind(explain_error(code, message))
    choices = data.get("choices") or []
    if not choices:
        raise OpenRouterError("OpenRouter returned an empty reply. Please try again.")
    usage = data.get("usage") or {}
    return Reply(
        text=choices[0].get("message", {}).get("content") or "",
        model=data.get("model") or settings.openrouter_models[0],
        input_tokens=usage.get("prompt_tokens") or 0,
        output_tokens=usage.get("completion_tokens") or 0,
        cost_usd=float(usage.get("cost") or 0),
    )


def validate(reply: Reply, output: type[T]) -> T:
    """Check the reply against the schema. Free models sometimes wrap JSON in a code fence."""
    text = reply.text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise OpenRouterError(f"{reply.model} didn't return the expected format. Please try again.")
    try:
        return output.model_validate_json(text[start : end + 1])
    except ValidationError as exc:
        raise OpenRouterError(f"{reply.model} returned an incomplete answer. Please try again.") from exc


async def complete(output: type[BaseModel], system: str, user: str, max_tokens: int) -> Reply:
    for wait in BUSY_WAITS:
        try:
            return await _send(output, system, user, max_tokens)
        except HostBusy:
            await asyncio.sleep(wait)
    return await _send(output, system, user, max_tokens)


async def _send(output: type[BaseModel], system: str, user: str, max_tokens: int) -> Reply:
    headers = {"Authorization": f"Bearer {os.getenv('OPENROUTER_API_KEY', '').strip()}"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20)) as http:
        try:
            response = await http.post(URL, headers=headers, json=build_request(output, system, user, max_tokens))
        except httpx.TimeoutException as exc:
            raise OpenRouterError("OpenRouter took too long to answer. Please try again.") from exc
        except httpx.HTTPError as exc:
            raise OpenRouterError(f"Couldn't reach OpenRouter ({type(exc).__name__}).") from exc
    try:
        data = response.json()
    except ValueError:
        data = {"error": {"message": response.text or "no details"}}
    return read_reply(response.status_code, data)

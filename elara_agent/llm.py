"""Typed Claude calls with token and cost logging (R13).

Uses the official Anthropic SDK's structured outputs (`messages.parse` with a
Pydantic model), so every call returns a validated object. For testing without a
Claude key, ELARA_PROVIDER=openrouter sends the same calls to OpenRouter instead.
"""

from __future__ import annotations

import os
import sqlite3
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from . import openrouter
from .config import settings

T = TypeVar("T", bound=BaseModel)

_client: anthropic.AsyncAnthropic | None = None


class ClaudeRefused(RuntimeError):
    """Claude declined the request (stop_reason == 'refusal')."""


def missing_key() -> str | None:
    """A message for the chat if the chosen provider has no key, else None."""
    name = "OPENROUTER_API_KEY" if settings.provider == "openrouter" else "ANTHROPIC_API_KEY"
    if os.getenv(name, "").strip():
        return None
    return f"No API key found. Open `.env`, paste your key after `{name}=`, save, and restart the chat."


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY from the environment / .env
    return _client


def cost_usd(model: str, usage) -> float:
    price_in, price_out = settings.price_for(model)
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    # Cache reads bill at a tenth of the input price, cache writes at 1.25x.
    total = (
        usage.input_tokens * price_in
        + cache_read * price_in * 0.1
        + cache_write * price_in * 1.25
        + usage.output_tokens * price_out
    )
    return total / 1_000_000


def log_call(conn: sqlite3.Connection, *, chat: str, run: int | None, purpose: str, model: str, usage) -> float:
    cost = cost_usd(model, usage)
    _save_call(
        conn, chat, run, purpose, model, usage.input_tokens, usage.output_tokens,
        getattr(usage, "cache_read_input_tokens", 0) or 0,
        getattr(usage, "cache_creation_input_tokens", 0) or 0,
        cost,
    )
    return cost


def _save_call(conn: sqlite3.Connection, *values) -> None:
    conn.execute(
        "INSERT INTO llm_calls (chat, run, purpose, model, input_tokens, output_tokens, "
        "cache_read_tokens, cache_write_tokens, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        values,
    )
    conn.commit()


def chat_cost(conn: sqlite3.Connection, chat: str) -> float:
    return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM llm_calls WHERE chat = ?", (chat,)).fetchone()["c"]


async def parse(
    conn: sqlite3.Connection,
    *,
    output: type[T],
    system: str,
    user: str,
    purpose: str,
    strong: bool = True,
    chat: str = "",
    run: int | None = None,
    max_tokens: int = 16000,
) -> T:
    """One Claude call that returns a validated `output` object and logs its cost."""
    if settings.provider == "openrouter":
        reply = await openrouter.complete(output, system, user, max_tokens)
        _save_call(
            conn, chat, run, purpose, reply.model, reply.input_tokens, reply.output_tokens, 0, 0, reply.cost_usd
        )
        return openrouter.validate(reply, output)

    model = settings.model_strong if strong else settings.model_cheap
    response = await client().messages.parse(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_format=output,
    )
    log_call(conn, chat=chat, run=run, purpose=purpose, model=model, usage=response.usage)
    if response.stop_reason == "refusal":
        raise ClaudeRefused(f"Claude declined the {purpose} request.")
    if response.parsed_output is None:
        raise RuntimeError(f"Claude returned no {purpose} (stop reason: {response.stop_reason}).")
    return response.parsed_output

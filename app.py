"""Chainlit chat for the Elara lead agent.

Stage 1: uploads, reading documents, writing the brief, questions, and Confirm.
Run with:  uv run chainlit run app.py
"""

from __future__ import annotations

import asyncio
import logging
import os

import chainlit as cl

from elara_agent import db, intake, llm, memory
from elara_agent.intake import UploadedDoc
from elara_agent.memory import ClientMemory
from elara_agent.schemas import BriefDraft

log = logging.getLogger("elara")

WELCOME = """**Elara lead agent**

Tell me what leads you want and for which client, and drop in any documents you have:
a company profile, a report, or a list of leads you already know (PDF, Word, Excel, PowerPoint or CSV).

For example: *Find 50 European brands that make shoes or bags and buy finished leather, for Pakkar.*

I'll write a short brief, ask anything that's missing, and wait for you to confirm it."""


def _chat_id() -> str:
    return cl.context.session.id


def _cost_line(conn) -> str:
    return f"Claude cost in this chat so far: ${llm.chat_cost(conn, _chat_id()):.4f}"


@cl.on_chat_start
async def start() -> None:
    cl.user_session.set("conversation", [])  # list of (who, text)
    cl.user_session.set("docs", [])  # list[UploadedDoc], not yet saved
    cl.user_session.set("draft", None)  # BriefDraft | None
    cl.user_session.set("memory", None)  # ClientMemory | None
    await cl.Message(content=WELCOME).send()


async def _read_uploads(message: cl.Message) -> list[UploadedDoc]:
    files = [e for e in (message.elements or []) if getattr(e, "path", None)]
    if not files:
        return []
    docs: list[UploadedDoc] = []
    async with cl.Step(name="Reading documents", type="tool") as step:
        lines = []
        for f in files:
            try:
                doc = await asyncio.to_thread(intake.read_document, f.path, f.name)
            except Exception as exc:  # log and skip one bad file (R14)
                log.exception("Could not read %s", f.name)
                lines.append(f"- {f.name}: could not read it ({exc})")
                continue
            docs.append(doc)
            detail = f"{len(doc.text):,} characters"
            if doc.leads:
                detail += f", a lead list with {len(doc.leads)} companies"
            if doc.truncated:
                detail += " (cut to the first part; it is very long)"
            lines.append(f"- {doc.file_name}: {detail}")
        step.output = "\n".join(lines)
    return docs


def _load_memory_for(conn, text: str) -> ClientMemory | None:
    match = memory.find_client_in_text(conn, text)
    return memory.load_memory(conn, match[0]) if match else None


def _memory_note(mem: ClientMemory) -> str:
    bits = [f"I know **{mem.name}** from before"]
    if mem.latest_brief is not None:
        bits.append(f"brief version {mem.latest_version}")
    if mem.approved_rules:
        bits.append(f"{len(mem.approved_rules)} approved rules")
    bits.append(f"{mem.known_companies} companies already known or found")
    return ", ".join(bits) + ". I'll build on that and look only for new companies."


async def _brief(conn, conversation, docs, mem) -> BriefDraft:
    async with cl.Step(name="Writing the brief", type="llm") as step:
        draft = await intake.write_brief(conn, conversation, docs, mem, _chat_id())
        step.output = f"Brief for {draft.brief.client_name}, {len(draft.questions)} question(s)"
    return draft


@cl.on_message
async def on_message(message: cl.Message) -> None:
    if not os.getenv("ANTHROPIC_API_KEY"):
        await cl.Message(
            content="No Claude API key found. Copy `.env.example` to `.env`, add `ANTHROPIC_API_KEY`, and restart the chat."
        ).send()
        return

    conn = db.connect()
    conversation: list[tuple[str, str]] = cl.user_session.get("conversation")
    docs: list[UploadedDoc] = cl.user_session.get("docs")
    mem: ClientMemory | None = cl.user_session.get("memory")

    new_docs = await _read_uploads(message)
    docs.extend(new_docs)
    text = message.content.strip() or "(uploaded files without a message)"
    if new_docs:
        text += "\n[Uploaded: " + ", ".join(d.file_name for d in new_docs) + "]"
    conversation.append(("person", text))

    if mem is None:
        mem = _load_memory_for(conn, message.content + " " + " ".join(d.file_name for d in new_docs))
        if mem is not None:
            await cl.Message(content=_memory_note(mem)).send()

    try:
        draft = await _brief(conn, conversation, docs, mem)
        # The client may only be named by Claude (e.g. from a profile). If it is a client
        # we already know, write the brief again with its memory (R12).
        if mem is None:
            mem = _load_memory_for(conn, draft.brief.client_name)
            if mem is not None:
                await cl.Message(content=_memory_note(mem)).send()
                draft = await _brief(conn, conversation, docs, mem)
    except Exception as exc:
        log.exception("Brief failed")
        conversation.pop()
        await cl.Message(content=f"I couldn't write the brief: {exc}\n\nPlease try again.").send()
        return

    known = sum(len(d.leads) for d in docs)
    conversation.append(("agent", "Brief:\n" + memory.brief_as_json(draft.brief)
                         + ("\nQuestions: " + " | ".join(draft.questions) if draft.questions else "")))
    cl.user_session.set("draft", draft)
    cl.user_session.set("memory", mem)

    body = "Here's the brief.\n\n" + intake.brief_markdown(draft.brief, known)
    if draft.questions:
        body += "\n\n**Before I search, please answer:**\n" + "\n".join(
            f"{i}. {q}" for i, q in enumerate(draft.questions, 1)
        )
        body += "\n\nReply with your answers or any corrections, or press Confirm to go ahead as it is."
    else:
        body += "\n\nReply with any corrections, or press Confirm."
    body += f"\n\n_{_cost_line(conn)}_"

    await cl.Message(
        content=body,
        actions=[cl.Action(name="confirm_brief", payload={"client": draft.brief.client_name}, label="Confirm brief")],
    ).send()


@cl.action_callback("confirm_brief")
async def confirm_brief(action: cl.Action) -> None:
    draft: BriefDraft | None = cl.user_session.get("draft")
    if draft is None:
        await cl.Message(content="There's no brief to confirm yet.").send()
        return
    if draft.brief.client_name != action.payload.get("client"):
        await cl.Message(content="That brief has been replaced. Confirm the latest one.").send()
        return

    conn = db.connect()
    docs: list[UploadedDoc] = cl.user_session.get("docs")
    client_id = memory.get_or_create_client(conn, draft.brief.client_name)
    version = memory.save_brief(conn, client_id, draft.brief, confirmed=True)

    known_total = new_known = 0
    for d in docs:
        memory.save_document(conn, client_id, d.file_name, d.text)
        if d.leads:
            known_total += len(d.leads)
            new_known += memory.add_known_companies(conn, client_id, d.leads, source=f"upload:{d.file_name}")
    cl.user_session.set("docs", [])  # saved now
    cl.user_session.set("memory", memory.load_memory(conn, client_id))
    cl.user_session.set("confirmed", {"client_id": client_id, "version": version})

    await action.remove()
    lines = [f"Brief version {version} confirmed for **{draft.brief.client_name}**."]
    if docs:
        lines.append(f"Saved {len(docs)} document(s) to {draft.brief.client_name}'s memory.")
    if known_total:
        lines.append(
            f"Marked {known_total} companies from your lead lists as known ({new_known} new to memory); "
            "the search will skip them and report how many it finds on its own."
        )
    lines.append("Searching for leads comes in stage 2 of the build.")
    lines.append(f"_{_cost_line(conn)}_")
    await cl.Message(content="\n\n".join(lines)).send()

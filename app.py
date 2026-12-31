"""Chainlit chat for the Elara lead agent.

Stage 1: uploads, reading documents, writing the brief, questions, and Confirm.
Stage 2: after Confirm, search for companies, show each step, and list the leads kept.
Stage 3: a fit score with reasons for each lead, and the facts behind it with their sources.
Run with:  uv run chainlit run app.py
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import shutil
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import chainlit as cl
import chainlit.config

from elara_agent import db, intake, llm, memory, runs
from elara_agent.config import settings
from elara_agent.intake import UploadedDoc
from elara_agent.memory import ClientMemory
from elara_agent.schemas import Brief, BriefDraft

log = logging.getLogger("elara")

# Chainlit keeps uploads in the project folder until the chat ends, under two long names. In a deep
# folder that passes Windows' 260-character path limit and every upload fails, so use a short one.
_upload_dir = tempfile.mkdtemp(prefix="elara-")
chainlit.config.FILES_DIRECTORY = Path(_upload_dir)
atexit.register(shutil.rmtree, _upload_dir, ignore_errors=True)

WELCOME = """**Elara lead agent**

Tell me what leads you want. That's all I need to start.

Documents are optional. If you have a company profile, a report, or a list of leads you already know,
drop it in and I'll use it (PDF, Word, Excel, PowerPoint or CSV).

For example: *Find 50 European brands that make shoes or bags and buy finished leather, for Pakkar.*

I'll write a short brief, ask anything that's missing, and wait for you to confirm it."""


def _chat_id() -> str:
    return cl.context.session.id


def _cost_line(conn) -> str:
    cost = llm.chat_cost(conn, _chat_id())
    if settings.provider == "openrouter":
        return f"Test mode on OpenRouter, not Claude. Cost in this chat so far: ${cost:.4f}"
    return f"Claude cost in this chat so far: ${cost:.4f}"


@cl.on_chat_start
async def start() -> None:
    cl.user_session.set("conversation", [])  # list of (who, text)
    cl.user_session.set("docs", [])  # list[UploadedDoc], not yet saved
    cl.user_session.set("draft", None)  # BriefDraft | None
    cl.user_session.set("memory", None)  # ClientMemory | None
    await cl.Message(content=WELCOME).send()
    await _offer_past_leads()
    last = runs.unfinished(db.connect())
    if last is not None and last["id"] not in _active:
        await cl.Message(
            content=f"The last search, for **{last['client_name']}**, didn't finish: "
                    f"{last['stop_reason'] or 'the app was closed'}. It has {last['leads_kept']} leads so far.",
            actions=[cl.Action(name="continue_search", payload={"run": last["id"]}, label="Continue that search")],
        ).send()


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
    if (problem := llm.missing_key()) is not None:
        await cl.Message(content=problem).send()
        return

    if _running() is not None:
        await cl.Message(content="A search is running. Wait for it to finish, or press Stop search first.").send()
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
        actions=[cl.Action(name="confirm_brief", payload={"brief": memory.brief_as_json(draft.brief)}, label="Confirm brief")],
    ).send()


@cl.action_callback("confirm_brief")
async def confirm_brief(action: cl.Action) -> None:
    draft: BriefDraft | None = cl.user_session.get("draft")
    if draft is None:
        await cl.Message(content="There's no brief to confirm yet.").send()
        return
    if memory.brief_as_json(draft.brief) != action.payload.get("brief"):  # a button under an older brief
        await cl.Message(content="That brief has been replaced. Confirm the latest one.").send()
        return

    if _running() is not None:
        await cl.Message(content="A search is already running.").send()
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
    if draft.brief.client_name != memory.NO_CLIENT:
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
    await cl.Message(content="\n\n".join(lines)).send()
    _launch(runs.start(conn, client_id, version), client_id, draft.brief, resume=False)


# ----- the search ---------------------------------------------------------------------------

_active: dict[int, asyncio.Task] = {}  # run id -> its task, for every open chat


def _running() -> asyncio.Task | None:
    task = cl.user_session.get("search")
    return task if task is not None and not task.done() else None


def _launch(run: int, client_id: int, brief: Brief, resume: bool) -> None:
    """Search in the background, so the chat stays usable and Stop works."""
    task = asyncio.create_task(_search(run, client_id, brief, resume))
    _active[run] = task
    task.add_done_callback(lambda _: _active.pop(run, None))
    cl.user_session.set("search", task)


def _cell(text: str) -> str:
    """Text from the web, made safe for a table cell."""
    text = " ".join(w if len(w) <= 50 else w[:47] + "..." for w in text.split())  # long addresses widen the page
    for char in "\\|[]<>*_`":
        text = text.replace(char, "\\" + char)
    return text


def _link(url: str) -> str:
    return quote(url, safe=":/?&=%#@+,;~!$'*.-_")


def _leads_table(rows) -> str:
    lines = ["| Fit | Company | Country | Phone | Email | Why | Found on |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        source = _link(r["first_source"])
        why = (json.loads(r["score_reasons"] or "[]") or [r["reason"]])[0]  # the rest are listed with the facts
        missing = f"[contact page](<{_link(r['contact_page'])}>)" if r["contact_page"] else "not found"
        lines.append(
            f"| {'?' if r['score'] is None else r['score']} | [{_cell(r['name'])}](https://{r['domain']}) | {_cell(r['country']) or '?'} "
            f"| {_cell(r['phone'] or '') or missing} | {_cell(r['email'] or '') or missing} "
            f"| {_cell(why)} | [source](<{source}>) |"
        )
    return "\n".join(lines)


def _facts_text(conn, rows) -> str:
    """What was found about each lead, every fact linked to the page that states it."""
    parts = []
    for r in rows:
        facts = [
            f"- **{f['field'].replace('_', ' ').capitalize()}:** {_cell(f['value'])} ([source](<{_link(f['source_url'])}>))"
            for f in runs.facts(conn, r["id"])
        ]
        reasons = " ".join(json.loads(r["score_reasons"] or "[]"))
        score = f" {r['score']}/100. {_cell(reasons)}" if r["score"] is not None else ""
        parts.append(f"**{_cell(r['name'])}**{score}\n\n" + ("\n".join(facts) or "- No facts found on its website."))
    return "### What the agent found out\n\n" + "\n\n".join(parts)


async def _search(run: int, client_id: int, brief: Brief, resume: bool) -> None:
    from elara_agent.graph import run_search  # these load slowly, so only when a search starts
    from elara_agent.nodes.common import Context
    from elara_agent.tools.crawler import Crawler
    from elara_agent.tools.search import DdgsSearch

    conn = db.connect()
    limit = settings.test_lead_limit
    target = min(brief.number_wanted, limit) if limit > 0 else brief.number_wanted
    text = f"{'Continuing the search' if resume else 'Searching'} for {target} companies. This takes a few minutes."
    if target < brief.number_wanted:
        text += f" You asked for {brief.number_wanted}; runs are kept to {limit} while testing (`ELARA_TEST_LEAD_LIMIT`)."
    controls = cl.Message(
        content=text, actions=[cl.Action(name="stop_search", payload={"run": run}, label="Stop search")]
    )
    await controls.send()

    current: list[cl.Step] = []

    async def on_step(label: str, note: str | None) -> None:
        if note is None:
            current[:] = [cl.Step(name=label, type="tool", default_open=True)]
            await current[0].send()
        else:
            step = current[0]
            step.output = note
            step.end = datetime.now(UTC).isoformat()
            await step.update()

    known_found, reason, finished = 0, "you stopped it", False
    try:
        async with Crawler(settings.run_page_limit, settings.browser) as crawler:
            ctx = Context(
                conn=conn, client=client_id, run=run, brief=brief, target=target, search=DdgsSearch(),
                crawler=crawler, rules=memory.load_memory(conn, client_id).approved_rules, chat=_chat_id(),
            )
            out = await run_search(ctx, on_step, settings.db_path.with_name("checkpoints.db"), resume)
            known_found, reason, finished = out.known_found, out.reason, out.finished
    except asyncio.CancelledError:
        pass  # Stop was pressed; the run is saved and can be continued
    except Exception as exc:
        log.exception("Search failed")
        reason = f"something went wrong ({type(exc).__name__})"
    await controls.remove_actions()

    rows = runs.best_first(conn, run)
    lines = [f"**{len(rows)} of {target} leads found.** The search {'ended' if finished else 'paused'}: {reason}."]
    if rows:
        lines.append(_leads_table(rows))
    uploaded = conn.execute(
        "SELECT COUNT(*) FROM companies WHERE client = ? AND status = 'known'", (client_id,)
    ).fetchone()[0]
    if uploaded:
        lines.append(f"The search also came across {known_found} of your {uploaded} known leads on its own.")
    what = "Free test models" if settings.provider == "openrouter" else "Claude"
    lines.append(f"_{what} cost for this search: ${runs.cost(conn, run):.4f}_")
    actions = []
    if not finished:
        actions = [cl.Action(name="continue_search", payload={"run": run}, label="Continue search")]
    if any(r["score"] is not None for r in rows):
        await cl.Message(content=_facts_text(conn, rows)).send()
    files = []
    if rows:
        try:
            path = await asyncio.to_thread(_make_pdf, run)
            files = [cl.File(name=path.name, path=str(path), display="inline")]
            lines.append("All the details are in the PDF below.")
        except Exception:
            log.exception("PDF failed")
            lines.append("The PDF could not be made; the leads are saved.")
    await cl.Message(content="\n\n".join(lines), actions=actions, elements=files).send()


async def _offer_past_leads() -> None:
    """Attach the PDFs of recent searches. A link in an older chat dies when that chat or the app closes."""
    files = []
    for run in runs.recent_finished(db.connect()):
        try:
            path = await asyncio.to_thread(_make_pdf, run, True)
            files.append(cl.File(name=path.name, path=str(path), display="inline"))
        except Exception:
            log.exception("PDF of search %s failed", run)
    if files:
        await cl.Message(content="Leads from your recent searches:", elements=files).send()


def _make_pdf(run: int, reuse: bool = False) -> Path:
    from elara_agent.tools.export import make_pdf

    folder = settings.db_path.with_name("exports")
    if reuse and (made := sorted(folder.glob(f"* search {run}.pdf"))):
        return made[-1]
    # Runs in another thread, where the chat's own database connection can't be used.
    with closing(db.connect()) as conn:
        return make_pdf(conn, run, folder)


@cl.action_callback("stop_search")
async def stop_search(action: cl.Action) -> None:
    task = _active.get(action.payload.get("run"))
    if task is not None:
        task.cancel()


@cl.action_callback("continue_search")
async def continue_search(action: cl.Action) -> None:
    last = runs.unfinished(db.connect())
    if last is None or last["id"] != action.payload.get("run") or last["id"] in _active or _running() is not None:
        await cl.Message(content="That search is running, finished, or was replaced by a newer one.").send()
        return
    if (problem := llm.missing_key()) is not None:
        await cl.Message(content=problem).send()
        return
    await action.remove()
    _launch(last["id"], last["client"], Brief.model_validate_json(last["brief_json"]), resume=True)


@cl.on_chat_end
async def end() -> None:
    task = _running()
    if task is not None:
        task.cancel()

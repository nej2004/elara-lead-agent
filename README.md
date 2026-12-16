# Elara lead agent

A chat that turns a description of the leads you want, plus your documents, into a confirmed brief, and,
in later stages, into checked leads. Built from the *Phase 1 PRD: lead finding agent*.

## Build status

| Stage | What | Status |
| --- | --- | --- |
| 1 | Chat, uploads, brief and confirm (R1 to R4, R12 memory, R13 cost) | Built |
| 2 | Finding leads with the loop, limited to 10 | Next |
| 3 | Enrich and score | |
| 4 | People and emails | |
| 5 | Save, table, Excel, known companies | |
| 6 | Feedback, rules and approval | |

## Setup

Needs [uv](https://docs.astral.sh/uv/). It installs Python 3.12 and the packages for you.

```powershell
uv sync
Copy-Item .env.example .env   # then open .env and paste your ANTHROPIC_API_KEY
uv run chainlit run app.py    # opens http://localhost:8000
```

If the project sits in a very deep folder, Windows' 260-character path limit can break packages inside `.venv`
(errors such as `cannot import name 'ArgsKwargs'`). Put the environment somewhere short instead:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\elara-agent"
uv sync
```

Run the tests (they don't call Claude):

```powershell
uv run pytest
```

## How stage 1 works

1. You write what you want and drop in files. Each file is read with markitdown and its text is kept for the brief.
   CSV and Excel files with a company or website column count as lead lists: their companies become *known leads*.
2. If you name a client the agent knows, it loads that client's last confirmed brief, approved rules and known companies.
3. Claude (the strong model) writes a typed brief and asks at most 3 questions, only for what is missing.
4. You answer or correct in plain words and a new brief comes back, or you press **Confirm brief**.
5. On confirm, the brief is saved as a new version, the documents go into the client's memory, and the known leads
   are stored so later runs skip them.

Every Claude call is logged in the `llm_calls` table with its tokens and cost, and the chat shows the running cost.

## Layout

```
app.py                  Chainlit chat
elara_agent/
  config.py             settings from .env
  llm.py                typed Claude calls (Anthropic SDK structured outputs) and cost logging
  schemas.py            Brief, BriefDraft, and the shapes later stages use
  intake.py             reading documents, spotting lead lists, writing the brief
  memory.py             clients, brief versions, documents, known companies, rules
  domains.py            turning websites and emails into one domain
  db.py                 SQLite tables from the PRD's data model
data/elara.db           created on first run
tests/
```

## Notes

- Claude is called through the official Anthropic Python SDK (`messages.parse` with Pydantic models) rather than
  pydantic-ai. It gives the same typed outputs with one less layer.
- Default models: `claude-opus-5-5` (strong) and `claude-haiku-5-5` (cheap), with their prices in `.env.example`.
  Change both in `.env`.
- Keys live only in `.env`, which git ignores.

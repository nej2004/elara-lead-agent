# Elara lead agent

Elara's own lead finding agent. A person describes the leads they want in a chat and drops in the documents they
already have. The agent writes a brief and checks it with them, then searches and crawls the web for companies
that fit, enriches them, finds people in buying roles and their email addresses, and saves the results. It
remembers each client and learns from the feedback people give in the chat.

Every part is a free, open source library. The only paid service is the Claude API, on Elara's key.

This repo follows the *Phase 1 PRD: lead finding agent*. Phase 1 finds and checks leads. Drafting and sending
emails come in phase 2.

## Contents

- [Build status](#build-status)
- [The final outcome](#the-final-outcome)
- [How a conversation goes](#how-a-conversation-goes)
- [Architecture](#architecture)
- [How the agent works, step by step](#how-the-agent-works-step-by-step)
- [Memory and learning](#memory-and-learning)
- [Data model](#data-model)
- [Requirements](#requirements)
- [Build stages](#build-stages)
- [Libraries](#libraries)
- [Code structure](#code-structure)
- [Setup and running](#setup-and-running)
- [Configuration](#configuration)
- [Cost](#cost)
- [Rules the agent follows](#rules-the-agent-follows)
- [Risks](#risks)
- [Decisions made during the build](#decisions-made-during-the-build)
- [After phase 1](#after-phase-1)

## Build status

| Stage | What | Status |
| --- | --- | --- |
| 1 | Chat, uploads, brief and confirm | **Built** and tried with a free model; brief quality still to be checked with Claude |
| 2 | Finding leads with the loop, limited to 10 | **Built**; its check, 10 real companies that fit, is still to be done with Claude |
| 3 | Enrich and score | **Built**; its check, facts on 3 leads with working source links, is to be done with Claude |
| 4 | People and emails | Not started |
| 5 | Save, results table, Excel, known companies | Not started |
| 6 | Feedback, rules and approval | Not started |

The PRD's plan is about 8 hours of building, with a check at the end of each stage before the next one starts.
Stages 1 to 3 are built; the rest follow in order.

## The final outcome

When all six stages are built, one person can open the chat in a browser and:

1. Say what they want, such as *50 European shoe and bag brands that buy finished leather, for Pakkar*.
2. Drop in documents if they have any (optional): PDF, Word, Excel, PowerPoint or CSV.
3. Get back a short brief the agent wrote from the chat and the documents, answer any question it asks, and confirm it.
4. Watch the agent's progress in the chat while it searches, crawls, enriches and finds emails.
5. Get a table of leads in the chat and an Excel file to download. Each lead has its sources, a 0 to 100 fit score
   with reasons, up to 3 people in buying roles, and checked email addresses.
6. Mark leads as good or bad with a short reason. The agent turns that into rules, asks to use them, and applies
   them next time.
7. Come back later, ask for more leads for the same client, and get only new companies, found with what it learned.

What "done" looks like for phase 1, from the PRD's last check: a run of **50 leads for Pakkar**, a report of how
many of Pakkar's **150 known leads** the search found on its own, and the **run's Claude cost**.

## How a conversation goes

Documents, a lead list and earlier client data are all optional: one message is enough to start. If no client is
named, the brief is saved under *General*. This example uses all of them.

- **Person:** Find 50 European brands that make shoes or bags and buy finished leather, for Pakkar. Here is Pakkar's
  profile, Fathhi's report and the 150 leads we already have.
- **Agent:** reads the three files and replies with a brief: what Pakkar sells, the kind of buyer, countries,
  company size, roles to contact, companies to leave out, and how many leads. It treats the 150 leads as already
  known, and asks one question if something is missing, such as whether retailers count.
- **Person:** confirms, or corrects it in plain words.
- **Agent:** shows each step as it runs, then posts the table and the Excel file.
- **Person:** marks lead 4 as bad because it is a retailer, and lead 9 as good.
- **Agent:** proposes a rule (keep brands with their own production, drop retailers), asks to use it, and saves it
  once approved.

## Architecture

```mermaid
flowchart TD
    U([Person in the browser]) <--> CHAT[Chainlit chat<br/>uploads, steps, buttons]

    subgraph INTAKE[Intake - stage 1, built]
        READ[Read documents<br/>markitdown] --> LEADS[Spot lead lists<br/>known companies]
        READ --> BRIEF[Write typed brief<br/>Claude, at most 3 questions]
        LEADS --> BRIEF
        BRIEF --> CONFIRM{Person confirms<br/>or corrects}
        CONFIRM -- correction --> BRIEF
    end

    subgraph FIND[Finding - stage 2, built]
        PLAN[Plan 20 to 40 searches] --> SEARCH[Search the web<br/>ddgs]
        SEARCH --> SORT[Sort pages:<br/>list, company site, not useful]
        SORT --> CRAWL[Crawl list pages<br/>crawl4ai]
        CRAWL --> EXTRACT[Pull out company names<br/>and websites]
        SORT --> EXTRACT
        EXTRACT --> CLEAN[Clean: duplicates, excluded,<br/>known, dead sites]
        CLEAN --> FIT[Quick fit check<br/>on each homepage]
        FIT --> ENOUGH{Enough leads,<br/>or a limit hit?}
        ENOUGH -- no --> PLAN
    end

    subgraph DEEP[Enrich - stages 3 and 4]
        ENRICH[Crawl up to 5 pages<br/>facts with sources] --> SCORE[Fit score 0 to 100<br/>with reasons]
        SCORE --> PEOPLE[Up to 3 people<br/>in buying roles]
        PEOPLE --> EMAILS[Collect and guess emails]
        EMAILS --> CHECK[Check each address<br/>without sending mail]
    end

    subgraph OUT[Results and learning - stages 5 and 6]
        SAVE[Save everything] --> SHOW[Results table<br/>and Excel file]
        SHOW --> FEEDBACK[Good or bad<br/>with a reason]
        FEEDBACK --> LEARN[Propose rules,<br/>ask to use them]
    end

    CHAT --> READ
    CONFIRM -- confirm --> PLAN
    ENOUGH -- yes --> ENRICH
    CHECK --> SAVE
    SHOW --> CHAT
    LEARN --> CHAT

    MEM[(SQLite memory<br/>clients, briefs, rules,<br/>companies, facts, people,<br/>emails, search stats, runs,<br/>Claude cost)]
    BRIEF <-.-> MEM
    CLEAN <-.-> MEM
    SAVE --> MEM
    LEARN --> MEM
    PLAN <-.-> MEM
```

**Pieces and what each one does**

| Piece | Role |
| --- | --- |
| Chainlit chat (`app.py`) | The only screen. Takes messages and files, shows progress steps, the brief, buttons, results and cost. |
| Intake (`intake.py`) | Turns uploads into text, spots lead lists, and has Claude write a typed brief. |
| Agent graph (`graph.py`, stage 2) | A LangGraph graph that runs the steps below and loops until it has enough leads. A SQLite checkpointer lets a stopped run pick up again. |
| Claude (`llm.py`) | Every model call returns a typed, validated object and is logged with its tokens and cost. A stronger model writes, plans and scores; a cheaper one reads and extracts. |
| Tools (`tools/`, stages 2 to 5) | Search, crawler, email patterns, email checker client, Excel export. |
| Memory (`memory.py`, `db.py`) | One SQLite file holding clients, brief versions, documents, rules, companies, facts, people, emails, feedback, runs and costs. |
| Email checker (stage 4) | The check-if-email-exists backend in Docker, called over HTTP. Without Docker the agent falls back to a mail server check. |

## How the agent works, step by step

The agent is a LangGraph graph that loops until it has enough leads. Steps 1 to 8 are built; steps 9 to 11 come in stages 4 to 6.

1. **Intake:** read the uploaded documents with markitdown, read the chat and the client's memory, and write a typed
   brief. Ask a question only when something needed is missing. Wait for the person to confirm.
2. **Plan searches:** Claude writes 20 to 40 search queries from the brief and the client's rules, putting first the
   query styles that found good leads before.
3. **Search and sort pages:** run the queries and sort each result into a page that lists many companies, a single
   company site, or not useful.
4. **Crawl lists:** crawl list pages, such as trade fair exhibitors, association members and directories, and their
   next pages. Pull out company names and websites.
5. **Clean:** remove duplicates, companies to leave out, known leads from uploaded lists, companies already found for
   this client, and dead websites.
6. **Quick fit check:** read each homepage and keep or drop it, with one reason.
7. **Loop:** if too few leads are kept and the budget allows, write new searches and go back to step 3.
8. **Enrich and score:** crawl up to 5 pages per kept company, fill in facts with a source for each, and give a
   0 to 100 fit score with reasons.
9. **People and emails:** find up to 3 people in buying roles on team, about and contact pages; collect addresses on
   the site; guess the company's pattern, such as first.last@; and check each address without sending mail.
10. **Save and show:** save everything, post the results table and the Excel file.
11. **Learn:** turn feedback into proposed rules, ask before using them, and save lessons to memory.

**How stage 2 runs**

- Confirm starts the search in the background. Each step shows in the chat with a one-line result, and **Stop search**
  ends it. Kept companies are saved as soon as they are judged.
- Planned searches run 5 at a time, so a small run stops early. New ones are planned only when the list runs out.
- A run ends when it has enough leads, passes the page or cost limit, or two whole plans add nothing. It says which.
- If the person stops it, or the model can't be used (a daily limit, a bad key), the run pauses instead. **Continue
  search** picks it up from its last finished step, also after a restart. The state is in `data/checkpoints.db`.
- A company must be named on the page it came from, and its website must be shown there. If a list gives no website,
  the agent searches for it and accepts only an address that matches the name.
- Each kept company gets the phone number and general email its own site shows, on the homepage or contact page, with
  the source. If it shows neither, the table links to its contact page. Nothing is guessed; named people and checked emails come in stage 4.
- Companies kept before are skipped. Ones dropped before are skipped only if the brief still asks for the same thing.
- Search engines sometimes answer nothing or slow the agent down. An empty search gets one more try.

**How stage 3 runs**

- When the search is over, the agent reads up to 5 pages of each kept company's site: the homepage, then pages about
  the company, its production, its trade customers and its products. Part of the page limit is kept back for this.
- A fact is saved only if the words it rests on are really on the page. Each one links to that page.
- The stronger model then scores all leads from 0 to 100 using only the saved facts, with up to 3 reasons. Missing
  information keeps a score moderate. The chat lists leads best first; a lead that could not be scored shows `?`.
- Each search gives a PDF with every detail. The chat offers the PDFs of the last 3 searches whenever it opens, and
  they are kept in `data/exports`.

Graph order in `graph.py` (steps up to score_fit are built):

```
intake (brief, confirm) -> plan_queries -> search -> sort_pages -> crawl_lists -> extract_companies -> clean
  -> quick_fit -> [back to plan_queries while kept leads < number wanted and page and cost limits allow]
  -> enrich -> score_fit -> find_people -> find_emails -> check_emails -> save -> show results
feedback -> learn (proposes rules)
```

## Memory and learning

| Memory | What it holds |
| --- | --- |
| Client memory | Each client's brief and its versions, uploaded documents as text, lessons from feedback and approved rules |
| Lead memory | Every company, fact, person, email and source, so nothing is researched twice |
| Search stats | How many kept and liked leads each query style and source produced, used when planning searches |
| Run memory | Where a run is up to, so a stopped run picks up again |

Learning happens in the chat. People mark leads good or bad with a reason. The agent compares the feedback with its
current rules, proposes changes with the leads behind them, and asks for approval with a button. Approved rules go
into the client's memory and the next run uses them. Search stats update on their own, because they only change
which searches come first, not the rules.

**What stage 1 already does with memory:**

- When a message or file name mentions a client the agent knows, it loads that client's last confirmed brief, its
  approved rules (proposed or rejected rules are never used) and how many companies are already known.
- If Claude names the client only from a document (for example a company profile) and it turns out to be a known
  client, the brief is written again with that client's memory.
- On confirm, the brief is saved as a new version, the documents' text goes into the client's memory, and companies
  from uploaded lead lists are stored as *known*, so every later search skips them.

## Data model

All tables live in one SQLite file, `data/elara.db`, created on first run (`elara_agent/db.py`).

| Table | Main fields |
| --- | --- |
| clients | id, name (unique, case-insensitive) |
| documents | id, client, file name, text, uploaded at |
| briefs | id, client, version, brief as JSON, confirmed at |
| rules | id, client, rule, reason, leads behind it, status (proposed, approved, rejected) |
| runs | id, client, brief version, started and finished at, stop reason, leads kept, Claude cost |
| queries | id, run, text, style, leads kept from it |
| sources | id, run, query, url, page type |
| companies | id, client, domain, name, country, first source, status (known, kept, dropped), reason, run |
| facts | company, field, value, source url |
| scores | company, run, score, reasons, evidence |
| people | id, company, name, role, source url |
| emails | person or company, address, how found, check result |
| feedback | company, verdict (good, bad), reason, given at |
| llm_calls | when, chat, run, purpose, model, input, output and cache tokens, cost in US dollars |

Companies are unique by client and domain. `llm_calls` was added to the PRD's model so every Claude call's cost is
on record (R13).

## Requirements

| ID | Requirement | Stage | Status |
| --- | --- | --- | --- |
| R1 | Chat in the browser with file upload. Read PDF, Word, Excel, PowerPoint and CSV with markitdown and save the text. | 1 | Built |
| R2 | Write a typed brief from the chat and documents: client, what they sell, buyer types, products, countries, size, roles to contact, companies to leave out, known leads, number wanted. Ask at most 3 questions, and only for what is missing. | 1 | Built |
| R3 | Show the brief and wait for a Confirm button or a correction before searching. | 1 | Built |
| R4 | Treat companies in uploaded lead lists as known: skip them, and report how many of them the search found on its own. | 1 and 5 | Built |
| R5 | Plan queries, search with ddgs, sort pages and crawl list pages with crawl4ai. Respect robots.txt, wait between requests to the same site, and never crawl LinkedIn or pages behind a login. | 2 | Built |
| R6 | Pull company names and websites from pages with a typed Claude call. | 2 | Built |
| R7 | Clean the list and run the quick fit check. Loop back to planning until the number wanted is reached or the run's page or cost limit is hit, and say which. | 2 | Built |
| R8 | Enrich with facts that each carry a source URL, and score fit from 0 to 100 with reasons. | 3 | Built |
| R9 | Find up to 3 people in buying roles with their source page. Collect site addresses, guess patterns and check each address. If the checker can't run, check only that the domain takes mail and mark the address as not fully checked. | 4 | |
| R10 | Show progress steps in the chat, then a results table and an Excel file. | 1 to 5 | Progress steps, a leads table and a PDF with every detail built; Excel to come |
| R11 | Good or bad buttons and a reason on each lead. Turn feedback into proposed rules, ask before using them, and save approved rules. | 6 | Rules table built |
| R12 | When a client comes back, load its brief, rules and known companies, and find only new ones. | 1 and 5 | Built |
| R13 | Log tokens and cost for every Claude call and show the run's cost at the end. | 1 | Built, for each chat and each search |
| R14 | A failure on one page or lead is logged and skipped. Keys only in .env. Stop any run that passes the cost limit. | All | Built for stages 1 and 2 |

## Build stages

This version ends at stage 3. [REMAINING.md](REMAINING.md) lists what is left to build.

Each stage ends with a check before the next one starts.

| Stage | Hours | Build | Check |
| --- | --- | --- | --- |
| 1 | 1 | Project setup, Chainlit chat, uploads, markitdown, brief and confirm | Upload Pakkar's files and get a brief that Fathhi would agree with |
| 2 | 2 to 3 | Plan queries, search, sort pages, crawl lists, extract, clean, quick fit, loop | A run kept to 10 leads finds 10 real companies that fit |
| 3 | 4 | Enrich and score | Facts on 3 leads have working source links |
| 4 | 5 | People and emails | At least half the 10 leads have a named person and a checked or likely email |
| 5 | 6 | Save, results table, Excel download, memory of known companies | A second run returns only new companies |
| 6 | 7 | Feedback buttons, proposed rules, approve, next run uses them | One approved rule changes what the next run keeps |
| Final | 8 | Run 50 leads for Pakkar and fix what breaks | 50 leads, the share of the 150 found, and the run cost |

**What each next stage adds to the code**

- **Stage 2:** `graph.py` with the loop edge and SQLite checkpointer; `nodes/plan_queries.py`, `search.py`,
  `sort_pages.py`, `crawl_lists.py`, `extract_companies.py`, `clean.py`, `quick_fit.py`; `tools/search.py` (ddgs,
  with a slot for SearXNG) and `tools/crawler.py` (crawl4ai with robots.txt, delays and page limits); the run limits
  from `.env`; `tests/test_clean.py`. New packages: langgraph, langgraph-checkpoint-sqlite, ddgs, crawl4ai.
- **Stage 3:** `nodes/enrich.py` and `nodes/score_fit.py`. Enrichment fields follow
  [firecrawl/fire-enrich](https://github.com/firecrawl/fire-enrich) (MIT), credited if code is reused.
- **Stage 4:** `nodes/find_people.py`, `find_emails.py`, `check_emails.py`; `tools/email_patterns.py` and
  `tools/email_checker.py` (HTTP client for the Docker checker, with a dnspython mail server fallback);
  `tests/test_email_patterns.py`. New package: dnspython.
- **Stage 5:** `nodes/save.py`, the results table in the chat, `tools/export.py` (Excel with openpyxl), and the
  report of how many known leads the search found on its own.
- **Stage 6:** good or bad buttons with a reason on each lead, `nodes/learn.py`, proposed rules with an approve
  button, and search stats used when planning.

## Libraries

| Job | Library | Licence | In use from |
| --- | --- | --- | --- |
| Chat with file upload and progress steps | [Chainlit/chainlit](https://github.com/Chainlit/chainlit) | Apache-2.0 | Stage 1 |
| Read PDF, Word, Excel, PowerPoint and CSV | [microsoft/markitdown](https://github.com/microsoft/markitdown) | MIT | Stage 1 |
| Typed Claude calls | [anthropics/anthropic-sdk-python](https://github.com/anthropics/anthropic-sdk-python) (structured outputs with Pydantic) | MIT | Stage 1 |
| Excel reading and export | openpyxl | MIT | Stage 1 |
| PDF of the leads | reportlab | BSD | Stage 3 |
| Storage | SQLite, built into Python | Public domain | Stage 1 |
| Agent loop and resume | [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) with its SQLite checkpointer | MIT | Stage 2 |
| Web search | [deedy5/ddgs](https://github.com/deedy5/ddgs) | MIT | Stage 2 |
| Crawling | [unclecode/crawl4ai](https://github.com/unclecode/crawl4ai) | Apache-2.0 | Stage 2 |
| Enrichment fields | [firecrawl/fire-enrich](https://github.com/firecrawl/fire-enrich), as a reference | MIT | Stage 3 |
| Email checks | [reacherhq/check-if-email-exists](https://github.com/reacherhq/check-if-email-exists), its backend in Docker | MIT | Stage 4 |
| Mail server lookup | dnspython | ISC | Stage 4 |

Left for later, to keep the build small: mem0, Langfuse, promptfoo, ScrapeGraphAI, browser-use, Scrapy,
theHarvester, Google Sheets and Twenty CRM. The code leaves a place for each.

## Code structure

Files marked *(stage N)* don't exist yet.

```
elara-agent/
  pyproject.toml          # dependencies, managed with uv
  uv.lock
  .env.example            # ANTHROPIC_API_KEY, model names, prices, limits, email checker URL
  .chainlit/config.toml   # chat settings; uploads limited to the supported file types
  README.md
  app.py                  # Chainlit chat: uploads, brief, confirm, progress, results, feedback
  elara_agent/
    config.py             # settings from .env
    llm.py                # typed Claude calls and cost logging; strong model for brief, planning and scoring, cheap for reading
    openrouter.py         # free models for testing, when ELARA_PROVIDER=openrouter
    schemas.py            # Brief, BriefDraft, Company, LeadFacts, FitScore, Person, EmailCheck, Feedback, Rule
    intake.py             # markitdown reading, lead-list detection, brief writing, follow-up questions
    memory.py             # clients, brief versions, documents, known companies, rules
    domains.py            # one comparable domain from a website, URL or email
    db.py                 # SQLite tables
    runs.py               # what a search saves: companies kept and dropped, cost, how it ended
    graph.py              # LangGraph graph, loop edge, SQLite checkpointer
    nodes/                # one file per step
      common.py           # shared context, state, guarded model calls
      contacts.py         # phone and general email from the company's own site
      plan_queries.py  search.py  sort_pages.py  crawl_lists.py
      extract_companies.py  clean.py  quick_fit.py
      enrich.py  score_fit.py  find_people.py  find_emails.py  check_emails.py  # (the last three: stage 4)
      save.py  learn.py   # (stages 5 and 6)
    tools/
      search.py           # ddgs, with a slot for SearXNG later
      crawler.py          # polite fetching, robots.txt, page limit; crawl4ai for text and JavaScript pages
      email_patterns.py   # (stage 4)
      email_checker.py    # (stage 4) HTTP client for the check-if-email-exists container, with an MX-only fallback
      export.py           # PDF of a search's leads, saved in data/exports; (stage 5) Excel file
  data/elara.db           # created on first run, not committed
  tests/
    conftest.py
    test_brief.py         # uploads, lead lists, brief prompt and limits, memory, cost logging
    test_domains.py
    test_openrouter.py
    test_clean.py         # duplicates, exclusions, known leads, earlier searches
    test_crawler.py       # robots.txt, forbidden sites, redirects, limits
    test_enrich.py        # which pages are read, which facts are believed
    test_export.py        # the PDF
    test_graph.py         # the whole loop, its limits, pause and continue
    test_email_patterns.py  # (stage 4)
```

## Setup and running

**You need**

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 and every package for you.
- A Claude API key for Elara, with a spending limit set in the Anthropic Console.
- From stage 4: Docker, only for the email checker. Without it the agent still runs and marks emails as not fully checked.
- From stage 4: outgoing port 25 open for full email checks. Many home networks block it, so test it then.
- Pakkar's files to test with: its profile, Fathhi's report and the 150 known leads.

**Install and run**

```powershell
git clone https://github.com/nej2004/elara-lead-agent.git
cd elara-lead-agent
uv sync
Copy-Item .env.example .env      # then open .env and paste your ANTHROPIC_API_KEY
uv run chainlit run app.py       # opens http://localhost:8000
```

**Testing without a Claude key.** The app can run on OpenRouter's free models instead. In `.env`, set
`ELARA_PROVIDER=openrouter` and paste your key after `OPENROUTER_API_KEY=`, then restart. This shows that the app
works; it doesn't show how good Claude's briefs are. A free account gets 20 free-model requests a minute and 50 a day.
By default the app only uses hosts that don't store or train on prompts. When checked on 31 December 2026, only
`z-ai/glm-5.3:free` had one. It is often busy, so the app retries for up to 4 minutes. A search needs roughly 5 to 10 requests a round, so keep
`ELARA_TEST_LEAD_LIMIT` at 3 to 5 on a free account. If none is available, the chat says so, and
you can allow the others with `ELARA_OPENROUTER_ALLOW_DATA_COLLECTION=true`. Do that only with made-up data, never
client files. For real runs, set `ELARA_PROVIDER=anthropic`.

**Tests** (they don't call any model):

```powershell
uv run pytest
```

**Deep folders on Windows.** If the project sits in a very deep folder, Windows' 260-character path limit can break
packages inside `.venv`, with errors such as `cannot import name 'ArgsKwargs'`. Put the environment somewhere short:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\elara-agent"
uv sync
```

## Configuration

All settings live in `.env` (copy `.env.example`). Keys are never committed.

| Setting | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | | Elara's Claude API key |
| `ELARA_PROVIDER` | `anthropic` | `anthropic` for Claude, `openrouter` for testing on free models |
| `OPENROUTER_API_KEY` | | Only for `openrouter` |
| `ELARA_OPENROUTER_MODELS` | three `:free` models | Tried in order; a name without `:free` costs credits |
| `ELARA_OPENROUTER_ALLOW_DATA_COLLECTION` | `false` | `true` also allows hosts that may store or train on prompts |
| `ELARA_MODEL_STRONG` | `claude-opus-5-5` | Brief, query planning, scoring, rules |
| `ELARA_MODEL_CHEAP` | `claude-haiku-5-5` | Reading pages, extraction, quick fit |
| `ELARA_PRICE_STRONG` | `4.00,20.00` | US dollars per million input and output tokens, for the cost log |
| `ELARA_PRICE_CHEAP` | `0.10,0.50` | Same, for the cheap model |
| `ELARA_RUN_COST_LIMIT_USD` | `30` | A run stops when its Claude cost passes this |
| `ELARA_RUN_PAGE_LIMIT` | `400` | Most pages crawled in one run |
| `ELARA_TEST_LEAD_LIMIT` | `10` | Most leads per run while testing. `0` turns it off, and runs use the number in the brief |
| `ELARA_BROWSER` | `msedge` on Windows, else `chrome` | Installed browser used, hidden, for pages that need JavaScript; empty for none |
| `ELARA_MAX_DOC_CHARS` | `120000` | Longest document text sent to Claude; longer text is cut and the chat says so |
| `ELARA_EMAIL_CHECKER_URL` | `http://localhost:8080` | The check-if-email-exists backend |
| `ELARA_DB_PATH` | `data/elara.db` | The SQLite file |

## Cost

The only cost is the Claude API. The PRD's estimate is about $20 to $30 for a run of 150 leads, and well under $5 for
a test run of 10. Writing a brief costs a few cents. The chat shows the real cost after every reply now, and after
each run once runs exist; every call is in the `llm_calls` table.

## Rules the agent follows

- Never crawls LinkedIn or pages behind a login, and never gets round a block.
- Respects robots.txt and waits between requests to the same site.
- Collects business contacts in buying roles only, and keeps the source of every name, fact and address.
- Checks email addresses without sending mail. Nothing is sent in phase 1.
- Logs and skips a failure on one page or lead instead of stopping the run.
- Stops a run that passes the cost limit, and says why a run stopped.
- Keeps keys only in `.env`, which git ignores.

## Risks

| Risk | Plan |
| --- | --- |
| Free search limits queries | Delays and retries; add SearXNG later |
| Directories block crawling or need logins | Skip and log them; never sign in or get round a block |
| Email checks blocked on port 25 | Fall back to the mail server check and mark addresses as not fully checked |
| Fit check too loose at first | Feedback in the chat becomes rules |
| Personal data | Business contacts in buying roles only, with the source of every name and address; nothing is sent in this phase |

## Decisions made during the build

| Decision | Why |
| --- | --- |
| Claude is called through the official Anthropic Python SDK (`messages.parse` with Pydantic models) instead of pydantic-ai | Same typed, validated outputs with one less layer, and direct access to token usage for the cost log |
| The agent has its own page fetcher; crawl4ai turns pages into text and renders JavaScript | crawl4ai 0.9.7 crawls anyway when robots.txt fails to load, and saves files it meets; the agent must do neither |
| Pages that need JavaScript open in the installed Edge or Chrome | No separate browser download |
| Each search also gives a PDF | Asked for after stage 3; not in the PRD |
| Phone numbers and general emails are collected in stage 2 | Asked for after the first try of stage 2; not in the PRD |
| Requests with no client named don't share memory | They have nothing to do with each other |
| OpenRouter can stand in for Claude while testing | Lets the chat be tried on free models before Elara's key is set up; Claude stays the default |
| Strong model `claude-opus-5-5`, cheap model `claude-haiku-5-5` | The PRD asks for a stronger model for writing, planning and scoring and a cheaper one for reading; both are set in `.env` |
| Lead lists are spotted by code, not by Claude | A CSV or Excel file with a company, website or email column counts as a lead list. Reading 150 rows in code is free and exact; Claude only sees how many known leads there are |
| Known leads are stored in `companies` with status *known* | One table answers both "skip known leads" (R4) and "find only new companies" (R12) |
| Companies are matched by a normalised domain | `https://www.Acme.com/about`, `acme.com` and `info@acme.com` all become `acme.com` |
| A returning client is recognised by name in the message or file names, without a Claude call | Cheap and exact; if Claude names a known client only from a document, the brief is written again with its memory |
| Only confirmed briefs are saved, each as a new version | The brief history shows what each run searched for |
| Very long documents are cut at 120,000 characters, and the chat says so | Keeps a brief's cost bounded without dropping text silently |
| Uploads are limited to PDF, Word, Excel, PowerPoint, CSV and plain text | The file types markitdown reads well; others get a clear message |
| uv manages Python and packages | One command installs Python 3.12 and the locked dependencies |

## After phase 1

- **Phase 2:** drafting and sending emails to the leads.
- Tools left for later, each with a place in the code: SearXNG for search, mem0 for memory, Langfuse for tracing,
  promptfoo for prompt tests, ScrapeGraphAI, browser-use and Scrapy for harder crawling, theHarvester for emails,
  Google Sheets for sharing results, and Twenty CRM for tracking leads.
- Lead quality improves run by run as Fathhi gives feedback in the chat.

# Remaining builds

This version is complete up to **stage 3**. Stages 4 to 6 and a final full run are still to build.
The full design is in [README.md](README.md).

## What works now

- **Stage 1:** chat, document uploads, a typed brief, corrections and Confirm, client memory.
- **Stage 2:** web search, company lists, cleaning, homepage check, general phone and email, stop and continue.
- **Stage 3:** facts with a source link for each, a 0 to 100 fit score with reasons, and a PDF after each search.

## Stage 4: buyers and their emails

- [ ] `nodes/find_people.py`: up to 3 people in buying roles per company, from its team, about and contact pages,
      each with the page they were found on
- [ ] `nodes/find_emails.py` and `tools/email_patterns.py`: collect addresses on the site and guess the company's
      pattern, such as first.last@
- [ ] `nodes/check_emails.py` and `tools/email_checker.py`: check each address without sending mail. If the checker
      can't run, check only that the domain takes mail and mark the address as not fully checked
- [ ] Add the new steps after `score_fit` in `graph.py`, so they also pause and continue
- [ ] Show people and emails in the chat table and the PDF
- [ ] `tests/test_email_patterns.py`, and tests for the checker's fallback

**Needs:** the `dnspython` package; Docker for the email checker; outgoing port 25, which many home networks block.

**Done when:** at least half of 10 leads have a named person and a checked or likely email.

## Stage 5: Excel and saving

- [ ] Excel file of the leads next to the PDF, in `tools/export.py` (openpyxl is already installed)
- [ ] `nodes/save.py`: a final step that saves people and emails with the lead
- [ ] Check in a real search that a second run for the same client returns only new companies (the skipping is built)

**Done when:** a second run returns only new companies, and the Excel file has every lead.

## Stage 6: feedback and learning

- [ ] Good and Bad buttons with a reason on each lead, saved in the `feedback` table (the table exists)
- [ ] `nodes/learn.py`: compare feedback with the current rules and propose changes, with the leads behind them
- [ ] Approve and Reject buttons. Only approved rules are used (saved approved rules already reach the search prompts)
- [ ] Count liked leads, not only kept ones, when choosing which search styles come first

**Done when:** one approved rule changes what the next run keeps.

## Final check

- [ ] Run 50 leads for Pakkar and fix what breaks. Set `ELARA_TEST_LEAD_LIMIT=0` first; it holds runs to 10 now
- [ ] Upload the 150 known leads, and report how many the search finds on its own
- [ ] Record the cost of the run

## Known gaps in this version

- [ ] **Not tested with Claude yet.** Real searches so far used a free OpenRouter model, which is slow and often busy.
- [ ] **Matches lean towards famous brands.** Small and mid-size makers would suit most clients better.
- [ ] **Country check is too loose.** A company based outside the countries in the brief can still be kept.
- [ ] **Some leads have no phone or email**, only a contact page or nothing. Stage 4 should help.
- [ ] **Old chats can't be reopened.** Leads stay in the database, and the last 3 PDFs are offered when the chat opens.

## Suggested order

1. Test the current version with a Claude key.
2. Fix the country check and the lean towards famous brands.
3. Build stages 4, 5 and 6, with a check after each.
4. Do the final 50-lead run.

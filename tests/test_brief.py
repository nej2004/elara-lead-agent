"""Stage 1 tests: reading uploads, spotting lead lists, brief prompt and limits, client memory.

No test calls Claude.
"""

from pathlib import Path

import pytest
from openpyxl import Workbook

from elara_agent import intake, llm, memory
from elara_agent.schemas import Brief, BriefDraft


def make_brief(**over) -> Brief:
    base = dict(
        client_name="Pakkar",
        what_client_sells="Finished leather",
        buyer_types=["shoe brands", "bag brands"],
        products=["shoes", "bags"],
        countries=["Italy", "Spain"],
        company_size="20 to 500 staff",
        roles_to_contact=["Head of sourcing"],
        exclude=["retailers"],
        number_wanted=50,
        notes="",
    )
    base.update(over)
    return Brief(**base)


# ----- lead lists -----------------------------------------------------------------------

def test_csv_lead_list_by_website(tmp_path: Path):
    p = tmp_path / "leads.csv"
    p.write_text(
        "Company,Website,Country\n"
        "Acme Shoes,https://www.acmeshoes.it/,Italy\n"
        "Bolsa SL,bolsa.es,Spain\n"
        "Acme again,acmeshoes.it,Italy\n"  # duplicate domain
        "No Site,,Spain\n",  # no website: skipped when the list has a website column
        encoding="utf-8",
    )
    doc = intake.read_document(p, "leads.csv")
    assert [l["domain"] for l in doc.leads] == ["acmeshoes.it", "bolsa.es"]
    assert doc.leads[0]["name"] == "Acme Shoes"
    assert "Acme Shoes" in doc.text


def test_semicolon_csv_with_email_column(tmp_path: Path):
    p = tmp_path / "leads.csv"
    p.write_text("Brand;Contact email\nLederwerk;info@lederwerk.de\nPelle;sales@pelle.it\n", encoding="utf-8")
    doc = intake.read_document(p, "leads.csv")
    assert {l["domain"] for l in doc.leads} == {"lederwerk.de", "pelle.it"}


def test_excel_lead_list(tmp_path: Path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Lead list from Fathhi"])  # a title row above the header
    ws.append(["Company name", "Web"])
    ws.append(["Calzature Rossi", "www.rossi.it"])
    ws.append(["Maroquinerie Blanc", "http://blanc.fr/contact"])
    p = tmp_path / "leads.xlsx"
    wb.save(p)
    doc = intake.read_document(p, "leads.xlsx")
    assert [l["domain"] for l in doc.leads] == ["rossi.it", "blanc.fr"]


def test_table_without_company_columns_is_not_a_lead_list():
    rows = [["Year", "Revenue"], ["2024", "10"], ["2025", "12"], ["2026", "15"]]
    assert intake.leads_from_rows(rows) == []


def test_name_only_list_needs_enough_rows():
    assert intake.leads_from_rows([["Company"], ["A"], ["B"]]) == []
    leads = intake.leads_from_rows([["Company"], ["A"], ["B"], ["C"]])
    assert [l["domain"] for l in leads] == ["name:a", "name:b", "name:c"]


def test_unsupported_file_type(tmp_path: Path):
    p = tmp_path / "photo.png"
    p.write_bytes(b"x")
    with pytest.raises(ValueError):
        intake.read_document(p, "photo.png")


def test_long_document_is_cut_and_marked(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(intake.settings, "max_doc_chars", 100, raising=False)
    p = tmp_path / "report.txt"
    p.write_text("x" * 500, encoding="utf-8")
    doc = intake.read_document(p, "report.txt")
    assert doc.truncated and len(doc.text) == 100


# ----- brief -------------------------------------------------------------------------------

def test_clamp_keeps_at_most_three_questions_and_a_lead_count():
    draft = BriefDraft(brief=make_brief(number_wanted=0), questions=["a?", " ", "b?", "c?", "d?"])
    out = intake.clamp_draft(draft)
    assert out.questions == ["a?", "b?", "c?"]
    assert out.brief.number_wanted == 50


def test_prompt_includes_docs_memory_and_conversation(conn):
    cid = memory.get_or_create_client(conn, "Pakkar")
    memory.save_brief(conn, cid, make_brief(), confirmed=True)
    conn.execute("INSERT INTO rules (client, rule, reason, status) VALUES (?, 'Drop retailers', 'feedback', 'approved')", (cid,))
    conn.execute("INSERT INTO rules (client, rule, reason, status) VALUES (?, 'Only Italy', 'x', 'proposed')", (cid,))
    conn.commit()
    mem = memory.load_memory(conn, cid)
    doc = intake.UploadedDoc("leads.csv", "Company,Website\nA,a.com", leads=[{"name": "A", "domain": "a.com"}])
    prompt = intake.build_brief_prompt([("person", "50 more leads please")], [doc], mem)
    assert "Last confirmed brief (version 1)" in prompt
    assert "Drop retailers" in prompt and "Only Italy" not in prompt  # only approved rules
    assert 'lead_list="yes" known_leads="1"' in prompt
    assert "PERSON: 50 more leads please" in prompt


def test_a_message_alone_is_enough():
    prompt = intake.build_brief_prompt([("person", "20 Italian shoe brands")], docs=[], memory=None)
    assert "PERSON: 20 Italian shoe brands" in prompt
    assert "<document" not in prompt and "<client_memory" not in prompt
    assert "Never ask for a document or a lead list" in intake.BRIEF_SYSTEM


def test_brief_without_a_client_gets_the_general_one():
    out = intake.clamp_draft(BriefDraft(brief=make_brief(client_name=" "), questions=[]))
    assert out.brief.client_name == intake.NO_CLIENT


def test_client_name_is_only_the_name():
    def name(given):
        return intake.clamp_draft(BriefDraft(brief=make_brief(client_name=given), questions=[])).brief.client_name

    assert name("Pakkar (Pakkar Leather Exports) \u2014 heritage leather company, Chennai") == "Pakkar"
    assert name("Pakkar - a tannery") == "Pakkar" and name("Rolls-Royce") == "Rolls-Royce"


def test_brief_markdown():
    md = intake.brief_markdown(make_brief(exclude=[]), known_leads=150)
    assert "**Client:** Pakkar" in md
    assert "**Leave out:** nothing named" in md
    assert "**Known leads (skipped in search):** 150" in md


# ----- memory --------------------------------------------------------------------------------

def test_brief_versions_and_known_companies(conn):
    cid = memory.get_or_create_client(conn, "Pakkar")
    assert memory.get_or_create_client(conn, "pakkar") == cid  # case-insensitive
    assert memory.save_brief(conn, cid, make_brief(), confirmed=True) == 1
    assert memory.save_brief(conn, cid, make_brief(number_wanted=20), confirmed=True) == 2
    leads = [{"name": "A", "domain": "a.com"}, {"name": "B", "domain": "b.com"}]
    assert memory.add_known_companies(conn, cid, leads, "upload:x.csv") == 2
    assert memory.add_known_companies(conn, cid, leads, "upload:y.csv") == 0  # nothing twice
    mem = memory.load_memory(conn, cid)
    assert mem.latest_version == 2 and mem.latest_brief.number_wanted == 20
    assert mem.known_companies == 2


def test_find_client_in_text(conn):
    memory.get_or_create_client(conn, "Pakkar")
    memory.get_or_create_client(conn, "Pakkar Group")
    assert memory.find_client_in_text(conn, "More leads for PAKKAR GROUP please")[1] == "Pakkar Group"
    assert memory.find_client_in_text(conn, "leads for someone new") is None


def test_unnamed_requests_do_not_share_memory(conn):
    memory.get_or_create_client(conn, memory.NO_CLIENT)
    assert memory.find_client_in_text(conn, "General") is None
    assert memory.find_client_in_text(conn, "10 general contractors in Spain") is None


# ----- cost logging --------------------------------------------------------------------------

class _Usage:
    input_tokens = 10_000
    output_tokens = 2_000
    cache_read_input_tokens = 0
    cache_creation_input_tokens = 0


def test_cost_logging(conn, monkeypatch):
    monkeypatch.setattr(llm.settings, "price_strong", (4.0, 20.0), raising=False)
    cost = llm.log_call(conn, chat="c1", run=None, purpose="brief", model=llm.settings.model_strong, usage=_Usage())
    assert cost == pytest.approx((10_000 * 4 + 2_000 * 20) / 1_000_000)
    assert llm.chat_cost(conn, "c1") == pytest.approx(cost)
    assert llm.chat_cost(conn, "other") == 0

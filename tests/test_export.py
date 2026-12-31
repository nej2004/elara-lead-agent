"""The PDF holds every detail, whatever the web put in it."""

import pdfplumber
from test_clean import found, make_ctx

from elara_agent import runs
from elara_agent.tools.export import file_name, make_pdf


def test_pdf_has_all_details_best_first(conn, tmp_path):
    ctx = make_ctx(conn)
    for name, domain in (("Low <b>& Co", "low.com"), ("\u0141\u00f3d\u017a Shoes", "lodz.pl"), ("Unscored", "un.com")):
        runs.save_company(conn, ctx.client, ctx.run, found(name, domain), True, "Homepage reason")
    ids = [r["id"] for r in runs.kept(conn, ctx.run)]
    runs.save_facts(conn, ids[0], [("what_they_do", "Makes <i>shoes & bags", "https://low.com/a?x=1&y='2'")] * 40)
    conn.execute("INSERT INTO facts VALUES (?, 'email', 'info@lodz.pl', 'https://lodz.pl/contact')", (ids[1],))
    runs.save_score(conn, ids[0], ctx.run, 40, ["Too big."], [])
    runs.save_score(conn, ids[1], ctx.run, 90, ["Great match.", "Size unknown."], [])
    path = make_pdf(conn, ctx.run, tmp_path / "exports")
    with pdfplumber.open(path) as pdf:
        text = "\n".join(page.extract_text() for page in pdf.pages)
        links = {a["uri"] for page in pdf.pages for a in page.hyperlinks}
    assert text.count("Makes <i>shoes & bags") == 40 and "Low <b>& Co" in text
    assert text.index("info@lodz.pl") < text.index("Too big.") < text.index("Homepage reason")
    assert "Size unknown." in text and "Page 2" in text
    assert "https://low.com/a?x=1&y='2'" in links


def test_file_name_is_safe():
    assert file_name("A/B: C?", 3, "2026-12-31") == "AB C leads 2026-12-31 search 3.pdf"


def test_recent_searches_are_only_finished_ones_with_leads(conn):
    ids = []
    for i, finished in enumerate((True, True, False)):
        ctx = make_ctx(conn, products=[str(i)])
        if i != 1:
            runs.save_company(conn, ctx.client, ctx.run, found("A", f"a{i}.com"), True, "")
        runs.note_progress(conn, ctx.run, "done", finished)
        ids.append(ctx.run)
    assert runs.recent_finished(conn) == [ids[0]]

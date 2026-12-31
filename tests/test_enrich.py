"""Which pages are read about a company, and which facts are believed."""

from elara_agent.nodes.contacts import best_email
from elara_agent.nodes.enrich import is_on_page, page_texts, pick_pages
from elara_agent.tools.crawler import Page


def test_picks_one_page_of_each_kind_and_stays_on_the_site():
    base = "https://www.brand.it/"
    home = Page(url=base, links={base + p for p in (
        "pages/about-us", "pages/our-story", "collections/men", "collections/leather-jackets", "pages/craftsmanship", "pages/wholesale",
        "policies/privacy-policy", "blog/our-company-news", "cart", "pages/about-us?x=1#team")}
        | {"https://facebook.com/company", "https://other.com/about"})
    picked = pick_pages(home, "brand.it")
    assert picked == [base + "pages/about-us", base + "pages/craftsmanship", base + "pages/wholesale", base + "collections/men"]


def test_a_fact_needs_its_words_on_the_page():
    text = "Fondata nel 1960, l\u2019azienda produce scarpe  da uomo\na Montegranaro."
    assert is_on_page("l'azienda produce scarpe da uomo a Montegranaro", text)
    assert not is_on_page("produce scarpe da donna a Montegranaro", text)
    assert not is_on_page("1960", text) and not is_on_page("", text)


def test_menus_do_not_crowd_out_the_text():
    menu, foot = "\n".join(f"Menu {i}" for i in range(900)), "Via Roma 1, Montegranaro"
    home = Page(url="h", text=f"{menu}\nWelcome\n{foot}")
    about = Page(url="a", text=f"{menu}\nWe make shoes since 1960\n{foot}")
    first, second = page_texts([home, about])
    assert first.startswith("Welcome") and first.endswith(foot) and second == "We make shoes since 1960"


def test_legal_and_privacy_mailboxes_are_not_contacts():
    assert best_email(["ez.service@legalmail.it", "brand@pec.brand.it", "privacy@brand.it"], "brand.it") == ""
    assert best_email(["shop@gmail.com", "info@brand.it"], "brand.it") == "info@brand.it"

"""Typed shapes for Claude's outputs and for what the agent stores.

Stage 1 uses Brief and BriefDraft. The rest are declared now so later stages
fill them in without changing the data model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Brief(BaseModel):
    client_name: str = Field(description="Only the short name of the client the leads are for, e.g. Pakkar")
    what_client_sells: str = Field(description="What the client sells, in one or two sentences")
    buyer_types: list[str] = Field(description="Kinds of companies that buy from the client")
    products: list[str] = Field(description="Products the buyers make or sell")
    countries: list[str] = Field(description="Countries or regions to search; empty if any")
    company_size: str = Field(description="Size of company wanted, e.g. 20 to 500 staff; 'any' if not given")
    roles_to_contact: list[str] = Field(description="Job roles to find at each company")
    exclude: list[str] = Field(description="Kinds of companies or named companies to leave out")
    number_wanted: int = Field(description="How many new leads the person wants")
    notes: str = Field(description="Anything else the search should know; empty if nothing")


class BriefDraft(BaseModel):
    brief: Brief
    questions: list[str] = Field(
        description="At most 3 short questions, only for facts that are missing and needed. Empty if none."
    )


# ----- stage 2: what Claude returns while finding leads -----

QueryStyle = Literal["trade_fair", "association", "directory", "ranking", "direct", "other"]


class PlannedQuery(BaseModel):
    text: str = Field(description="The search, as typed into a search engine")
    style: QueryStyle


class QueryPlan(BaseModel):
    queries: list[PlannedQuery]


class SortedPage(BaseModel):
    id: int = Field(description="The result's id")
    page_type: Literal["list", "company", "skip"]
    company_name: str = Field(description="For a company page: the company's name. Otherwise empty.")


class SortedPages(BaseModel):
    pages: list[SortedPage]


class FoundCompany(BaseModel):
    page_id: int
    name: str
    website: str = Field(description="The company's own website if the page gives it. Otherwise empty.")
    country: str = Field(description="Country if the page gives it. Otherwise empty.")


class FoundCompanies(BaseModel):
    companies: list[FoundCompany]


class QuickFit(BaseModel):
    id: int = Field(description="The company's id")
    keep: bool
    reason: str = Field(description="One short sentence based on the homepage")
    name: str = Field(description="The company's name as its homepage gives it")
    country: str = Field(description="Where the company is based, if the homepage shows it. Otherwise empty.")


class QuickFits(BaseModel):
    companies: list[QuickFit]


class Company(BaseModel):
    name: str
    domain: str
    country: str = ""
    source_url: str = ""


# ----- stage 3: facts and fit scores -----

FactField = Literal["what_they_do", "products", "production", "materials", "size", "location", "markets", "other"]


class LeadFact(BaseModel):
    page_id: int = Field(description="The id of the page that states it")
    field: FactField
    value: str = Field(description="The fact in one short English sentence")
    quote: str = Field(description="5 to 25 words copied exactly from that page")


class FoundFacts(BaseModel):
    facts: list[LeadFact]


class FitScore(BaseModel):
    id: int = Field(description="The company's id")
    score: int = Field(description="0 to 100")
    reasons: list[str]
    evidence: list[int] = Field(description="Ids of the facts behind the reasons")


class FitScores(BaseModel):
    companies: list[FitScore]


class Person(BaseModel):
    name: str
    role: str
    source_url: str


class EmailCheck(BaseModel):
    address: str
    how_found: str
    result: str  # valid, invalid, risky, unknown, mx_only


class Feedback(BaseModel):
    company_domain: str
    verdict: str  # good or bad
    reason: str


class Rule(BaseModel):
    rule: str
    reason: str
    leads_behind_it: list[str]

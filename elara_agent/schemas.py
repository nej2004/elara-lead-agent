"""Typed shapes for Claude's outputs and for what the agent stores.

Stage 1 uses Brief and BriefDraft. The rest are declared now so later stages
fill them in without changing the data model.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Brief(BaseModel):
    client_name: str = Field(description="The client the leads are for, e.g. Pakkar")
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


class Company(BaseModel):
    name: str
    domain: str
    country: str = ""
    source_url: str = ""


class LeadFacts(BaseModel):
    field: str
    value: str
    source_url: str


class FitScore(BaseModel):
    score: int
    reasons: list[str]
    evidence: list[str]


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

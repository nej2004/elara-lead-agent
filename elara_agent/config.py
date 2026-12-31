"""Settings, read from .env. Keys live only in .env (R14)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

OPENROUTER_FREE_MODELS = "z-ai/glm-5.3:free,particle-ai/particle-1:free,prime-intellect/intellect-4:free"


def _prices(raw: str) -> tuple[float, float]:
    inp, out = (float(x) for x in raw.split(","))
    return inp, out


@dataclass
class Settings:
    provider: str  # anthropic or openrouter
    openrouter_models: list[str]
    openrouter_allow_data_collection: bool
    model_strong: str
    model_cheap: str
    price_strong: tuple[float, float]
    price_cheap: tuple[float, float]
    run_cost_limit_usd: float
    run_page_limit: int
    test_lead_limit: int
    browser: str  # installed browser for pages that need JavaScript; empty for none
    max_doc_chars: int
    email_checker_url: str
    db_path: Path

    def price_for(self, model: str) -> tuple[float, float]:
        if model == self.model_cheap:
            return self.price_cheap
        return self.price_strong


def load_settings() -> Settings:
    db = Path(os.getenv("ELARA_DB_PATH", "data/elara.db"))
    if not db.is_absolute():
        db = ROOT / db
    provider = os.getenv("ELARA_PROVIDER", "anthropic").strip().lower()
    if provider not in {"anthropic", "openrouter"}:
        raise ValueError(f"ELARA_PROVIDER must be 'anthropic' or 'openrouter', not '{provider}'")
    return Settings(
        provider=provider,
        openrouter_models=[
            m.strip() for m in os.getenv("ELARA_OPENROUTER_MODELS", OPENROUTER_FREE_MODELS).split(",") if m.strip()
        ],
        openrouter_allow_data_collection=os.getenv("ELARA_OPENROUTER_ALLOW_DATA_COLLECTION", "false").strip().lower()
        == "true",
        model_strong=os.getenv("ELARA_MODEL_STRONG", "claude-opus-5-5"),
        model_cheap=os.getenv("ELARA_MODEL_CHEAP", "claude-haiku-5-5"),
        price_strong=_prices(os.getenv("ELARA_PRICE_STRONG", "4.00,20.00")),
        price_cheap=_prices(os.getenv("ELARA_PRICE_CHEAP", "0.10,0.50")),
        run_cost_limit_usd=float(os.getenv("ELARA_RUN_COST_LIMIT_USD", "30")),
        run_page_limit=int(os.getenv("ELARA_RUN_PAGE_LIMIT", "400")),
        test_lead_limit=int(os.getenv("ELARA_TEST_LEAD_LIMIT", "10")),
        browser=os.getenv("ELARA_BROWSER", "msedge" if os.name == "nt" else "chrome").strip(),
        max_doc_chars=int(os.getenv("ELARA_MAX_DOC_CHARS", "120000")),
        email_checker_url=os.getenv("ELARA_EMAIL_CHECKER_URL", "http://localhost:8080"),
        db_path=db,
    )


settings = load_settings()

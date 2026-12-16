import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from elara_agent import db  # noqa: E402


@pytest.fixture
def conn():
    c = db.connect(Path(":memory:"))
    yield c
    c.close()

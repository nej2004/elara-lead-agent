import pytest

from elara_agent.domains import normalize_domain


@pytest.mark.parametrize(
    "value, expected",
    [
        ("https://www.Example.com/about-us", "example.com"),
        ("www.example.co.uk", "example.co.uk"),
        ("example.com.", "example.com"),
        ("http://shop.example.it:8080/x?y=1", "shop.example.it"),
        ("jane.doe@Example.de", "example.de"),
        ("", ""),
        (None, ""),
        ("not a website", ""),
        ("n/a", ""),
    ],
)
def test_normalize_domain(value, expected):
    assert normalize_domain(value) == expected

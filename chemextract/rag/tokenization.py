"""Chemical-aware lexical tokenization for sparse retrieval."""

from __future__ import annotations

import re
from itertools import pairwise

_UNICODE_TRANSLATION = str.maketrans(
    {
        "⁰": "0",
        "¹": "1",
        "²": "2",
        "³": "3",
        "⁴": "4",
        "⁵": "5",
        "⁶": "6",
        "⁷": "7",
        "⁸": "8",
        "⁹": "9",
        "₀": "0",
        "₁": "1",
        "₂": "2",
        "₃": "3",
        "₄": "4",
        "₅": "5",
        "₆": "6",
        "₇": "7",
        "₈": "8",
        "₉": "9",
        "⁺": "+",
        "₊": "+",
        "⁻": "-",
        "₋": "-",
        "\u2212": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\uff0f": "/",
        "\uff05": "%",
    }
)

_TOKEN_PATTERN = re.compile(
    r"""
    [a-z\u03b1-\u03c9][a-z0-9\u03b1-\u03c9]*
        (?:\([a-z0-9\u03b1-\u03c9+\-]+\)\d*)*
        (?:[/\.\+\-][a-z0-9\u03b1-\u03c9%()\+\-]+)*
    |\d+(?:\.\d+)?(?:e[+\-]?\d+)?%?
    |°[cfk]
    |[\u4e00-\u9fff]+
    """,
    re.IGNORECASE | re.VERBOSE,
)

_UNIT_TOKENS = frozenset(
    {
        "%",
        "bar",
        "c",
        "cm3/g",
        "g",
        "ghsv",
        "h",
        "k",
        "kg",
        "l",
        "m2/g",
        "min",
        "min-1",
        "ml",
        "mol",
        "mol/mol",
        "mpa",
        "pa",
        "rpm",
        "s",
        "wt.%",
        "°c",
    }
)
_NUMBER_PATTERN = re.compile(r"^\d+(?:\.\d+)?(?:e[+\-]?\d+)?%?$")


def normalize_chemical_text(text: str) -> str:
    """Normalize common scientific Unicode without destroying formulas or units."""

    normalized = text.translate(_UNICODE_TRANSLATION).casefold()
    normalized = re.sub(r"(?<=\d)\s+%", "%", normalized)
    normalized = re.sub(r"\s*/\s*", "/", normalized)
    return normalized


def tokenize_chemical_text(text: str) -> list[str]:
    """Return lexical tokens plus numeric-unit pairs useful in chemistry queries.

    No stemming is applied: exact formulas, catalyst names, and units carry more
    evidence value than English morphological conflation in the sparse path.
    """

    tokens = [match.group(0) for match in _TOKEN_PATTERN.finditer(normalize_chemical_text(text))]
    composites = [
        f"{left}_{right}"
        for left, right in pairwise(tokens)
        if _NUMBER_PATTERN.fullmatch(left) and right in _UNIT_TOKENS
    ]
    return [*tokens, *composites]

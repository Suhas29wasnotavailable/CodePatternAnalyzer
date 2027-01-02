"""Stylometric features: how Python code *looks*, independent of what it does.

24 numbers per file: indentation habit, blank-line and comment density, line-length profile, quote
style, identifier casing, spacing around operators and after commas, and how often the author reaches
for type hints, f-strings, comprehensions, lambdas, classes and early returns.

On this corpus these beat every other representation measured (99.6% under repeated
cross-validation; see results/benchmark.md), and unlike n-gram counts or embeddings each one is a
habit a person can read and check.
"""

from __future__ import annotations

import io
import re
import tokenize
from collections import Counter

import numpy as np

# An assignment operator, with the whitespace before it: `=`, `+=`, `//=`, `**=` and so on, but not
# `==`, `!=`, `<=`, `>=` or `:=`. The lookbehind stops a match starting inside one of those.
_ASSIGN = re.compile(r"(?<![=!<>:+\-*/%&|^@])(\s?)(?:\*\*|//|<<|>>|[-+*/%&|^@])?=(?!=)")

# From Python 3.12 an f-string is tokenized as FSTRING_START ... FSTRING_END rather than one STRING,
# (and 3.14 adds TSTRING_START for t-strings), so counting STRING alone silently dropped f-strings from
# the quote-style feature there: the same file scored differently on 3.10 and on 3.12.
_STRING_STARTS = {tokenize.STRING} | {
    getattr(tokenize, name) for name in ("FSTRING_START", "TSTRING_START") if hasattr(tokenize, name)
}

STYLE_NAMES = [
    "indent_2", "indent_4", "indent_tabs", "blank_line_ratio", "comment_line_ratio",
    "inline_comment_ratio", "docstring_count", "mean_line_length", "p90_line_length",
    "long_line_ratio", "single_quote_share", "snake_case_share", "camel_case_share",
    "upper_constant_share", "spaces_around_eq", "space_after_comma", "type_hint_density",
    "fstring_density", "comprehension_density", "lambda_density", "self_density",
    "trailing_whitespace_ratio", "class_density", "return_density",
]


def style(code: str) -> np.ndarray:
    """How the code looks, independent of what it does."""
    lines = code.splitlines() or [""]
    n = len(lines)
    nonblank = [ln for ln in lines if ln.strip()]
    indents = Counter()
    for ln in nonblank:
        lead = len(ln) - len(ln.lstrip(" "))
        if ln.startswith("\t"):
            indents["tab"] += 1
        elif lead:
            indents[2 if lead % 4 else 4] += 1
    total_indent = max(sum(indents.values()), 1)
    lengths = np.array([len(ln) for ln in nonblank] or [0])

    names, singles, doubles, comments_inline = [], 0, 0, 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.NAME:
                names.append(tok.string)
            elif tok.type in _STRING_STARTS:
                body = tok.string.lstrip("rbuRBUfFtT")
                singles += body.startswith("'")
                doubles += body.startswith('"')
            elif tok.type == tokenize.COMMENT and tok.line.strip() and not tok.line.strip().startswith("#"):
                comments_inline += 1
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    idents = [w for w in names if not w.isupper() and len(w) > 1]
    snake = sum("_" in w and w.lower() == w for w in idents)
    camel = sum(bool(re.search(r"[a-z][A-Z]", w)) for w in idents)
    upper = sum(w.isupper() and len(w) > 1 for w in names)
    per_line = 1.0 / n
    # Whether the author puts a space before `=`. Scanning the whole operator matters: a window over
    # `[^=]=[^=]` starts at the `+` of `total += 1` and scored spaced augmented assignments as unspaced.
    spaced_before = [m.group(1) == " " for m in _ASSIGN.finditer(code)]
    return np.array([
        indents[2] / total_indent, indents[4] / total_indent, indents["tab"] / total_indent,
        1 - len(nonblank) / n,
        sum(ln.strip().startswith("#") for ln in lines) * per_line,
        comments_inline * per_line,
        code.count('"""') / 2 + code.count("'''") / 2,
        lengths.mean(), np.percentile(lengths, 90), (lengths > 79).mean(),
        singles / max(singles + doubles, 1),
        snake / max(len(idents), 1), camel / max(len(idents), 1), upper / max(len(names), 1),
        # No assignments says nothing about the habit, so score it neutral rather than "never spaces".
        sum(spaced_before) / len(spaced_before) if spaced_before else 0.5,
        code.count(", ") / max(code.count(","), 1),
        len(re.findall(r"\)\s*->|:\s*(int|str|list|dict|List|Dict|Optional|bool|float)\b", code)) * per_line,
        len(re.findall(r"\bf[\"']", code)) * per_line,
        len(re.findall(r"\[[^\]]+\bfor\b[^\]]+\bin\b", code)) * per_line,
        code.count("lambda") * per_line, code.count("self.") * per_line,
        sum(ln != ln.rstrip() for ln in lines) * per_line,
        len(re.findall(r"^\s*class\s", code, flags=re.M)) * per_line,
        len(re.findall(r"\breturn\b", code)) * per_line,
    ], dtype=float)

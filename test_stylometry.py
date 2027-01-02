"""Unit tests for the 24 stylometric features. The served model (model.json) was trained on exactly
these definitions, so the tests pin behaviour: changing a feature means retraining and re-running
benchmark.py, not just making a test pass."""

import numpy as np
import pytest

from stylometry import STYLE_NAMES, style


def feat(code):
    return dict(zip(STYLE_NAMES, style(code)))


FOUR_SPACE = '''\
def add(a: int, b: int) -> int:
    """Add two numbers."""
    total = a + b
    return total
'''

TWO_SPACE_CAMEL = '''\
def addNumbers(firstValue,secondValue):
  resultValue=firstValue+secondValue
  return resultValue
'''


def test_one_value_per_name_all_finite():
    for code in (FOUR_SPACE, TWO_SPACE_CAMEL, "", "x", "\n\n\n"):
        v = style(code)
        assert v.shape == (len(STYLE_NAMES),) == (24,)
        assert np.isfinite(v).all(), code


def test_shares_and_ratios_stay_in_unit_interval():
    bounded = [n for n in STYLE_NAMES if n.endswith(("_share", "_ratio")) or n.startswith("indent_")]
    for code in (FOUR_SPACE, TWO_SPACE_CAMEL, "\tx = 1\n", "# only a comment\n"):
        f = feat(code)
        for name in bounded:
            assert 0.0 <= f[name] <= 1.0, (name, code)


def test_deterministic():
    assert np.array_equal(style(FOUR_SPACE), style(FOUR_SPACE))


def test_indentation_habit():
    four, two, tabs = feat(FOUR_SPACE), feat(TWO_SPACE_CAMEL), feat("if x:\n\ty = 1\n")
    assert four["indent_4"] == 1 and four["indent_2"] == 0
    assert two["indent_2"] == 1 and two["indent_4"] == 0
    assert tabs["indent_tabs"] == 1


def test_identifier_casing():
    assert feat(TWO_SPACE_CAMEL)["camel_case_share"] > 0.5
    assert feat("first_value = 1\nsecond_value = first_value\n")["snake_case_share"] == 1
    assert feat("MAX_SIZE = 10\n")["upper_constant_share"] > 0


def test_spacing_around_equals_and_after_commas():
    spaced, tight = feat(FOUR_SPACE), feat(TWO_SPACE_CAMEL)
    assert spaced["spaces_around_eq"] == 1 and tight["spaces_around_eq"] == 0
    assert feat("f(a, b, c)\n")["space_after_comma"] == 1
    assert feat("f(a,b,c)\n")["space_after_comma"] == 0


def test_quote_style():
    assert feat("a = 'x'\nb = 'y'\n")["single_quote_share"] == 1
    assert feat('a = "x"\n')["single_quote_share"] == 0
    # prefixes are stripped before reading the quote
    assert feat("a = f'{x}'\nb = rb'y'\n")["single_quote_share"] == 1


def test_comments_are_split_into_full_line_and_inline():
    f = feat("# heading\nx = 1  # why\ny = 2\n")
    assert f["comment_line_ratio"] == pytest.approx(1 / 3)
    assert f["inline_comment_ratio"] == pytest.approx(1 / 3)


def test_docstrings_type_hints_and_returns():
    f = feat(FOUR_SPACE)
    assert f["docstring_count"] == 1
    assert f["type_hint_density"] > 0
    assert f["return_density"] == pytest.approx(1 / 4)
    assert feat(TWO_SPACE_CAMEL)["type_hint_density"] == 0


def test_idioms():
    code = "xs = [i * 2 for i in range(3)]\nf = lambda v: v\ns = f'{xs}'\nclass A:\n    def m(self):\n        self.v = 1\n"
    f = feat(code)
    for name in ("comprehension_density", "lambda_density", "fstring_density", "class_density", "self_density"):
        assert f[name] > 0, name


def test_line_length_profile():
    f = feat("x = 1\n" + "y = '" + "a" * 90 + "'\n")
    assert f["long_line_ratio"] == 0.5
    assert f["p90_line_length"] > 79 > f["mean_line_length"] > 5


def test_trailing_whitespace_and_blank_lines():
    f = feat("x = 1   \n\ny = 2\n")
    assert f["trailing_whitespace_ratio"] == pytest.approx(1 / 3)
    assert f["blank_line_ratio"] == pytest.approx(1 / 3)


@pytest.mark.parametrize("code", ["def broken(:\n", "s = '''unterminated\n", "if x:\n  y\n    z\n"])
def test_unparseable_code_still_gets_layout_features(code):
    f = feat(code)
    assert np.isfinite(list(f.values())).all()
    assert f["mean_line_length"] > 0


def test_formatter_moves_the_features_it_should():
    """black normalises spacing and quotes; the features that carry authorship should move with it."""
    before, after = feat("x=f(a,b)\ns='q'\n"), feat('x = f(a, b)\ns = "q"\n')
    assert before["spaces_around_eq"] < after["spaces_around_eq"]
    assert before["space_after_comma"] < after["space_after_comma"]
    assert before["single_quote_share"] > after["single_quote_share"]



@pytest.mark.parametrize("code, expected", [
    ("total += 1\n", 1), ("total+=1\n", 0), ("x //= 2\n", 1), ("x **= 2\n", 1), ("x: int = 1\n", 1),
])
def test_augmented_and_annotated_assignments_are_scored_by_their_spacing(code, expected):
    """Regression for #5: a window over [^=]=[^=] started at the '+' and scored 'total += 1' unspaced."""
    assert feat(code)["spaces_around_eq"] == expected


@pytest.mark.parametrize("code", ["if a == b: pass\n", "if a >= b: pass\n", "if (n := 3): pass\n"])
def test_comparisons_and_walrus_are_not_assignments(code):
    # no assignment at all is neutral, not evidence the author never spaces '='
    assert feat(code)["spaces_around_eq"] == 0.5


def test_fstrings_count_toward_quote_style_on_every_python_version():
    # Python 3.12 tokenizes f-strings as FSTRING_START, not STRING, so they used to be skipped there.
    code = "a = f'x{b}'\nc = f'y'\nd = \"z\"\n"
    share = style(code)[STYLE_NAMES.index("single_quote_share")]
    assert share == pytest.approx(2 / 3)

"""ZWNJ restoration rules for Persian display text.

Inputs are built by concatenation (`J("نماد", "ها")`) rather than written as
literals, because a project-wide normalisation pass would otherwise rewrite the
fixture itself and the test would pass without exercising anything.
"""

from __future__ import annotations

import pytest

from live.text import ZWNJ, fix_zwnj


def J(*parts: str) -> str:
    """Join with no separator — the un-normalised form under test."""
    return "".join(parts)


@pytest.mark.parametrize("raw,expected", [
    (J("نماد", "ها"), "نماد" + ZWNJ + "ها"),
    (J("پارامتر", "ها"), "پارامتر" + ZWNJ + "ها"),
    (J("سفارش", "ها"), "سفارش" + ZWNJ + "ها"),
    (J("روز", "های"), "روز" + ZWNJ + "های"),
    (J("خطا", "های"), "خطا" + ZWNJ + "های"),
    (J("کتاب", "هایی"), "کتاب" + ZWNJ + "هایی"),
    (J("آن", "ها"), "آن" + ZWNJ + "ها"),
    (J("می", "شود"), "می" + ZWNJ + "شود"),
    (J("نمی", "شود"), "نمی" + ZWNJ + "شود"),
    (J("می", "کند"), "می" + ZWNJ + "کند"),
    (J("می", "میرد"), "می" + ZWNJ + "میرد"),
    (J("به", "عنوان"), "به" + ZWNJ + "عنوان"),
    (J("به", "صورت"), "به" + ZWNJ + "صورت"),
])
def test_missing_zwnj_is_restored(raw, expected):
    assert fix_zwnj(raw) == expected


@pytest.mark.parametrize("word", [
    "تنها", "بها", "رها", "میدان", "میلیون", "میلیارد", "میانگین", "میدکو",
    "خدایی", "آشنایی", "تنهایی", "گرانبها",
])
def test_real_words_are_left_alone(word):
    assert fix_zwnj(word) == word


@pytest.mark.parametrize("raw,expected", [
    (J("خان", "های"), "خانه" + ZWNJ + "ای"),
    (J("دور", "های"), "دوره" + ZWNJ + "ای"),
    (J("معامل", "های"), "معامله" + ZWNJ + "ای"),
    (J("انت", "های"), "انت ها" + ZWNJ + "ی"),
])
def test_indefinite_forms_split_after_the_final_heh(raw, expected):
    assert fix_zwnj(raw) == expected


def test_already_correct_text_is_untouched():
    text = "نماد" + ZWNJ + "ها و می" + ZWNJ + "شود"
    assert fix_zwnj(text) == text


def test_other_characters_are_preserved():
    text = "۱۲۳ (" + J("نماد", "ها") + ") 4.5% — خبر"
    out = fix_zwnj(text)
    assert "۱۲۳" in out and "4.5%" in out and "—" in out
    assert len(out) == len(text) + 1     # exactly one ZWNJ inserted


def test_empty_and_none_are_safe():
    assert fix_zwnj("") == ""
    assert fix_zwnj(None) is None


def test_static_ui_has_no_glued_plural_or_progressive_tokens():
    """Source UI copy must not ship tokens like «نمیشود» or «نمادها»."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    pat = re.compile(r"[\u0600-\u06FF]+")
    allowed = {"انتهای", "منهای"}  # keys of the explicit JS rule table
    bad = []
    for path in list((root / "live/static").glob("*.html")) + list((root / "live/static").glob("*.js")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in pat.finditer(line):
                w = m.group(0)
                if w in allowed:
                    continue
                if fix_zwnj(w) != w:
                    bad.append(f"{path.name}:{i}:{w}")
    assert not bad, "glued Persian tokens: " + ", ".join(bad[:20])


def test_static_ui_has_no_glued_plural_or_progressive_tokens():
    """Source UI copy must not ship tokens like «نمیشود» or «نمادها»."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    pat = re.compile(r"[\u0600-\u06FF]+")
    allowed = {"انتهای", "منهای"}  # keys of the explicit JS rule table
    bad = []
    for path in list((root / "live/static").glob("*.html")) + list((root / "live/static").glob("*.js")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in pat.finditer(line):
                w = m.group(0)
                if w in allowed:
                    continue
                if fix_zwnj(w) != w:
                    bad.append(f"{path.name}:{i}:{w}")
    assert not bad, "glued Persian tokens: " + ", ".join(bad[:20])

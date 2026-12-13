"""Display text must not leak stored half-spaces into the UI."""

from __future__ import annotations

from live import display_text


def test_clean_replaces_half_space_with_space():
    assert display_text.clean("خبر تحلیل\u200cشده") == "خبر تحلیل شده"
    assert display_text.clean("اطلاعیه\u200cها") == "اطلاعیه ها"
    assert display_text.clean(None) == ""


def test_clean_fields_only_touches_strings():
    row = {"text": "داده\u200cها", "count": 3, "other": None}
    out = display_text.clean_fields(row, "text", "count", "other")
    assert out["text"] == "داده ها"
    assert out["count"] == 3
    assert out["other"] is None

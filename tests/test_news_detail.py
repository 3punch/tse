"""Click-through Codal letter detail: safe URL handling and readable text."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, codal


class _Response:
    status_code = 200
    encoding = "utf-8"

    def __init__(self, text):
        self.text = text


def test_letter_detail_extracts_visible_text(monkeypatch):
    html = ("<html><head><title>شفاف سازی</title><style>.x{}</style></head>"
            "<body><h1>عنوان اعلامیه</h1><p>متن کامل اعلامیه برای آزمون.</p>"
            "<script>bad()</script></body></html>")
    monkeypatch.setattr(codal.requests, "get",
                        lambda *a, **k: _Response(html))
    out = codal.letter_detail("/Reports/Decision.aspx?LetterSerial=x")
    assert out["ok"] is True
    assert out["title"] == "شفاف سازی"
    assert "متن کامل اعلامیه" in out["text"]
    assert "bad()" not in out["text"]


def test_sentence_clip_ends_on_punctuation():
    text = "جملهٔ اول تمام شد. جملهٔ دوم ناتمام ماند"
    clipped, truncated = codal._sentence_clip(text, 30)
    assert clipped == "جملهٔ اول تمام شد."
    assert truncated is True


def test_letter_detail_rejects_non_codal_urls():
    with pytest.raises(ValueError):
        codal.letter_detail("https://example.com/Reports/x")
    with pytest.raises(ValueError):
        codal.letter_detail("https://codal.ir/other/x")


def test_letter_endpoint_validation(monkeypatch):
    original = codal.letter_detail
    monkeypatch.setattr(api.codal, "letter_detail",
                        lambda url: {"ok": True, "text": "متن"})
    client = TestClient(api.app)
    assert client.get("/api/codal/letter", params={
        "url": "/Reports/Decision.aspx?LetterSerial=x"}).status_code == 200
    monkeypatch.setattr(api.codal, "letter_detail", original)
    assert client.get("/api/codal/letter", params={
        "url": "https://example.com/Reports/x"}).status_code == 422

"""Small, dependency-free CSV exports for the dashboard."""

from __future__ import annotations

import csv
import io

BOM = "\ufeff"


def _csv(headers: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    buf.write(BOM)
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue()


def analysis_csv(dto: dict) -> str:
    rows = []
    for item in dto.get("symbols", []):
        rows.append([item.get("symbol", ""), item.get("reason", ""),
                     " | ".join(item.get("warnings") or [])])
    return _csv(["نماد", "دلیل بررسی", "هشدارها"], rows)


def codal_csv(dto: dict) -> str:
    rows = []
    for item in dto.get("items", []):
        rows.append([item.get("symbol", ""), item.get("published_at_jalali", ""),
                     item.get("published_at", ""), item.get("title", ""),
                     item.get("url", "")])
    return _csv(["نماد", "تاریخ جلالی", "تاریخ میلادی", "عنوان", "پیوند"], rows)


def watchlist_csv(symbols: list[str]) -> str:
    return _csv(["نماد"], [[s] for s in symbols])


def corporate_csv(items: list[dict]) -> str:
    rows = [[x.get("symbol", ""), x.get("d_even", ""), x.get("kind", ""),
             x.get("ratio", ""), x.get("close_adjusted", ""),
             x.get("close_unadjusted", ""), x.get("corporate_type_code", "")]
            for x in items]
    return _csv(["نماد", "تاریخ", "نوع", "نسبت", "قیمت تعدیلشده",
                 "قیمت تعدیلنشده", "کد نوع"], rows)

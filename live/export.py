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


def filter_csv(dto: dict) -> str:
    rows = []
    for item in dto.get("items", []):
        rows.append([
            item.get("symbol", ""), item.get("name", ""), item.get("sector", ""),
            item.get("price", ""), item.get("change_pct", ""),
            item.get("ret_5", ""), item.get("ret_20", ""),
            item.get("value", ""), item.get("as_of", ""),
            "متوقف" if item.get("halted") else "",
            "داده کهنه" if item.get("data_stale") else "",
        ])
    return _csv(["نماد", "نام", "صنعت", "قیمت", "رشد امروز (٪)", "رشد ۵ جلسه (٪)",
                 "رشد ۲۰ جلسه (٪)", "ارزش معاملات (ریال)", "تاریخ داده",
                 "وضعیت", "تازگی"], rows)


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

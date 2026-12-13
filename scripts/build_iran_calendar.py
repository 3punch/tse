"""Build `live/iran_holidays.json` from an upstream Jalali holiday dataset.

Why a generated table and not a rule
------------------------------------
The solar (fixed-date) holidays are pure arithmetic: 1 Farvardin, 12 Farvardin,
14 Khordad, 22 Bahman, the last day of Esfand. They are derived in
`live/calendar_ir.py` from `jdatetime` and never drift.

The *lunar* holidays (Ramadan, Muharram, the prophet's birthday, ...) are not.
Their Gregorian date moves ~11 days every year and is fixed by an astronomical
observation that no arithmetic in this repo can reproduce. Guessing them —
interpolating, or copying one year's pattern and shifting — produces a calendar
that is right most years and silently wrong in exactly the years people rely on
it. So the lunar dates are a **committed table with a source**, not a formula.

Source
------
`hasan-ahani/shamsi-holidays` — a scraper that writes one JSON per Jalali year
with a per-day `is_holiday` flag and the event names behind it. It is data, not
code, and it is reproducible: this script fetches it, keeps only the lunar
entries, and writes a small auditable file into the repo.

The upstream table is a *civil* holiday list (national + religious). It is not
published by the exchange, which also closes for mourning periods, weather, and
its own operational reasons. That distinction is why `live/calendar_ir.py`
keeps prediction and observation in separate layers — see that module.

Usage
-----
    python scripts/build_iran_calendar.py            # rewrite the JSON
    python scripts/build_iran_calendar.py --check    # fail if it would change

Needs network (api.github.com). The committed JSON means nothing else does.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

import jdatetime

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "live" / "iran_holidays.json"

UPSTREAM = "hasan-ahani/shamsi-holidays"
API = f"https://api.github.com/repos/{UPSTREAM}/contents/holidays/{{year}}.json"

# Jalali years to cover. 1398 starts 2019-03-21; 1410 ends 2032-03-19. Wide
# enough for the bar store (starts 2021) and for forward planning, and every
# year in it is backed by the source rather than extrapolated.
YEARS = range(1398, 1411)

# Fixed solar holidays, (month, day) -> name. Anything the source marks as a
# holiday on one of these dates is treated as solar and skipped here, so the
# table stays *only* the part arithmetic cannot produce.
SOLAR = {
    (1, 1): "نوروز",
    (1, 2): "عیدنوروز",
    (1, 3): "عیدنوروز",
    (1, 4): "عیدنوروز",
    (1, 12): "روز جمهوری اسلامی",
    (1, 13): "سیزده بدر",
    (3, 14): "رحلت امام خمینی",
    (3, 15): "قیام ۱۵ خرداد",
    (11, 22): "پیروزی انقلاب اسلامی",
    (12, 29): "روز ملی شدن صنعت نفت ایران",
}

# Upstream names carry bracketed annotations, e.g.
#   "شهادت حضرت علی علیه السلام [ ٢١ رمضان ]"   ->   "شهادت حضرت علی علیه السلام"
_BRACKET = re.compile(r"\s*\[[^\]]*\]\s*")
_MULTISPACE = re.compile(r"\s+")


def clean_name(raw: str) -> str:
    text = _BRACKET.sub("", raw or "")
    return _MULTISPACE.sub(" ", text).strip() or "تعطیل رسمی"


def solar_dates_for(jy: int) -> set[date]:
    """The derived solar holiday set for one Jalali year.

    The last day of Esfand is year-length dependent (29 or 30), so it is
    computed rather than listed; it is also the day before Nowruz.
    """
    out = {jdatetime.date(jy, m, d).togregorian() for m, d in SOLAR}
    last = jdatetime.date(jy, 12, 30) if jdatetime.date(jy, 12, 1).isleap() \
        else jdatetime.date(jy, 12, 29)
    out.add(last.togregorian())
    return out


def fetch_year(jy: int) -> list[dict]:
    url = API.format(year=jy)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw"})
    with urllib.request.urlopen(req, timeout=60) as fh:
        return json.loads(fh.read().decode("utf-8"))


def build() -> dict:
    """Lunar holidays per Jalali year, plus the manifest the reader checks."""
    lunar: dict[str, dict[str, str]] = {}
    upstream_counts: dict[str, int] = {}
    for jy in YEARS:
        rows = fetch_year(jy)
        solar = solar_dates_for(jy)
        year: dict[str, str] = {}
        total = 0
        for row in rows:
            if not row.get("is_holiday"):
                continue
            total += 1
            j, m, d = (int(x) for x in str(row["date"]).split("-"))
            g = jdatetime.date(j, m, d).togregorian()
            if g in solar:
                continue
            names = [clean_name(e.get("description", ""))
                     for e in row.get("events", []) if e.get("is_holiday")]
            # Several events can share a day; keep all of them, joined.
            year[g.isoformat()] = "؛ ".join(dict.fromkeys(names)) or "تعطیل رسمی"
        lunar[str(jy)] = dict(sorted(year.items()))
        upstream_counts[str(jy)] = total

    all_dates = [date.fromisoformat(d) for y in lunar.values() for d in y]
    return {
        "_comment": (
            "Lunar (moving) Iranian public holidays, generated by "
            "scripts/build_iran_calendar.py. Solar holidays are derived in "
            "live/calendar_ir.py and deliberately absent here."
        ),
        "source": UPSTREAM,
        "method": "per-day is_holiday flag minus the derived solar dates",
        "generated_by": "scripts/build_iran_calendar.py",
        "years": {str(YEARS.start): str(YEARS.stop - 1)},
        "coverage": {
            "first": min(all_dates).isoformat(),
            "last": max(all_dates).isoformat(),
            "years": len(lunar),
            "lunar_dates": sum(len(v) for v in lunar.values()),
            "upstream_holiday_days": sum(upstream_counts.values()),
        },
        "by_jalali_year": lunar,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the committed file differs from a fresh build")
    args = ap.parse_args(argv)

    built = build()
    text = json.dumps(built, ensure_ascii=False, indent=1, sort_keys=False) + "\n"

    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is stale — rerun without --check", file=sys.stderr)
            return 1
        print(f"{OUT} is up to date ({built['coverage']['lunar_dates']} dates)")
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    cov = built["coverage"]
    print(f"wrote {OUT.relative_to(ROOT)}: {cov['lunar_dates']} lunar dates "
          f"over {cov['years']} Jalali years ({cov['first']} → {cov['last']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

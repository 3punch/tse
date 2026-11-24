"""Strategy registry — the catalogue behind the assistant's strategy picker.

The point of this module is honesty, not choice. Every entry carries the verdict
it actually earned in a backtest, the report that produced it, and whether it is
wired into the live engine at all. A menu that only lists names would turn the
platform into a machine for finding a lucky winner: with 20 strategies the
expected maximum Sharpe from pure chance is 1.07 on this sample, while gold's
Sharpe is 1.79 (reports/STRATEGY_SWEEP_PROPOSAL.md).

Two classes of setting, deliberately separated:

    tunables   the user may change; affect the paper run only
    frozen     evidence-locked; changing them invalidates the verdict

`rule_hash` is written into every decision row, so a live run can always be
matched back to the evidence entry that authorised it.

    python -m live.strategies
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from live.config import ROOT

# Env override for Compose: runtime settings live outside the read-only image.
SETTINGS_PATH = Path(
    os.environ.get("TSE_SETTINGS_PATH", ROOT / "configs" / "user_settings.json"))

# ---------------------------------------------------------------------------
# Multiple-testing context, shown next to the picker rather than hidden
# ---------------------------------------------------------------------------
RESEARCH_CONTEXT = {
    "strategies_tested_total": 20,
    "sample_years": 5.23,
    "se_sharpe": 0.44,
    "expected_max_sharpe_by_chance": 1.07,
    "gold_sharpe": 1.79,
    "gold_cagr": 0.834,
    "cost_round_trip": 0.0125,
    "source": "reports/STRATEGY_SWEEP_PROPOSAL.md, reports/FINAL_NUMBER.md",
    "warning": "With 20 strategies the luckiest one scores Sharpe 1.07 by chance. "
               "Gold scored 1.79. Picking the best-looking result is not evidence.",
}

# ---------------------------------------------------------------------------
# Tunable parameters — user-editable, bounded
# ---------------------------------------------------------------------------
TUNABLES: dict[str, dict] = {
    "decision_mode": {
        "type": "enum", "options": ["llm", "heuristic"], "default": "llm",
        "label": "تصمیمگیرنده", "hint": "llm پیشنهاد میدهد؛ قواعد ایمنی veto میکنند",
    },
    "scorer": {
        "type": "enum", "options": ["h3", "momentum"], "default": "h3",
        "label": "امتیازدهنده", "hint": "h3 مدل تحقیقاتی است؛ momentum خط پایه شفاف",
    },
    "quantile": {
        "type": "float", "min": 0.50, "max": 0.99, "default": 0.90,
        "label": "آستانهٔ رتبه", "hint": "۰٫۹۰ یعنی بهترین نام از ۲۰ نام",
    },
    "rebalance_sessions": {
        "type": "int", "min": 1, "max": 60, "default": 10,
        "label": "دورهٔ بازنگری (جلسه)", "hint": "کمتر از ۳ یعنی گردش بالا و غلبهٔ کارمزد",
    },
    "sleeve": {
        "type": "float", "min": 0.0, "max": 1.0, "default": 0.30,
        "label": "سهم سهام از پرتفو", "hint": "بقیه در طلا نگه داشته میشود",
    },
    "cost_scenario": {
        "type": "enum", "options": ["main", "stress"], "default": "main",
        "label": "سناریوی هزینه", "hint": "اصلی ۱٫۲۵٪ · تنش ۲٫۶٪ رفتوبرگشت",
    },
    "news_backend": {
        "type": "enum", "options": ["auto", "ollama", "lexicon"], "default": "auto",
        "label": "منبع استخراج رویداد", "hint": "auto: ابتدا qwen محلی، سپس lexicon",
    },
    "news_min_confidence": {
        "type": "float", "min": 0.0, "max": 0.95, "default": 0.25,
        "label": "حداقل اطمینان اتصال خبر", "hint": "فقط نمایش؛ مسیر معامله سختگیرانه میماند",
    },
    "trading_enabled": {
        "type": "bool", "default": False,
        "label": "ثبت سفارش کاغذی", "hint": "پیشفرض خاموش: هیچ استراتژی سود اثباتشده ندارد",
    },
}

# Goal-oriented starting points. These are EXPERIENCE presets, not strategies:
# they only change paper-run behaviour, never the frozen research verdict.
GOALS: list[dict] = [
    {
        "id": "quiet",
        "label": "کمترین معامله و هزینه",
        "plain": "دیربهدیر نگاه میکند و سهم کمتری وارد میکند. مناسب وقتی میخواهی "
                 "کمتر جابهجا شوی و اثر کارمزد را ببینی.",
        "patch": {"rebalance_sessions": 40, "sleeve": 0.25,
                  "cost_scenario": "main"},
        "honest_note": "کم شدن معامله الزاماً سود نمیشود؛ فقط هزینه و گردش کمتر میشود.",
    },
    {
        "id": "balanced",
        "label": "تعادل پژوهشی",
        "plain": "هر حدود ماهانه یک بار ارزیابی میکند و نیمی از پول را روی سهم میگذارد. "
                 "نقطهٔ میانه برای مقایسه است.",
        "patch": {"rebalance_sessions": 20, "sleeve": 0.50,
                  "cost_scenario": "main"},
        "honest_note": "همچنان هیچ تضمینی وجود ندارد که از طلا جلو بزند.",
    },
    {
        "id": "responsive",
        "label": "واکنش سریعتر",
        "plain": "هر چند جلسه یک بار تصمیم میگیرد. تغییرات را زودتر میبینی، "
                 "ولی کارمزد هم زودتر جمع میشود.",
        "patch": {"rebalance_sessions": 5, "sleeve": 0.50,
                  "cost_scenario": "stress"},
        "honest_note": "در این بازار فرکانس بالا معمولاً دشمن سود است.",
    },
    {
        "id": "llm_research",
        "label": "پژوهش عامل LLM",
        "plain": "تصمیمگیرندهٔ LLM را روشن میکند و h3 را بهعنوان ورودی نگه میدارد. "
                 "همهٔ پیشنهادها در audit ثبت و veto میشوند.",
        "patch": {"decision_mode": "llm", "scorer": "h3",
                  "quantile": 0.90, "rebalance_sessions": 20,
                  "sleeve": 0.25, "cost_scenario": "main"},
        "honest_note": "G1 فقط صحت فرآیند را تأیید کرده؛ سودآوری LLM ثابت نشده است.",
    },
]

# Evidence-locked. Changing any of these makes the quoted verdict invalid.
FROZEN = {
    "label_barrier": {"up": 0.03, "dn": -0.015, "h": 3,
                      "unit": "excess vs gold"},
    "training": "purged walk-forward, purge=5, 16 folds, MIN_TRAIN=250",
    "calibration": "isotonic on prior years only",
    "execution": "next session open; no fill on limit-up open",
    "slippage": "5bp + 0.25 * range_pct * participation(0.20)",
    "cost_round_trip_main": 0.0125,
    "cost_round_trip_stress": 0.026,
    "kill_criteria": [
        "net excess vs gold < 0 after 30 trades",
        "realised IC < 0.05 for two consecutive years",
    ],
    "source": "configs/frozen_rule.yaml",
}

# ---------------------------------------------------------------------------
# The catalogue. `status` is explicit: research != selectable in the engine.
# ---------------------------------------------------------------------------
STRATEGIES: list[dict] = [
    {
        "id": "llm_agent",
        "name": "LLM decision agent (research)",
        "name_fa": "عامل تصمیمگیر LLM (پژوهش)",
        "status": "research",
        "scorer": "any",
        "rule_hash": "llm-agent-v1",
        "description": "یک LLM محلی پیشنهاد BUY/SELL/HOLD میدهد؛ قواعد سخت ایمنی "
                       "veto میکنند. هیچ توصیهای به معنای سودآوری نیست و معامله کاغذی است.",
        "evidence": {
            "verdict": "UNVALIDATED",
            "source": "configs/preregistration_llm.md",
        },
        "params": ["decision_mode", "scorer", "quantile", "rebalance_sessions",
                   "sleeve", "cost_scenario"],
    },
    {
        "id": "h3_top1",
        "name": "h3 — triple barrier",
        "name_fa": "h3 — کران سهگانه",
        "status": "live",
        "scorer": "h3",
        "rule_hash": "h3_triple_barrier_v1",
        "description": "CatBoost روی ۲۲ ویژگی؛ برچسب +۳٪/−۱.۵٪ در ۳ جلسه نسبت به طلا. "
                       "انتخاب بهترین نام از ۲۰ نام بالای صدک ۹۰.",
        "evidence": {
            "verdict": "NOT PROFITABLE",
            "ic": 0.1747, "auc": 0.607, "resolved_rows": 18349,
            "oos_total": -0.209, "oos_maxdd": -0.801,
            "net_per_trade": -0.019,
            "source": "reports/M5_profit_levers.md, scripts/backtest_h3.py",
        },
        "params": ["scorer", "quantile", "rebalance_sessions", "sleeve", "cost_scenario"],
    },
    {
        "id": "momentum_top1",
        "name": "Momentum — baseline",
        "name_fa": "مومنتوم — خط پایه",
        "status": "live",
        "scorer": "momentum",
        "rule_hash": "baseline_momentum_v1",
        "description": "بازده نسبی ۵ جلسه + تأیید روند. شفاف، بدون مدل. "
                       "هرگز نباید با خروجی تحقیق اشتباه گرفته شود.",
        "evidence": {
            "verdict": "NOT PROFITABLE",
            "total": -0.054, "cagr": -0.010, "sharpe": 0.16,
            "maxdd": -0.752, "trades": 294,
            "source": "scripts/backtest_momentum.py, live/config.py",
        },
        "params": ["scorer", "quantile", "rebalance_sessions", "sleeve", "cost_scenario"],
    },
    {
        "id": "gold_hold",
        "name": "Gold — buy and hold",
        "name_fa": "طلا — نگهداری",
        "status": "live",
        "scorer": None,
        "rule_hash": "gold_hold_v0",
        "description": "معیار (numeraire). تمام نتایج پروژه بر حسب این سنجیده میشوند. "
                       "تنها گزینهای است که عدد مثبت دارد.",
        "evidence": {
            "verdict": "BEST MEASURED",
            "total": 21.369, "cagr": 0.766, "sharpe": 2.09, "maxdd": -0.281,
            "source": "scripts/backtest_momentum.py, live/config.py",
        },
        "params": [],
    },
    {
        "id": "gold_overlay",
        "name": "Gold overlay — selective",
        "name_fa": "پوشش طلا — گزینشی",
        "status": "research",
        "scorer": "h3",
        "rule_hash": "gold_overlay_v1",
        "description": "پایه ۱۰۰٪ طلا؛ ۳۰٪ سهم فقط وقتی اطمینان مدل از دروازه رد شود. "
                       "شهود درست بود، نتیجه منفی.",
        "evidence": {
            "verdict": "NOT CONFIRMED",
            "best_gate": 0.80, "relative_to_gold": -0.075,
            "gross_per_trade": "1.4–2.7%", "cost_rt": 0.0125,
            "oos_2025_plus": -0.011,
            "source": "reports/GOLD_SWITCH_VERDICT.md",
        },
        "params": [],
    },
    {
        "id": "edge_sizing",
        "name": "Edge-proportional sizing",
        "name_fa": "وزندهی متناسب با لبه",
        "status": "research",
        "scorer": "h3",
        "rule_hash": "edge_sizing_v1",
        "description": "وزن = (سود پیشبینی − هزینه)، سقف ۱۵٪ هر نماد و ۶۰٪ کل. "
                       "ضرر را ۵ برابر کم کرد ولی همچنان منفی ماند.",
        "evidence": {
            "verdict": "IMPROVEMENT, STILL NEGATIVE",
            "before": -0.21, "after": [-0.042, -0.034],
            "source": "reports/GOLD_SWITCH_VERDICT.md, scripts/edge_sizing.py",
        },
        "params": [],
    },
    {
        "id": "allocator_3way",
        "name": "Three-way allocator",
        "name_fa": "تخصیصدهندهٔ سهگانه",
        "status": "research",
        "scorer": "h3",
        "rule_hash": "allocator_3way_v1",
        "description": "چرخش آزاد بین ۲۰ سهم، طلا و دلار با دروازهٔ هزینه. "
                       "بهترین نسخه تصمیمگیری هر ۳ جلسه.",
        "evidence": {
            "verdict": "NOT CONFIRMED",
            "cagr": 0.786, "gold_cagr": 0.834, "excess": -0.048,
            "maxdd": -0.567, "switches_per_year": 51,
            "source": "reports/allocator_design.md, fund_premium/allocator_results.csv",
        },
        "params": [],
    },
    {
        "id": "regime_conditional",
        "name": "Regime conditional",
        "name_fa": "تخصیص شرطی به رژیم",
        "status": "research",
        "scorer": "h3",
        "rule_hash": "regime_conditional_v1",
        "description": "سهم فقط در رژیم سهاممحور. پیشثبت و تست شد؛ "
                       "بهبود ظاهری صرفاً پرهیز از کارمزد بود، نه سیگنال.",
        "evidence": {
            "verdict": "NOT CONFIRMED",
            "cagr_vs_gold": -0.1605, "ci90": [-0.2907, -0.0637],
            "delta_vs_control": 0.2422,
            "zero_cost": -0.0877, "control_zero_cost": -0.0058,
            "source": "reports/regime_test.md (pre-reg da672a85)",
        },
        "params": [],
    },
    {
        "id": "equal_weight_stocks",
        "name": "Equal-weight stocks",
        "name_fa": "سبد وزن مساوی سهام",
        "status": "research",
        "scorer": None,
        "rule_hash": "equal_weight_v0",
        "description": "سبد ۲۰ سهم با وزن مساوی. بدترین نتیجهٔ اندازهگیری شده.",
        "evidence": {
            "verdict": "NOT PROFITABLE",
            "annualised_excess": -1.357, "max_relative_dd": -0.750,
            "source": "reports/base_comparison.csv",
        },
        "params": [],
    },
]


# ---------------------------------------------------------------------------
# User settings
# ---------------------------------------------------------------------------
def default_settings() -> dict:
    return {k: v["default"] for k, v in TUNABLES.items()}


def load_settings() -> dict:
    s = default_settings()
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            for k, v in saved.items():
                if k in s:
                    s[k] = v
        except (json.JSONDecodeError, OSError):
            pass
    return s


def validate(key: str, value) -> tuple[bool, str]:
    """Return (ok, reason). Never silently clamp a bad value."""
    spec = TUNABLES.get(key)
    if spec is None:
        return False, "unknown parameter"
    t = spec["type"]
    if t == "enum":
        return (value in spec["options"]), f"must be one of {spec['options']}"
    if t == "bool":
        return isinstance(value, bool), "must be true or false"
    if t in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False, "must be a number"
        if t == "int" and not isinstance(value, int):
            return False, "must be an integer"
        if not (spec["min"] <= value <= spec["max"]):
            return False, f"must be between {spec['min']} and {spec['max']}"
        return True, ""
    return False, "unsupported type"


def save_settings(patch: dict) -> tuple[dict, list[str]]:
    """Validate a partial patch, persist it, return (settings, errors)."""
    cur = load_settings()
    errors = []
    for k, v in patch.items():
        ok, why = validate(k, v)
        if ok:
            cur[k] = v
        else:
            errors.append(f"{k}: {why}")
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
    return cur, errors


def catalogue() -> dict:
    return {
        "context": RESEARCH_CONTEXT,
        "frozen": FROZEN,
        "tunables": TUNABLES,
        "settings": load_settings(),
        "strategies": STRATEGIES,
        "counts": {
            "total": len(STRATEGIES),
            "live": sum(s["status"] == "live" for s in STRATEGIES),
            "research": sum(s["status"] == "research" for s in STRATEGIES),
            "profitable": sum("BEST" in s["evidence"]["verdict"]
                              for s in STRATEGIES),
        },
    }


if __name__ == "__main__":
    c = catalogue()
    print(f"{c['counts']['total']} strategies "
          f"({c['counts']['live']} live, {c['counts']['research']} research)")
    for s in STRATEGIES:
        print(f"  [{s['status']:<8}] {s['id']:<22} {s['evidence']['verdict']}")

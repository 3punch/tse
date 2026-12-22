"""Iran Economy Knowledge Graph & multi-hop news/shock propagation.

Maps supply chains, ownership/holding links, sector peers, and macro drivers
across the 33 tracked TSE instruments. Given a headline, symbol shock, or macro
event, propagates 1st-, 2nd-, and 3rd-order ripple effects with transparent
paths (no black-box recommendation, strictly causal explanations).
"""

from __future__ import annotations

from collections import deque
from typing import Any

from live import config as cfg
from live import profiles

# Macro driver nodes
MACRO_NODES = [
    {"id": "دلار", "label": "نرخ ارز / دلار", "kind": "macro"},
    {"id": "طلا", "label": "طلای جهانی و داخلی", "kind": "macro"},
    {"id": "گاز_خوراک", "label": "نرخ و قطعی گاز خوراک", "kind": "macro"},
    {"id": "فلزات_جهانی", "label": "نرخ جهانی فلزات پایه", "kind": "macro"},
    {"id": "بهره", "label": "نرخ بهره و اوراق", "kind": "macro"},
    {"id": "نفت", "label": "نفت و فرآورده", "kind": "macro"},
]

# Curated structural edges: (source, target, relation, polarity, weight, explanation)
# polarity: +1 means positive correlation / shock transmits same sign; -1 means cost/inverse pressure.
STATIC_EDGES: list[tuple[str, str, str, int, float, str]] = [
    # Iron ore -> Steel -> Auto supply chain
    ("کگل", "فولاد", "supply_chain", 1, 0.70, "تأمین کنسانتره و گندله سنگ آهن برای فولادسازان"),
    ("کچاد", "فولاد", "supply_chain", 1, 0.70, "تأمین سنگ آهن و گندله برای زنجیره فولاد"),
    ("کگهر", "فولاد", "supply_chain", 1, 0.65, "تأمین گندله زنجیره فولاد"),
    ("فولاد", "فخوز", "peer", 1, 0.75, "هم گروه و همبستگی نرخ شمش و ورق فولادی"),
    ("فولاد", "کاوه", "peer", 1, 0.70, "هم گروه صنعت فولاد"),
    ("فولاد", "خودرو", "supply_chain", -1, 0.45, "افزایش نرخ ورق فولادی هزینه تولید خودروساز را بالا می برد"),
    ("فولاد", "خساپا", "supply_chain", -1, 0.45, "افزایش نرخ ورق فولادی هزینه تولید خودروساز را بالا می برد"),
    ("خودرو", "خساپا", "peer", 1, 0.80, "رقابت و همبستگی مستقیم در صنعت خودرو"),

    # Gas & Feedstock -> Petrochemicals & Refineries
    ("گاز_خوراک", "پارس", "macro_input", -1, 0.85, "قطعی یا افزایش نرخ گاز خوراک و سوخت پتروشیمی"),
    ("گاز_خوراک", "مارون", "macro_input", -1, 0.85, "وابستگی مستقیم پتروشیمی مارون به خوراک گاز و اتان"),
    ("گاز_خوراک", "زاگرس_مشابه_شمس", "macro_input", -1, 0.50, "هزینه انرژی در صنعت شیمیایی"),
    ("گاز_خوراک", "فارس", "macro_input", -1, 0.75, "هلدینگ خلیج فارس متأثر از خوراک مجتمع های زیرمجموعه"),
    ("گاز_خوراک", "فولاد", "macro_input", -1, 0.60, "قطعی گاز و برق تابستانی/زمستانی بر احیا و ذوب فولاد"),
    ("گاز_خوراک", "فخوز", "macro_input", -1, 0.65, "تأثیر مستقیم محدودیت گاز و برق بر تولید"),
    ("پارس", "مارون", "peer", 1, 0.70, "هم گروه صنعت پتروشیمی"),
    ("نفت", "شبندر", "macro_input", 1, 0.75, "همبستگی کرک اسپرد و موجودی پالایشگاه بندرعباس با نفت"),
    ("نفت", "شپنا", "macro_input", 1, 0.75, "همبستگی درآمد پالایش اصفهان با قیمت فرآورده و نفت"),
    ("نفت", "شتران", "macro_input", 1, 0.75, "همبستگی پالایش تهران با نرخ جهانی نفت و فرآورده"),
    ("شبندر", "شپنا", "peer", 1, 0.85, "هم گروه پالایشی"),
    ("شپنا", "شتران", "peer", 1, 0.85, "هم گروه پالایشی"),

    # Global metals & FX -> Exporters
    ("فلزات_جهانی", "فملی", "macro_output", 1, 0.90, "قیمت جهانی مس محور اصلی فروش ملی مس"),
    ("فلزات_جهانی", "فولاد", "macro_output", 1, 0.70, "نرخ جهانی فولاد و اسلب صادراتی"),
    ("فلزات_جهانی", "زنگان", "macro_output", 1, 0.75, "نرخ جهانی روی بر سودآوری صنعت روی"),
    ("دلار", "فملی", "macro_fx", 1, 0.85, "درآمد دلاری مس و تسعیر صادرات"),
    ("دلار", "فولاد", "macro_fx", 1, 0.80, "فروش صادراتی و قیمت پایه بورس کالا بر مبنای ارز"),
    ("دلار", "پارس", "macro_fx", 1, 0.85, "محصولات صادراتی پتروشیمی بر پایه ارز"),
    ("دلار", "مارون", "macro_fx", 1, 0.85, "فروش صادراتی پتروشیمی بر پایه ارز"),
    ("دلار", "شبندر", "macro_fx", 1, 0.80, "تسعیر ارزی کرک اسپرد پالایشی"),
    ("دلار", "عیار", "macro_fx", 1, 0.90, "بازتاب مستقیم نرخ ارز در صندوق طلا"),
    ("طلا", "عیار", "macro_output", 1, 0.95, "دارایی پایه صندوق طلا عیار"),
    ("دلار", "دجابر", "macro_fx", -1, 0.40, "هزینه واردات مواد اولیه دارویی و تأخیر قیمت گذاری"),
    ("بهره", "وبملت", "macro_rate", -1, 0.45, "فشار نرخ بهره و هزینه جذب سپرده بر حاشیه بانک"),
    ("بهره", "وبصادر", "macro_rate", -1, 0.45, "حساسیت هزینه تجهیز منابع بانکی به نرخ بهره"),
    ("بهره", "وتجارت", "macro_rate", -1, 0.45, "حساسیت بانک تجارت به نرخ سپرده و بازار بدهی"),
    ("وبملت", "وبصادر", "peer", 1, 0.75, "هم گروه بانکی"),
    ("وبصادر", "وتجارت", "peer", 1, 0.75, "هم گروه بانکی"),

    # Ownership & Holding links
    ("پارس", "فارس", "ownership", 1, 0.65, "مالکیت عمده هلدینگ خلیج فارس در پتروشیمی پارس"),
    ("شپنا", "تاپیکو", "ownership", 1, 0.55, "پرتفوی پالایشی و پتروشیمی تاپیکو"),
    ("تاپیکو", "شستا", "ownership", 1, 0.75, "زیرمجموعه کلیدی هلدینگ شستا"),
    ("فارس", "شستا", "ownership", 1, 0.50, "وابستگی سهامداری و پرتفوی هلدینگی"),
    ("فولاد", "وغدیر", "ownership", 1, 0.60, "سهام عمده پرتفوی غدیر در فولاد و انرژی"),
    ("مارون", "وغدیر", "ownership", 1, 0.55, "سهام پتروشیمی در سبد غدیر"),
    ("فولاد", "وامید", "ownership", 1, 0.55, "پرتفوی معدنی-فلزی گروه مدیریت سرمایه امید"),
    ("کگل", "وامید", "ownership", 1, 0.75, "مالکیت عمده سنگ آهن گل گهر توسط وامید"),
    ("کچاد", "وامید", "ownership", 1, 0.75, "مالکیت عمده چادرملو توسط وامید"),
    ("فولاد", "میدکو", "peer", 1, 0.65, "زنجیره مشترک معدن و فولاد"),
    ("کگل", "میدکو", "peer", 1, 0.60, "همبستگی زنجیره سنگ آهن"),
    ("پارس", "پارسان", "ownership", 1, 0.65, "پرتفوی متمرکز پتروشیمی گسترش نفت و گاز پارسیان"),
    ("شپنا", "پارسان", "ownership", 1, 0.55, "پرتفوی پالایشی پارسان"),
    ("فملی", "وغدیر", "ownership", 1, 0.45, "وزن دارایی فلزی در هلدینگ"),
    ("شستا", "سینرژی", "peer", 1, 0.35, "نماد های چندرشته ای / سرمایه گذاری"),
    ("شستا", "لوتوس", "peer", 1, 0.35, "پرتفوی مالی و صندوقی"),
    ("وبملت", "وپارس", "peer", 1, 0.70, "هم گروه بانکداری"),
    ("شبصیر", "پارس", "peer", 1, 0.55, "همبستگی زنجیره شیمیایی و پلیمری"),
    ("شمس", "پارس", "peer", 1, 0.50, "زنجیره شیمیایی"),
]

TOPIC_MAP: list[tuple[tuple[str, ...], str, int, str]] = [
    (("گاز", "قطعی گاز", "نرخ خوراک", "خوراک گاز", "انرژی"), "گاز_خوراک", 1, "شوک نرخ یا محدودیت گاز خوراک"),
    (("دلار", "ارز", "نیما", "توافقی", "نرخ ارز"), "دلار", 1, "تغییر نرخ ارز"),
    (("طلا", "انس", "سکه"), "طلا", 1, "تغییر قیمت طلا"),
    (("نفت", "برنت", "اوپک"), "نفت", 1, "تغییر نرخ جهانی نفت"),
    (("مس", "فولاد جهانی", "کامودیتی", "فلزات"), "فلزات_جهانی", 1, "تغییر نرخ جهانی فلزات"),
    (("بهره", "اوراق", "نرخ سود بانکی"), "بهره", 1, "تغییر نرخ بهره"),
]


def build_graph() -> dict[str, Any]:
    """Return full nodes and edges of the Iran Economy Knowledge Graph."""
    nodes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for m in MACRO_NODES:
        nodes.append(m)
        seen_ids.add(m["id"])

    for sym in cfg.product_universe():
        prof = profiles.get(sym)
        nodes.append({
            "id": sym,
            "label": sym,
            "kind": "symbol",
            "sector": prof.get("sector") or ("صندوق طلا" if sym == "عیار" else "بورس تهران"),
            "summary": prof.get("summary") or "",
        })
        seen_ids.add(sym)

    # Add same-sector weak peer edges for any symbol lacking explicit edges
    by_sector: dict[str, list[str]] = {}
    for n in nodes:
        if n["kind"] == "symbol" and n.get("sector"):
            by_sector.setdefault(n["sector"], []).append(n["id"])

    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()
    for src, dst, rel, pol, w, note in STATIC_EDGES:
        if src not in seen_ids or dst not in seen_ids:
            continue
        edges.append({
            "source": src,
            "target": dst,
            "relation": rel,
            "polarity": pol,
            "weight": w,
            "note": note,
        })
        edge_keys.add((src, dst, rel))
        # Peer & supply-chain backward visibility (weaker reverse signal for peers)
        if rel == "peer" and (dst, src, rel) not in edge_keys:
            edges.append({
                "source": dst,
                "target": src,
                "relation": rel,
                "polarity": pol,
                "weight": w,
                "note": note,
            })
            edge_keys.add((dst, src, rel))

    for sector, syms in by_sector.items():
        if len(syms) < 2:
            continue
        for i in range(len(syms) - 1):
            a, b = syms[i], syms[i + 1]
            if (a, b, "peer") not in edge_keys and (b, a, "peer") not in edge_keys:
                edges.append({
                    "source": a,
                    "target": b,
                    "relation": "peer",
                    "polarity": 1,
                    "weight": 0.45,
                    "note": f"هم گروه صنعت {sector}",
                })
                edges.append({
                    "source": b,
                    "target": a,
                    "relation": "peer",
                    "polarity": 1,
                    "weight": 0.45,
                    "note": f"هم گروه صنعت {sector}",
                })

    return {"nodes": nodes, "edges": edges}


def symbol_subgraph(symbol: str) -> dict[str, Any]:
    g = build_graph()
    direct_edges = [e for e in g["edges"] if e["source"] == symbol or e["target"] == symbol]
    neighbor_ids = {symbol}
    for e in direct_edges:
        neighbor_ids.add(e["source"])
        neighbor_ids.add(e["target"])
    sub_nodes = [n for n in g["nodes"] if n["id"] in neighbor_ids]
    return {"center": symbol, "nodes": sub_nodes, "edges": direct_edges}


def _detect_seed(text: str, explicit_source: str | None = None,
                 explicit_direction: str | None = None) -> tuple[str, int, str]:
    g = build_graph()
    node_ids = {n["id"] for n in g["nodes"]}
    src = str(explicit_source or "").strip()
    if src not in node_ids:
        src = ""
        for sym in cfg.product_universe():
            if sym in text:
                src = sym
                break
        if not src:
            for kws, macro_id, _, _ in TOPIC_MAP:
                if any(kw in text for kw in kws):
                    src = macro_id
                    break
    if not src:
        src = "دلار"

    d_str = str(explicit_direction or "").strip().lower()
    if d_str in ("positive", "+", "up"):
        sign = 1
    elif d_str in ("negative", "-", "down"):
        sign = -1
    else:
        neg_words = ("کاهش", "افت", "قطعی", "محدودیت", "زیان", "تحریم", "ریزش", "منفی", "توقف", "فشار")
        pos_words = ("افزایش", "رشد", "توافق", "گشایش", "مثبت", "رونق", "جهش", "سود")
        n_neg = sum(1 for w in neg_words if w in text)
        n_pos = sum(1 for w in pos_words if w in text)
        sign = -1 if n_neg > n_pos else 1

    # Gas shock inversion: "قطعی گاز" / "افزایش نرخ گاز" is positive on "گاز_خوراک" cost node
    # (edges from گاز_خوراک have polarity=-1 so cost pressure becomes negative for petrochems!)
    if src == "گاز_خوراک" and ("قطعی" in text or "افزایش نرخ" in text or "محدودیت" in text):
        sign = 1
    return src, sign, f"نقطه شروع اثر: {src}"


def propagate_news(
    text: str = "",
    *,
    source_node: str | None = None,
    direction: str | None = None,
    max_hops: int = 3,
) -> dict[str, Any]:
    """Propagate a news event or shock across the economy graph up to 3 hops."""
    g = build_graph()
    adj: dict[str, list[dict[str, Any]]] = {}
    for e in g["edges"]:
        adj.setdefault(e["source"], []).append(e)

    seed, seed_sign, seed_reason = _detect_seed(text, source_node, direction)
    max_h = max(1, min(4, int(max_hops)))

    # BFS keeping strongest path per node
    best: dict[str, dict[str, Any]] = {
        seed: {
            "node": seed,
            "hop": 0,
            "score": float(seed_sign),
            "path": [seed],
            "reasons": [seed_reason],
        }
    }
    q: deque[tuple[str, int, float, list[str], list[str]]] = deque([
        (seed, 0, float(seed_sign), [seed], [seed_reason])
    ])

    while q:
        cur, hop, val, path, reasons = q.popleft()
        if hop >= max_h:
            continue
        for edge in adj.get(cur, []):
            nxt = edge["target"]
            if nxt in path:
                continue
            nxt_val = val * float(edge["polarity"]) * float(edge["weight"]) * 0.85
            if abs(nxt_val) < 0.08:
                continue
            prev = best.get(nxt)
            if prev is None or abs(nxt_val) > abs(prev["score"]):
                nxt_path = [*path, nxt]
                nxt_reasons = [*reasons, f"{cur} → {nxt}: {edge['note']}"]
                best[nxt] = {
                    "node": nxt,
                    "hop": hop + 1,
                    "score": round(nxt_val, 3),
                    "path": nxt_path,
                    "reasons": nxt_reasons,
                    "relation": edge["relation"],
                }
                q.append((nxt, hop + 1, nxt_val, nxt_path, nxt_reasons))

    node_meta = {n["id"]: n for n in g["nodes"]}
    impacts = []
    for item in best.values():
        meta = node_meta.get(item["node"], {})
        sc = item["score"]
        impacts.append({
            **item,
            "kind": meta.get("kind", "symbol"),
            "sector": meta.get("sector", ""),
            "direction": "positive" if sc > 0 else "negative",
            "magnitude": round(min(1.0, abs(sc)), 3),
            "order_label": (
                "هسته" if item["hop"] == 0
                else ("اثر دست اول" if item["hop"] == 1
                      else ("اثر دست دوم" if item["hop"] == 2 else "اثر دست سوم"))
            ),
        })
    impacts.sort(key=lambda x: (x["hop"], -abs(x["score"])))
    return {
        "ok": True,
        "seed": seed,
        "seed_direction": "positive" if seed_sign > 0 else "negative",
        "max_hops": max_h,
        "impacts": impacts,
        "note": "پخش اثر ساختاری بر مبنای گراف روابط شرکتی و کلان است و توصیه خرید/فروش نیست.",
    }

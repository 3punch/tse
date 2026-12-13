"""
model_training.py — مدل سازی «رژیم + رتبه» برای سیستم ۵-دقیقه ای.
=======================================================================
پارadiگم پیشنهادی (درس شده از شکست مدل های tabular قبلی):

  مرحلهٔ ۱ — تشخیص رژیم (سطح 마이cro):
    ویژگی های macro + Bezirks-level sentiment → کلاسیفایر خفیف (LGBM depth≤3)
    خروجی: احتمال رژیم صعودی/نزولی/خنثی + verlieze conviction.

  مرحلهٔ ۲ — رتبه گذاری سهم ها (سطح cross-sectional):
    skor ترکیبی = z(momentum) + z(sentiment) + z(rel_strength) − pen(vol)
    به صورت پیش فرض از மதenden rule-based استفاده می شود (بدون مدل سیاه-caja).
    به اختیار: LGBM-rank با به Regolarization زیاد به عنوان second-layer.

  آموزش walk-forward: برای آزمون سال Y فقط روی داده های < Y آموزش می بیند.

هدف: به صورت deterministic و RAM-کم، سهمِ برتر (All-in) یا سبدِ بالا (Top-K)
را انتخاب کند.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple, Optional

import numpy as np
import pandas as pd

import config_5m as C

logger = logging.getLogger("trading_5m.model")

# ---------------------------------------------------------------------------
# ۱. کمک افزار: ز-score rolling (trailing)
# ---------------------------------------------------------------------------
def _zscore_series(s: pd.Series, window: int = 60) -> pd.Series:
    """ز-score trailed (فقط داده تا t)."""
    mu = s.rolling(window).mean()
    sd = s.rolling(window).std()
    return (s - mu) / (sd + 1e-9)

# ---------------------------------------------------------------------------
# فاز ۳ — Temperature Scaling برای احتمالات رژیم
# ---------------------------------------------------------------------------
def apply_temperature(proba, temperature: float = 1.0):
    """
    نرم سازی softmax با دما: p_i' = softmax(log(p_i) / T).
      T = 1 → بدون تغییر (هویت)؛  T > 1 → احتمالات قطبی ≈۰/۱ به سمت خنثی
      کشیده می شوند (گذار تدریجی سهام ↔ طلا در نقاط چرخش بازار)؛ T → ∞ → یکنواخت.
    ورودی: آرایهٔ (n, 3) احتمالات؛ خروجی: همان شکل، هر سطر جمع=۱.
    """
    p = np.asarray(proba, dtype=float)
    if temperature is None or abs(float(temperature) - 1.0) < 1e-12:
        return p
    t = max(float(temperature), 1e-6)
    logp = np.log(np.clip(p, 1e-12, 1.0)) / t
    logp -= logp.max(axis=1, keepdims=True)          # پایداری عددی
    e = np.exp(logp)
    return e / e.sum(axis=1, keepdims=True)

# ---------------------------------------------------------------------------
# ۲. Skor ترکیبی rule-based (بدون مدل سیاه-caja)
# ---------------------------------------------------------------------------
def composite_stock_score(X: pd.DataFrame, y: pd.DataFrame,
                          symbols: List[str],
                          lookback: int = 60,
                          weights: Optional[Tuple[float, float, float, float, float]] = None
                          ) -> pd.DataFrame:
    """
    محاسبه ی skor ترکیبی برای هر سهم در هر نوبت t (فقط از X{t} استفاده می کند).

    Skor = w_mom * z(mom_60) + w_sent * z(sentiment) + w_rel * z(rel_strength)
           − w_vol * z(vol_240) − w_limit * (is_up_limit OR is_down_limit)

    خروجی: DataFrame index=t, columns=symbols، مقدار skor در [-∞, +∞].
    """
    # پیش فرض: برندهٔ sweep — بهترین Sharpe در اعتبارسنجی hold-out (2024–2025)
    # w_mom, w_sent, w_rel, w_vol, w_limit
    w_mom, w_sent, w_rel, w_vol, w_limit = weights or (0.30, 0.20, 0.40, 0.10, 0.30)

    scores = pd.DataFrame(index=X.index, columns=symbols, dtype=float)

    # collecte raw components per symbol
    # (فاز ۳ — اگر ستون مقطعی cs_ موجود باشد از آن استفاده کن: بازار-خنثی،
    #  بدون پنجرهٔ زمانیِ lagدار؛ وگرنه fallback به نسخهٔ خام + z زمانی)
    comp: Dict[str, Dict[str, pd.Series]] = {}
    for sym in symbols:
        _mom_raw = X.get(f"{sym}_ret_60", pd.Series(0.0, index=X.index))
        _mom_cs = X.get(f"{sym}_cs_ret_60")
        _mom_cs = _mom_cs if _mom_cs is not None else _mom_raw
        _mva_raw = X.get(f"{sym}_mom_vol_adj_60", pd.Series(0.0, index=X.index))
        _mva_cs = X.get(f"{sym}_cs_mom_vol_adj_60")
        _mva_cs = _mva_cs if _mva_cs is not None else _mva_raw
        _rs_raw = X.get(f"{sym}_rel_strength_mom20", pd.Series(0.0, index=X.index))
        _rs_cs = X.get(f"{sym}_cs_rel_strength_mom20")
        _net_raw = X.get(f"{sym}_net_flow_12", pd.Series(0.0, index=X.index))
        _net_cs = X.get(f"{sym}_cs_net_flow_12")
        _net_cs = _net_cs if _net_cs is not None else _net_raw
        comp[sym] = {
            "mom": _mom_raw, "mom_cs": _mom_cs,
            "mom_vol_adj": _mva_raw, "mom_vol_adj_cs": _mva_cs,
            "rel_strength": _rs_raw,
            "rel_strength_cs": _rs_cs if _rs_cs is not None else _rs_raw,
            "net_flow_cs": _net_cs,
            "vol": X.get(f"{sym}_vol_240", pd.Series(0.0, index=X.index)),
            "up_limit": X.get(f"{sym}_is_up_limit", pd.Series(0.0, index=X.index)),
            "down_limit": X.get(f"{sym}_is_down_limit", pd.Series(0.0, index=X.index)),
        }

    # global sentiment (same for all stocks)
    sent = X["news_sentiment_smooth_60"].fillna(0.0) if "news_sentiment_smooth_60" in X.columns else pd.Series(0.0, index=X.index)
    sent_z = _zscore_series(sent, lookback)

    for sym in symbols:
        c = comp[sym]
        # فاز ۳: مؤلفهٔ مقطعیِ آماده (میانگین صفر/واریانس واحد در مقطع t)
        # مستقیم مصرف می شود؛ fallback خام → z زمانی (سازگار با فاز ۲)
        if f"{sym}_cs_ret_60" in X.columns:
            mom_z = c["mom_cs"].fillna(0.0)
            mom_adj_z = c["mom_vol_adj_cs"].fillna(0.0)
        else:
            mom_z = _zscore_series(c["mom"], lookback)
            mom_adj_z = _zscore_series(c["mom_vol_adj"], lookback)
        if f"{sym}_cs_rel_strength_mom20" in X.columns:
            rel_z = c["rel_strength_cs"].fillna(0.0)
        else:
            rel_z = _zscore_series(c["rel_strength"], lookback)
        vol_z = _zscore_series(c["vol"], lookback)
        limit_flag = c["up_limit"] + c["down_limit"]  # 0,1,2

        scores[sym] = (w_mom * (0.5 * mom_z + 0.5 * mom_adj_z)
                       + w_sent * sent_z
                       + w_rel * rel_z
                       - w_vol * vol_z
                       - w_limit * limit_flag)

    return scores

# ---------------------------------------------------------------------------
# ۳. تشخیص رژیم بازار (سطح 마이cro)
# ---------------------------------------------------------------------------
class RegimeDetector:
    """
    کلاسیفایر خفیف رژیم بازار: bull / bear / neutral.
    ورودی: ویژگی های macro + aggregate sentiment (سطح بازار، نه سهمی).
    خروجی: (prob_bear, prob_neutral, prob_bull) در [0,1].
    """

    def __init__(self):
        self.model = None
        self.feature_cols: List[str] = []

    def _macro_feature_frame(self, X: pd.DataFrame) -> pd.DataFrame:
        """استخراج ویژگی هایmacro از X (ستون های بدون prefix سهم)."""
        macro_cols = [c for c in X.columns if c in (
            "gold_ret_5m", "gold_ret_60", "usd_ret_5m", "usd_ret_60",
            "gold_over_usd_ret_60", "gold_over_tse_ret_60",
            "gold_regime_bull", "tse_ew_ret_60", "tse_ew_vol_60",
            "news_sentiment_mean", "news_sentiment_smooth_60",
            "news_article_count", "news_is_fresh")]
        return X[macro_cols].fillna(0.0)

    def fit(self, X: pd.DataFrame, train_end: pd.Timestamp) -> "RegimeDetector":
        """آموزش روی داده های < train_end."""
        Xm = self._macro_feature_frame(X)
        tr = Xm.index < train_end
        Xtr = Xm.loc[tr]
        if len(Xtr) < C.MIN_TRAIN_ROWS:
            self.model = None
            return self

        self.feature_cols = list(Xtr.columns)
        # هدف رژیم: بر اساس gold_over_tse_ret_60 — فاز ۲: معنا از دید «سهام»:
        #   طلا بر بورس می چربد (gt > +۱٪)  → نزولی/ریسک-آف (به طلا برو)
        #   بورس بر طلا می چربد (gt < −۱٪) → صعودی (در سهام بمان)
        # (قبلاً برعکس برچسب زده می شد: در ریزشِ ۲۰۲۴–۲۵ «صعودی» تشخیص داده
        #  می شد و سبد به جای طلا نقد می ماند → بازده منفی واقعی.)
        gt = Xtr.get("gold_over_tse_ret_60", pd.Series(0.0, index=Xtr.index))
        y_regime = pd.Series(1, index=Xtr.index)  # default neutral
        y_regime[gt > 0.01] = 0   # bear: gold outperforms TSE → risk-off
        y_regime[gt < -0.01] = 2   # bull: TSE outperforms gold → stay in stocks

        if y_regime.nunique() < 2:
            self.model = None
            return self

        try:
            from lightgbm import LGBMClassifier
            self.model = LGBMClassifier(
                n_estimators=100, learning_rate=0.05, num_leaves=8,
                max_depth=3, min_child_samples=50, reg_lambda=2.0,
                random_state=C.RANDOM_SEED, n_jobs=1, verbose=-1)
            self.model.fit(Xtr, y_regime)
        except ImportError:  # pragma: no cover
            logger.warning("lightgbm در دسترس نیست — RegimeDetector غیرفعال می شود")
            self.model = None
        return self

    def predict_proba(self, x_row: pd.Series) -> Tuple[float, float, float]:
        """بازگشت (p_bear, p_neutral, p_bull) برای یک ردیف."""
        if self.model is None:
            return 0.33, 0.34, 0.33
        xv = x_row.reindex(self.feature_cols).fillna(0.0).to_frame().T
        try:
            proba = self.model.predict_proba(xv)[0]
            return float(proba[0]), float(proba[1]), float(proba[2])
        except Exception:  # pragma: no cover
            return 0.33, 0.34, 0.33

    def conviction(self, p_bear: float, p_neutral: float, p_bull: float) -> float:
        """معنوا/اطمینان از رژیم = max prob − 1/3 (بین ۰ و ۲/۳)."""
        return max(0.0, max(p_bear, p_neutral, p_bull) - 1.0 / 3.0)

# ---------------------------------------------------------------------------
# ۴. LightGBM ranker به عنوان second-layer (اختیاری، پرRAM نیست)
# ---------------------------------------------------------------------------
class StockRanker:
    """
    رتبهٔ بندی سهم ها با LGBM-rank (به Regolarization زیاد، depth کم).
    اگر lightgbm نصب نباشد یا داده کافی نباشد،None برمی گرداند و به
    composite_stock_score بازمی گردیم.
    """

    def __init__(self):
        self.model = None
        self.feature_cols: List[str] = []

    def fit(self, X: pd.DataFrame, y: pd.DataFrame,
            symbols: List[str], train_end: pd.Timestamp) -> "StockRanker":
        tr = X.index < train_end
        Xtr = X.loc[tr].fillna(0.0)
        if len(Xtr) < C.MIN_TRAIN_ROWS:
            self.model = None
            return self

        # target: برندم退ซมه سهم با بیشترین بازده آینده (ranking)
        ytr = y.loc[tr]
        best_sym = ytr.idxmax(axis=1)
        sym_to_idx = {s: i for i, s in enumerate(symbols)}
        y_enc = best_sym.map(sym_to_idx).fillna(-1).astype(int)
        valid = y_enc >= 0
        Xtr = Xtr.loc[valid]
        y_enc = y_enc.loc[valid]

        if y_enc.nunique() < 2:
            self.model = None
            return self

        # فقط ستون های مربوط به سهم ها (بدون macro/news shared)
        stock_cols = [c for c in Xtr.columns if any(s in c for s in symbols)]
        self.feature_cols = stock_cols
        Xtr = Xtr[stock_cols]

        try:
            from lightgbm import LGBMClassifier
            self.model = LGBMClassifier(
                n_estimators=150, learning_rate=0.05, num_leaves=16,
                max_depth=4, min_child_samples=100, reg_lambda=3.0,
                random_state=C.RANDOM_SEED, n_jobs=1, verbose=-1)
            self.model.fit(Xtr, y_enc)
        except ImportError:  # pragma: no cover
            self.model = None
        return self

    def predict_proba(self, x_row: pd.Series, symbols: List[str]) -> Dict[str, float]:
        """احتمال اینکه هر سهم بهترین باشد (top-1)."""
        if self.model is None:
            return {s: 1.0 / len(symbols) for s in symbols}
        xv = x_row.reindex(self.feature_cols).fillna(0.0).to_frame().T
        try:
            proba = self.model.predict_proba(xv)[0]
            classes = self.model.classes_
            out = {}
            for cls, p in zip(classes, proba):
                out[symbols[int(cls)]] = float(p)
            for s in symbols:
                out.setdefault(s, 0.0)
            return out
        except Exception:  # pragma: no cover
            return {s: 1.0 / len(symbols) for s in symbols}

# ---------------------------------------------------------------------------
# ۵. Walker: skorynthesize combine rule-based + optional ML
# ---------------------------------------------------------------------------
def walkforward_scores(X: pd.DataFrame, y: pd.DataFrame,
                       symbols: List[str],
                       test_years: List[int] = None,
                       use_ml_ranker: bool = False,
                       score_weights=None) -> Tuple[pd.DataFrame, RegimeDetector]:
    """
    Producir skor هر سهم برای روز های آزمون، walk-forward.

    برای هر سال Y:
      - RegimeDetector.fit روی < Y
      - (اختیاراً) StockRanker.fit روی < Y
      - skor 합성 بر اساس composite_stock_score (+ ML ranker اگر فعال است)
    """
    years = test_years or C.YEARS
    all_scores: Dict[str, pd.Series] = {s: pd.Series(dtype=float) for s in symbols}

    regime = RegimeDetector()
    ranker = StockRanker() if use_ml_ranker else None

    # composite scores over full X (cached once)
    comp_scores = composite_stock_score(X, y, symbols, lookback=60,
                                        weights=score_weights)

    for Y in years:
        y_start = pd.Timestamp(f"{Y}-01-01")
        train_mask = X.index < y_start
        if train_mask.sum() < C.MIN_TRAIN_ROWS:
            logger.warning("skip year %d: insufficient train rows", Y)
            continue
        test_idx = X.index[X.index.year == Y]
        if len(test_idx) == 0:
            continue

        # fit regime + ranker on pre-Y data
        regime.fit(X, train_end=y_start - pd.Timedelta(minutes=5))
        if ranker is not None:
            ranker.fit(X, y, symbols, train_end=y_start - pd.Timedelta(minutes=5))

        for dt in test_idx:
            row = X.loc[dt]
            # regime conviction (فاز ۳: دمای config روی احتمالات خام)
            pb, pn, pu = regime.predict_proba(row)
            t_eff = getattr(C, "REGIME_TEMPERATURE", 1.0)
            if t_eff is not None and abs(float(t_eff) - 1.0) > 1e-12:
                pb, pn, pu = apply_temperature(np.array([[pb, pn, pu]]), t_eff)[0]
            conv = regime.conviction(pb, pn, pu)

            # base composite scores
            base = comp_scores.loc[dt] if dt in comp_scores.index else \
                pd.Series({s: 0.0 for s in symbols})

            # optional ML ranker adjustment
            if ranker is not None and ranker.model is not None:
                ml_probs = ranker.predict_proba(row, symbols)
                blended = {}
                for s in symbols:
                    blended[s] = 0.7 * base.get(s, 0.0) + 0.3 * ml_probs.get(s, 0.0)
                base = pd.Series(blended)

            # regime modulation: در رژیم نزولی با اعتماد بالا، skor همه را پایین آور
            if pb > pu and conv > C.REGIME_CONVICTION_THRESHOLD:
                base = base * 0.5

            for s in symbols:
                all_scores[s] = pd.concat([all_scores[s],
                                           pd.Series({dt: base.get(s, 0.0)})])

    scores = pd.DataFrame(all_scores)
    scores = scores[~scores.index.duplicated(keep="first")].sort_index()
    return scores, regime


# convenience wrapper (keep signature compatible with older code)
def composite_stock_score_cache(X: pd.DataFrame, y: pd.DataFrame,
                                 symbols: List[str], lookback: int = 60
                                 ) -> pd.DataFrame:
    return composite_stock_score(X, y, symbols, lookback=lookback)


# ---------------------------------------------------------------------------
# ۶. Helperهای walk-forward برای Sweep (یک بار fit رژیم، استفادهٔ چندباره)
# ---------------------------------------------------------------------------
def walkforward_regime_probs(X: pd.DataFrame,
                             test_years: List[int] = None,
                             temperature: float = None) -> pd.DataFrame:
    """
    احتمالات رژیم walk-forward: برای هر سال Y فقط روی داده های < Y آموزش،
    سپس پیش بینی نوبت های سال Y. خروجی: index=time, columns=p_bear/p_neutral/p_bull.

    فاز ۳: temperature — نرم سازی softmax (پیش فرض از config.REGIME_TEMPERATURE؛
    None یا 1.0 = خاموش).
    """
    years = test_years or C.YEARS
    t_eff = getattr(C, "REGIME_TEMPERATURE", 1.0) if temperature is None else temperature
    regime = RegimeDetector()
    frames: List[pd.DataFrame] = []
    for Y in years:
        y_start = pd.Timestamp(f"{Y}-01-01")
        if (X.index < y_start).sum() < C.MIN_TRAIN_ROWS:
            logger.warning("regime: skip year %d (insufficient train)", Y)
            continue
        test_idx = X.index[X.index.year == Y]
        if len(test_idx) == 0:
            continue
        regime.fit(X, train_end=y_start - pd.Timedelta(minutes=5))
        if regime.model is None:
            # بدون مدل → احتمالات خنثی (همانند predict_proba)
            df_y = pd.DataFrame([[0.33, 0.34, 0.33]] * len(test_idx),
                                index=test_idx,
                                columns=["p_bear", "p_neutral", "p_bull"])
        else:
            Xm = regime._macro_feature_frame(X.loc[test_idx])
            proba = regime.model.predict_proba(Xm[regime.feature_cols].fillna(0.0))
            df_y = pd.DataFrame(proba, index=test_idx,
                                columns=["p_bear", "p_neutral", "p_bull"])
        if t_eff is not None and abs(float(t_eff) - 1.0) > 1e-12:
            soft = apply_temperature(df_y.to_numpy(dtype=float), t_eff)
            df_y = pd.DataFrame(soft, index=df_y.index, columns=df_y.columns)
        frames.append(df_y)
    if not frames:
        return pd.DataFrame(columns=["p_bear", "p_neutral", "p_bull"])
    df = pd.concat(frames)
    df.index = pd.DatetimeIndex(df.index)
    return df.sort_index()


def apply_regime_modulation(scores: pd.DataFrame,
                            regime_probs: pd.DataFrame | None,
                            threshold: float = None) -> pd.DataFrame:
    """
    همان قاعدهٔ walkforward_scores (بدون ML): در رژیم نزولی با اعتماد بالا،
    همهٔ skor ها × ۰.۵. causal چون regime_probs فقط از داده های < Y ساخته شده.
    """
    th = C.REGIME_CONVICTION_THRESHOLD if threshold is None else threshold
    if regime_probs is None or len(regime_probs) == 0:
        return scores
    rp = regime_probs.reindex(scores.index)
    pb = rp["p_bear"].astype(float).fillna(0.33)
    pn = rp["p_neutral"].astype(float).fillna(0.34)
    pu = rp["p_bull"].astype(float).fillna(0.33)
    conv = pd.concat([pb, pn, pu], axis=1).max(axis=1) - 1.0 / 3.0
    bearish = (pb > pu) & (conv > th)
    out = scores.copy()
    if bearish.any():
        out.loc[bearish] = out.loc[bearish] * 0.5
    return out


# ---------------------------------------------------------------------------
# ۷. فاز ۲ — BarrierRanker: مدل دودهه ای P(سقف بالا قبل از سقف پایین)
# ---------------------------------------------------------------------------
class BarrierRanker:
    """
    LightGBM دودهه ای روی برچسب Triple Barrier:
      ورودی: ویژگی های (نوبت t، سهم s) — ویژگی های پیشونددارِ سهم به نام عمومی
             `st_` تغییر نام می یابند تا یک مدل مشترک روی همه سهم ها آموزش ببیند.
      خروجی: P(hit +upper before −lower) ∈ (0,1) برای هر (t, s).

    walk-forward: برای سال آزمون Y فقط روی ردیف های < Y (و برچسب های معتبر) fit.
    """

    def __init__(self):
        self.model = None
        self.feature_cols: List[str] = []
        self._shared_cols: List[str] = []

    def _build_views(self, X: pd.DataFrame, symbols: List[str]
                     ) -> Dict[str, pd.DataFrame]:
        """برای هر سهم: ستون های پیشونددار → پیشوند عمومی st_، ستون های مشترک ثابت."""
        prefixes = [f"{s}_" for s in symbols]
        shared = [c for c in X.columns
                  if not any(c.startswith(p) for p in prefixes)]
        if not self._shared_cols:
            self._shared_cols = shared
        views: Dict[str, pd.DataFrame] = {}
        for sym in symbols:
            pref = f"{sym}_"
            own = [c for c in X.columns if c.startswith(pref)]
            sub = X[shared + own].copy()
            sub.columns = shared + ["st_" + c[len(pref):] for c in own]
            views[sym] = sub
        return views

    def fit(self, X: pd.DataFrame, y: pd.DataFrame, symbols: List[str],
            train_end: pd.Timestamp) -> "BarrierRanker":
        # فاز ۳: فقط بازهٔ آموزشی ری-ایندکس می شود (تقویم متراکم ≈ ۶۰k سطر است؛
        # کپی کاملِ X برای ۲۰ سهم در تقویم نادر کم هزینه بود، اینجا سنگین می شود)
        Xw = X.loc[X.index < train_end]
        views = self._build_views(Xw, symbols)
        Xs, ys = [], []
        for sym in symbols:
            lab = pd.to_numeric(y[sym], errors="coerce").reindex(Xw.index)
            mask = lab.notna()
            if mask.sum() == 0:
                continue
            Xs.append(views[sym].loc[mask])
            ys.append(lab.loc[mask].astype(int))
        if not Xs:
            self.model = None
            return self
        Xtr = pd.concat(Xs)
        ytr = pd.concat(ys)
        Xtr = Xtr.dropna(axis=1, how="all")   # ستون های تماماً خالی مانع fit نشوند
        # فقط dtype عددی/بولی (ستون های متنی مانند 'symbol' حذف شوند)
        Xtr = Xtr.select_dtypes(include=[np.number, bool])
        if len(Xtr) < C.MIN_TRAIN_ROWS or ytr.nunique() < 2:
            logger.warning("BarrierRanker: insufficient train (%d rows, %d classes)",
                           len(Xtr), ytr.nunique())
            self.model = None
            return self
        self.feature_cols = list(Xtr.columns)
        try:
            from lightgbm import LGBMClassifier
            self.model = LGBMClassifier(
                n_estimators=150, learning_rate=0.05, num_leaves=15,
                max_depth=5, min_child_samples=200, reg_lambda=3.0,
                random_state=C.RANDOM_SEED, n_jobs=1, verbose=-1)
            self.model.fit(Xtr, ytr)
        except ImportError:  # pragma: no cover
            logger.warning("lightgbm در دسترس نیست — BarrierRanker غیرفعال شد")
            self.model = None
        return self

    def predict(self, X: pd.DataFrame, symbols: List[str]) -> pd.DataFrame:
        """بازگشت: DataFrame (index=X.index, columns=symbols) از P(upper-first)."""
        out = pd.DataFrame(np.nan, index=X.index, columns=symbols, dtype=float)
        if self.model is None:
            return out
        views = self._build_views(X, symbols)
        classes = list(self.model.classes_)
        pos_idx = classes.index(1) if 1 in classes else len(classes) - 1
        for sym in symbols:
            xv = views[sym].reindex(columns=self.feature_cols)
            try:
                out[sym] = self.model.predict_proba(xv)[:, pos_idx]
            except Exception:  # pragma: no cover
                continue
        return out


# ---------------------------------------------------------------------------
# ۸. فاز ۲ — walk-forward: امتیاز سهم ها از احتمال Triple Barrier
# ---------------------------------------------------------------------------
def walkforward_barrier_scores(X: pd.DataFrame, y: pd.DataFrame,
                               symbols: List[str],
                               test_years: List[int] = None
                               ) -> pd.DataFrame:
    """
    امتیاز هر سهم برای نوبت های آزمون، walk-forward:
      برای سال Y: BarrierRanker روی < Y آموزش، سپس predict نوبت های Y.
      امتیاز نهایی = رتبهٔ صدکیِ احتمال بین سهم ها در همان نوبت (pct rank ∈ (0,1]).
    causal: هیچ دادهٔ ≥ Y در آموزش استفاده نمی شود.
    """
    years = test_years or C.YEARS
    ranker = BarrierRanker()
    frames: List[pd.DataFrame] = []

    for Y in years:
        y_start = pd.Timestamp(f"{Y}-01-01")
        train_mask = X.index < y_start
        if train_mask.sum() < C.MIN_TRAIN_ROWS:
            logger.warning("barrier-scores: skip year %d (insufficient train)", Y)
            continue
        test_idx = X.index[X.index.year == Y]
        if len(test_idx) == 0:
            continue
        ranker.fit(X, y, symbols, train_end=y_start - pd.Timedelta(minutes=5))
        if ranker.model is None:
            # بدون مدل → امتیاز یکنواخت (allocator → سبد ریسک-آف/نقد)
            frames.append(pd.DataFrame(1.0 / len(symbols), index=test_idx,
                                       columns=symbols))
            continue
        P = ranker.predict(X.loc[test_idx], symbols)
        # رتبهٔ صدکی بین-سهمی در همان نوبت (مناسب برای رتبه گذاری allocator)
        frames.append(P.rank(axis=1, pct=True))
    if not frames:
        return pd.DataFrame(index=X.index, columns=symbols, dtype=float)
    scores = pd.concat(frames)
    scores = scores[~scores.index.duplicated(keep="first")].sort_index()
    return scores
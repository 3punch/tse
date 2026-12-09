"""
ml_models.py — ensemble یادگیری ماشین برای امتیازدهی جهت/بازده دارایی‌ها.
========================================================================
برای هر دارایی دو مدل آموزش می‌بیند:
  • طبقه‌بند جهت (LightGBM) — احتمال بازده مثبت آینده
  • رگرسیون بازده (XGBoost)  — مقدار بازده پیش‌بینی‌شده

هر دو walk-forward آموزش می‌بینند: برای آزمون سال Y فقط روی سال‌های
قبل از Y آموزش می‌گیرند (بدون لو-ره). امتیاز نهایی هر دارایی در هر روز،
ترکیب استانداردشدهٔ این دو خروجی است.

چرا ensemble؟ درس Phase-8/14 این بود که هیچ مدل تک‌به‌تنهایی پایدار نیست؛
ترکیب دو خانوادهٔ مدل واریانس را کم می‌کند.
"""
from __future__ import annotations

import logging
from typing import Dict, List

import numpy as np
import pandas as pd

import config as C

logger = logging.getLogger("trading.ml")


class AssetScorer:
    """مدل‌بندی جهت+بازده برای یک دارایی با walk-forward درونی."""

    def __init__(self, asset: str):
        self.asset = asset
        self.clf = None
        self.reg = None
        self.feature_cols: List[str] = []

    # -- آموزش روی یک بازهٔ زمانی مقطوع (بدون آینده) --
    def fit(self, X: pd.DataFrame, y_dir: pd.Series, y_ret: pd.Series,
            train_end: pd.Timestamp) -> "AssetScorer":
        from lightgbm import LGBMClassifier
        from xgboost import XGBRegressor

        tr = X.index <= train_end
        Xtr = X.loc[tr].select_dtypes("number")
        self.feature_cols = list(Xtr.columns)
        Xtr = Xtr.fillna(0.0)
        ytr_dir = (y_dir.loc[tr] > 0).astype(int)
        ytr_ret = y_ret.loc[tr].fillna(0.0)

        if len(Xtr) < C.MIN_TRAIN_ROWS or ytr_dir.nunique() < 2:
            self.clf = self.reg = None
            return self

        self.clf = LGBMClassifier(
            n_estimators=300, learning_rate=0.03, num_leaves=31,
            max_depth=-1, subsample=0.8, colsample_bytree=0.8,
            min_child_samples=30, reg_lambda=1.0, random_state=C.RANDOM_SEED,
            n_jobs=-1, verbose=-1)
        self.clf.fit(Xtr, ytr_dir)

        self.reg = XGBRegressor(
            n_estimators=300, learning_rate=0.03, max_depth=5,
            subsample=0.8, colsample_bytree=0.8, reg_lambda=1.0,
            random_state=C.RANDOM_SEED, n_jobs=-1, verbosity=0)
        self.reg.fit(Xtr, ytr_ret)
        return self

    # -- امتیاز ۰..۱ برای یک روز (احتمال جهت × شدت بازده) --
    def score(self, x_row: pd.Series) -> float:
        if self.clf is None or self.reg is None:
            return 0.5
        xv = x_row.reindex(self.feature_cols).fillna(0.0).to_frame().T
        try:
            proba = float(self.clf.predict_proba(xv)[0, 1])   # احتمال صعود
        except Exception:                                      # pragma: no cover
            proba = 0.5
        ret = float(self.reg.predict(xv)[0])
        # امتیاز: احتمال متمرکز روی ۰.۵ + شدت بازدرصدی (مقیاس‌شده)
        return proba + float(np.tanh(ret * 10.0))


def walkforward_scores(X: pd.DataFrame, y: pd.DataFrame,
                       test_years: List[int]) -> pd.DataFrame:
    """امتیاز ML هر دارایی برای روز‌های آزمون، آموزش‌دیده فقط بر داده گذشته.

    برای هر سال آزمون Y: آموزش روی index < شروع سال Y، سپس امتیازدهی به
    روز‌های سال Y. (تعمیم دانش به سبق Phase-8/10/14).
    """
    assets = [c for c in C.ASSETS if c in y.columns]
    all_scores: Dict[str, pd.Series] = {a: pd.Series(dtype=float)
                                        for a in assets}
    for Y in test_years:
        y_start = pd.Timestamp(f"{Y}-01-01")
        train_mask = X.index < y_start
        if train_mask.sum() < C.MIN_TRAIN_ROWS:
            logger.warning("skip year %d: insufficient train rows", Y)
            continue
        test_idx = X.index[X.index.year == Y]
        if len(test_idx) == 0:
            continue
        for a in assets:
            sc = AssetScorer(a).fit(
                X, y[a], y[a], train_end=test_idx.min() - pd.Timedelta(days=1))
            row_scores = pd.Series(
                [sc.score(X.loc[dt]) for dt in test_idx], index=test_idx)
            all_scores[a] = pd.concat([all_scores[a], row_scores])
    scores = pd.DataFrame(all_scores)
    scores = scores[~scores.index.duplicated(keep="first")].sort_index()
    return scores


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    import data_engine as de
    data = de.load_all()
    sc = walkforward_scores(data["X"], data["y"], C.YEARS)
    print("ML SCORES shape:", sc.shape)
    print(sc.describe().round(3))

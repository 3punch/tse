"""
rl_agent.py — عامل یادگیری تقویتی (PPO) برای تخصیص چند-دارایی.
=================================================================
محیط Gym سفارشی: عامل در هر روز وزن هر دارایی (TSE/طلا/دلار/نقد) را انتخاب
می کند. پاداش = بازده سبد من های هزینهٔ گردش (turnover) و جریمه افت.

PPO با stable-baselines3 آموزش می بیند (walk-forward: آموزش تا قبل از هر
سال آزمون). این لایه «کاوشگر» است: برخلاف لایه رژیم که محافظ است، PPO
می کوشد الگو های پیچیده momentum/reversal را مستقیم از پاداش بیاموزد.

نکتهٔ مهم (درس Phase-13): PPO با هزینهٔ گردش بالا سریعاً overfit می کند؛
پس جریمهٔ turnover قوی و نرمال سازی مشاهده ها ضروری است.
"""
from __future__ import annotations

import logging
from typing import Dict

import numpy as np
import pandas as pd

import config as C

logger = logging.getLogger("trading.rl")


def _make_env_class():
    """محیط Gym را lazy می سازد (تا وابستگی gym فقط هنگام اجرا لازم شود)."""
    import gymnasium as gym
    from gymnasium import spaces

    class MultiAssetEnv(gym.Env):
        metadata = {"render_modes": []}

        def __init__(self, feats: np.ndarray, rets: np.ndarray,
                     cost_vec: np.ndarray):
            super().__init__()
            self.feats = feats        # (T, F) مشاهده های نرمال شده
            self.rets = rets          # (T, A) بازده روزانه هر دارایی
            self.cost = cost_vec      # (A,) هزینهٔ رفت وبرگشت هر دارایی
            self.n = len(rets)
            self.a = rets.shape[1]
            self.action_space = spaces.Box(0.0, 1.0, (self.a,), np.float32)
            self.observation_space = spaces.Box(
                -np.inf, np.inf, (feats.shape[1] + self.a,), np.float32)
            self._i = C.LOOKBACK
            self._w = np.full(self.a, 1.0 / self.a, dtype=np.float32)

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            self._i = C.LOOKBACK
            self._w = np.full(self.a, 1.0 / self.a, dtype=np.float32)
            return self._obs(), {}

        def _obs(self):
            return np.concatenate([self.feats[self._i], self._w]).astype(np.float32)

        def step(self, action):
            action = np.clip(np.asarray(action, np.float32), 0.0, 1.0)
            s = action.sum()
            w = action / s if s > 1e-6 else np.full(self.a, 1.0 / self.a)
            port_ret = float((w * self.rets[self._i]).sum())
            turnover = float(np.abs(w - self._w).sum())
            cost = float((turnover * self.cost).sum())
            reward = port_ret - cost
            self._w = w.astype(np.float32)
            self._i += 1
            done = self._i >= self.n - 1
            return self._obs(), reward, done, False, {}

    return MultiAssetEnv


class RLTradingAgent:
    """پوشش PPO: آموزش روی بازهٔ گذشته، استخراج وزن روی بازهٔ آزمون."""

    def __init__(self, timesteps: int = 20000):
        self.timesteps = timesteps
        self.model = None

    def _prep(self, X: pd.DataFrame, rets: pd.DataFrame):
        assets = [a for a in C.ASSETS if a in rets.columns]
        Xv = X[assets_asset_cols(X, assets)].fillna(0.0)
        mu, sd = Xv.mean(), Xv.std().replace(0, 1.0)
        feats = ((Xv - mu) / sd).values.astype(np.float32)
        ret = rets[assets].fillna(0.0).values.astype(np.float32)
        cost = np.array([C.round_trip_cost(a) * 0.5 for a in assets],
                        dtype=np.float32)
        return feats, ret, cost, assets

    def fit(self, X: pd.DataFrame, rets: pd.DataFrame, train_end: pd.Timestamp):
        from stable_baselines3 import PPO
        feats, ret, cost, assets = self._prep(X, rets)
        mask = np.array(X.index < train_end)
        if mask.sum() < C.LOOKBACK + 50:
            self.model = None
            return self
        f_tr, r_tr = feats[mask], ret[mask]
        Env = _make_env_class()
        env = Env(f_tr, r_tr, cost)
        self.model = PPO("MlpPolicy", env, verbose=0,
                         learning_rate=3e-4, n_steps=512, batch_size=128,
                         gamma=0.95, seed=C.RANDOM_SEED, n_epochs=10,
                         device="cpu")
        self.model.learn(total_timesteps=self.timesteps)
        self.assets = assets
        return self

    def rollout_weights(self, X: pd.DataFrame, rets: pd.DataFrame,
                        test_idx: pd.DatetimeIndex) -> pd.DataFrame:
        """وزن های عامل روی روز های آزمون (start-of-day, causal)."""
        feats, ret, cost, assets = self._prep(X, rets)
        W = pd.DataFrame(0.0, index=test_idx, columns=assets)
        if self.model is None:
            W[C.ASSET_CASH if C.ASSET_CASH in assets else assets[-1]] = 1.0
            return W
        Env = _make_env_class()
        env = Env(feats, ret, cost)
        obs, _ = env.reset()
        env._i = int(np.searchsorted(X.index, test_idx.min()))
        env._i = max(env._i, C.LOOKBACK)
        w = env._w
        for dt in test_idx:
            act, _ = self.model.predict(obs, deterministic=True)
            act = np.clip(act, 0.0, 1.0)
            s = act.sum()
            w = act / s if s > 1e-6 else w
            W.loc[dt, assets] = w
            # جلو بردن محیط تا روز بعد (causal)
            if env._i < len(X.index) - 1:
                env._w = w.astype(np.float32)
                env._i += 1
                obs = env._obs()
        return W


def assets_asset_cols(X: pd.DataFrame, assets) -> list:
    """ستون های ویژگی عددی مورد استفاده برای مشاهدهٔ RL."""
    cols = [c for c in X.columns if X[c].dtype.kind in "fc"]
    return cols


if __name__ == "__main__":
    import data_engine as de
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    data = de.load_all()
    agent = RLTradingAgent(timesteps=8000)
    agent.fit(data["X"], data["rets"], pd.Timestamp("2025-01-01"))
    idx = data["X"].index[data["X"].index.year == 2025]
    W = agent.rollout_weights(data["X"], data["rets"], idx)
    print("RL rollout weights shape:", W.shape)
    print(W.mean().round(3))

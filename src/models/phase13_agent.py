"""phase13_agent.py — PPO trader + regime-tilted MV fallback behind one Policy."""
import logging
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger("phase13_agent")
REPO_ROOT = Path(__file__).resolve().parents[2]


class Policy:
    def get_weights(self, t: int) -> np.ndarray:
        raise NotImplementedError


class RegimeMVPolicy(Policy):
    """Auditable fallback: causal regime -> prior tilt -> shrink-MV long/short."""

    def __init__(self, features: pd.DataFrame, prices: pd.DataFrame,
                 legs: list[str], lookback: int = 90, max_lev: float = 1.0,
                 max_gross: float = 1.5):
        self.F, self.P, self.legs = features, prices[legs], legs
        self.lb, self.ml, self.mg = lookback, max_lev, max_gross

    def _regime(self, t: int) -> str:
        i = self.F.index[t]
        btc = self.P["BTCUSDT"] if "BTCUSDT" in self.P.columns \
            else self.P.iloc[:, 0]
        m20 = btc.iloc[max(0, t - 20):t + 1].iloc[-1] / btc.iloc[max(0, t - 20)] - 1 \
            if t >= 20 else 0.0
        m60 = btc.iloc[max(0, t - 60):t + 1].iloc[-1] / btc.iloc[max(0, t - 60)] - 1 \
            if t >= 60 else 0.0
        sent = float(self.F["SENT"].iloc[t]) if "SENT" in self.F.columns else 0.0
        if m60 > 0.5 or (m20 > 0.1 and sent > 0.1):
            return "RISK_ON"
        if m60 < -0.3 or (m20 < -0.1 and sent < -0.1):
            return "RISK_OFF"
        return "MIXED"

    def get_weights(self, t: int) -> np.ndarray:
        t0 = max(0, t - self.lb)
        R = self.P.iloc[t0:t + 1].pct_change().dropna()
        n = len(self.legs)
        if len(R) < 5:  # warmup: fall back to regime prior, never NaN
            reg = self._regime(t)
            base = {"RISK_ON": 0.2, "MIXED": 0.05, "RISK_OFF": -0.2}[reg]
            w = np.full(n, base / n)
            return np.nan_to_num(w, nan=0.0, posinf=0.0, neginf=0.0)
        mu = np.nan_to_num(R.mean().values * 365)
        Cv = R.cov().values
        if not np.isfinite(Cv).all():
            Cv = np.eye(n)
        Sd = Cv * 365 + np.eye(n) * 1e-6
        reg = self._regime(t)
        tilt = {"RISK_ON": 1.0, "MIXED": 0.25, "RISK_OFF": -1.0}[reg]
        # risk-parity-scaled momentum tilt (closed form, no optimiser needed)
        iv = 1.0 / np.sqrt(np.diag(Sd) + 1e-12)
        iv = np.nan_to_num(iv, nan=1.0, posinf=1.0, neginf=1.0)
        w = iv * np.clip(mu * 5 + tilt * 0.02, -0.5, 0.5)
        s = np.abs(w).sum()
        w = np.nan_to_num(w / (s + 1e-9), nan=0.0, posinf=0.0, neginf=0.0)
        w = np.clip(w * 1.0, -self.ml, self.ml)
        g = np.abs(w).sum()
        if g > self.mg:
            w *= self.mg / g
        return w


class PPOTrader(Policy):
    """stable-baselines3 PPO over MultiAssetEnv. Trains walk-forward slices."""

    def __init__(self, make_env, n_assets: int, seed: int = 0,
                 lr: float = 3e-4, n_steps: int = 1024):
        self.make_env, self.n = make_env, n_assets
        self.seed, self.lr, self.n_steps = seed, lr, n_steps
        self.model = None

    def train(self, timesteps: int = 60_000):
        from stable_baselines3 import PPO
        env = self.make_env()
        self.model = PPO("MlpPolicy", env, verbose=0, seed=self.seed,
                         learning_rate=self.lr, n_steps=self.n_steps)
        self.model.learn(total_timesteps=timesteps)
        env.close()
        return self

    def get_weights(self, t: int) -> np.ndarray:  # used only via rollout below
        raise RuntimeError("PPOTrader rolls out through the env, not get_weights")

    def rollout(self, env, start=None) -> tuple[pd.Series, float]:
        import pandas as pd
        kw = {"options": {"start": int(start)}} if start is not None else {}
        obs, _ = env.reset(seed=self.seed, **kw)
        eqs, idx, fees = [1.0], [env.dates[env.t]], 0.0
        done = False
        while not done:
            act, _ = self.model.predict(obs, deterministic=True)
            obs, _, done, _, info = env.step(act)
            eqs.append(info["equity"])
            fees += env.fee * info["turnover"]
            idx.append(env.dates[min(env.t, len(env.dates) - 1)])
        return pd.Series(eqs, index=pd.DatetimeIndex(idx)), float(fees)

    def rollout_weights(self, env, start=None) -> pd.DataFrame:
        """Deterministic rollout recording per-leg weights + equity + turnover."""
        import pandas as pd
        kw = {"options": {"start": int(start)}} if start is not None else {}
        obs, _ = env.reset(seed=self.seed, **kw)
        rows, done = [], False
        while not done:
            act, _ = self.model.predict(obs, deterministic=True)
            obs, _, done, _, info = env.step(act)
            rows.append({"date": env.dates[min(env.t, len(env.dates) - 1)],
                         "equity": info["equity"], "turnover": info["turnover"],
                         **{f"w_{l}": float(x)
                            for l, x in zip(env.legs, env.w)}})
        return pd.DataFrame(rows).set_index("date")


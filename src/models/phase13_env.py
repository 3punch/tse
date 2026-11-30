"""phase13_env.py — gymnasium long/short multi-asset trading env (Phase 13)."""
import numpy as np
import pandas as pd
import gymnasium as gym
from gymnasium import spaces

FEE = 0.0005  # Binance taker 5 bps per turnover unit


class MultiAssetEnv(gym.Env):
    """Discrete-time allocator: obs = feature window + weights; act = target
    weights in [-max_lev, +max_lev] per asset. Reward = net ret - costs - dd."""

    metadata = {"render_modes": []}

    def __init__(self, features: pd.DataFrame, prices: pd.DataFrame,
                 leg_cols: list[str], window: int = 30, max_lev: float = 1.0,
                 max_gross: float = 2.0, fee: float = FEE,
                 dd_penalty: float = 0.5, seed: int = 0):
        super().__init__()
        self.rng = np.random.default_rng(seed)
        self.F = features.values.astype(np.float32)
        self.P = prices[leg_cols].values.astype(float)
        self.dates = features.index
        self.legs = leg_cols
        self.n = len(leg_cols)
        self.window, self.max_lev = window, max_lev
        self.max_gross, self.fee, self.dd_pen = max_gross, fee, dd_penalty
        self.rets = np.nan_to_num(self.P[1:] / self.P[:-1] - 1.0)
        self.action_space = spaces.Box(-max_lev, max_lev, shape=(self.n,),
                                       dtype=np.float32)
        d = self.F.shape[1]
        self.observation_space = spaces.Box(-np.inf, np.inf,
                                            shape=(window * d + self.n,),
                                            dtype=np.float32)
        self.t = self.window
        self.w = np.zeros(self.n)
        self.eq, self.peak = 1.0, 1.0

    def _obs(self):
        f = self.F[self.t - self.window:self.t].reshape(-1).astype(np.float32)
        return np.concatenate([np.nan_to_num(f), self.w.astype(np.float32)])

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if options is not None and "start" in options:
            self.t = int(options["start"])
        else:
            self.t = self.window + int(self.rng.integers(0, max(1, len(self.F) // 8)))
        self.w = np.zeros(self.n)
        self.eq, self.peak = 1.0, 1.0
        return self._obs(), {}

    def step(self, action):
        tgt = np.clip(np.asarray(action, float), -self.max_lev, self.max_lev)
        g = np.abs(tgt).sum()
        if g > self.max_gross:
            tgt *= self.max_gross / g
        turn = np.abs(tgt - self.w).sum()
        r = self.rets[self.t]  # prices move t -> t+1
        gross = float((tgt * r).sum())
        cost = self.fee * turn
        self.eq *= (1 + gross - cost)
        self.peak = max(self.peak, self.eq)
        dd = (self.peak - self.eq) / self.peak
        reward = gross - cost - self.dd_pen * max(0.0, dd - 0.05)
        self.w, self.t = tgt, self.t + 1
        done = self.t >= len(self.F) - 1
        return self._obs(), float(reward), done, False, \
            {"equity": self.eq, "turnover": turn, "dd": dd}

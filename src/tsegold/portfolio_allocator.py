"""Portfolio allocator and governor (later milestones) — BLUEPRINT.md §8.8.

Convex optimisation over gold-relative mu and Sigma, cost-aware,
with liquidity caps and price-limit constraints.
"""

from __future__ import annotations


def allocate_weights(mu, Sigma, costs, cfg):
    raise NotImplementedError("portfolio_allocator.allocate_weights")
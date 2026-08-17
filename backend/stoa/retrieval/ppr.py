"""Pure Personalized PageRank — no DB, no SQLAlchemy. The smart-walk math.

Relevance diffuses like water from the query-seed nodes across the entity graph; nodes many
seeds reach light up, far/loose nodes stay dim. Pure dense NumPy power-iteration: at personal-KB
scale (hundreds to a few thousand nodes) this is single-digit milliseconds (~2.4ms at 1k nodes,
measured), so no scipy/networkx dependency is warranted (it's ~40 lines we fully control).

Damping 0.5 is HippoRAG's tuned value (arXiv:2405.14831): a high restart probability keeps the
diffusion anchored to the query seeds (associative recall), unlike web-PageRank's 0.85."""
from __future__ import annotations

import numpy as np


class PPRError(Exception):
    """PPR cannot run for this input (empty/zero teleport, non-finite result). The caller MUST
    fall back to the proven fixed-hop walk — never a silent zero vector or a broken answer."""


def _transition_matrix(n: int, edges: list[tuple[int, int, float]],
                       teleport: np.ndarray) -> np.ndarray:
    """Column-stochastic transition matrix for an UNDIRECTED, weighted graph.

    Symmetrize the adjacency FIRST, normalize columns AFTER (never symmetrize the already-
    normalized transition matrix — that yields columns that don't sum to 1). Dangling columns
    (degree-0 nodes) are set to the teleport vector so no probability mass leaks."""
    A = np.zeros((n, n), dtype=float)
    for s, d, w in edges:
        if s == d:
            continue                       # drop self-loops
        A[s, d] += w
        A[d, s] += w                       # undirected: traversable both ways (matches the CTE walk)
    col = A.sum(axis=0)
    M = np.zeros((n, n), dtype=float)
    live = col > 0
    M[:, live] = A[:, live] / col[live]
    dangling = ~live
    if dangling.any():
        M[:, dangling] = teleport[:, None]  # dangling node teleports back to the seeds
    return M


def personalized_pagerank(n: int, edges: list[tuple[int, int, float]],
                          seeds: dict[int, float], *, damping: float = 0.5,
                          tol: float = 1e-6, max_iter: int = 100) -> np.ndarray:
    """Length-n PPR score vector (sums to ~1), diffused from `seeds`.

    `seeds` maps node index -> teleport weight (node specificity; higher = more specific).
    Raises PPRError on an empty/zero teleport or a non-finite result so the caller can fall back.
    """
    if n <= 0:
        raise PPRError("empty graph")
    v = np.zeros(n, dtype=float)
    for idx, wt in seeds.items():
        if 0 <= idx < n and wt > 0:
            v[idx] += wt
    total = v.sum()
    if total <= 0:
        raise PPRError("empty/zero teleport vector")
    v /= total

    M = _transition_matrix(n, edges, v)
    r = v.copy()
    for _ in range(max_iter):
        r_new = damping * (M @ r) + (1.0 - damping) * v
        if np.abs(r_new - r).sum() < tol:   # L1 change → converged (~12 iters at α=0.5)
            r = r_new
            break
        r = r_new
    if not np.all(np.isfinite(r)):
        raise PPRError("non-finite PPR result")
    return r

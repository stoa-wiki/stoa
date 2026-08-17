import numpy as np
import pytest

from stoa.retrieval.ppr import personalized_pagerank, _transition_matrix, PPRError


def test_converges_and_sums_to_one():
    # 0-1-2 line; seed on 0. r must be a probability distribution.
    r = personalized_pagerank(3, [(0, 1, 1.0), (1, 2, 1.0)], {0: 1.0})
    assert abs(r.sum() - 1.0) < 1e-9
    assert (r >= 0).all()


def test_reachable_bridge_outranks_isolated_node():
    # 0-1-2 line + isolated node 3. Seed on 0: node 2 (reachable across the bridge)
    # must outrank node 3 (unreachable). This is the core multi-hop assertion.
    r = personalized_pagerank(4, [(0, 1, 1.0), (1, 2, 1.0)], {0: 1.0})
    assert r[2] > r[3]
    assert r[3] == pytest.approx(0.0, abs=1e-9)


def test_node_specificity_downweights_a_generic_seed():
    # Two seeds with their own neighbor: a SPECIFIC seed (0->1) gets full teleport weight,
    # a GENERIC/hub seed (2->3) gets 1/10. The specific seed's neighbor must outrank the hub's.
    edges = [(0, 1, 1.0), (2, 3, 1.0)]
    r = personalized_pagerank(4, edges, {0: 1.0, 2: 0.1})
    assert r[1] > r[3]


def test_edge_weight_diffuses_more_mass():
    # Seed 0 connects to 1 (weight 1) and 2 (weight 5); 2 must receive more mass.
    r = personalized_pagerank(3, [(0, 1, 1.0), (0, 2, 5.0)], {0: 1.0})
    assert r[2] > r[1]


def test_empty_or_zero_teleport_raises():
    with pytest.raises(PPRError):
        personalized_pagerank(3, [(0, 1, 1.0)], {})
    with pytest.raises(PPRError):
        personalized_pagerank(3, [(0, 1, 1.0)], {0: 0.0})


def test_disconnected_component_stays_local():
    # Component A {0,1}, component B {2,3}. Seed in A: B must get ~zero mass.
    r = personalized_pagerank(4, [(0, 1, 1.0), (2, 3, 1.0)], {0: 1.0})
    assert r[2] == pytest.approx(0.0, abs=1e-9)
    assert r[3] == pytest.approx(0.0, abs=1e-9)


def test_deterministic():
    args = (3, [(0, 1, 1.0), (1, 2, 1.0)], {0: 1.0})
    assert np.array_equal(personalized_pagerank(*args), personalized_pagerank(*args))


def test_transition_matrix_patches_dangling_columns():
    # Node 2 has no edges (dangling). Every column of M must sum to 1 (mass-conserving).
    v = np.array([1.0, 0.0, 0.0])
    M = _transition_matrix(3, [(0, 1, 1.0)], v)
    col_sums = M.sum(axis=0)
    assert np.allclose(col_sums, 1.0)

"""Synthetic-graph tests for the dependency-light heterogeneous LightGCN."""

from __future__ import annotations

import numpy as np
import pytest

from apps.api.ml.stage2.lightgcn import (
    LightGCN,
    build_graph,
    propagate,
    symmetric_normalize,
)


def synthetic_graph():
    edges = [
        ("u1", "INTERACTED", "i1", 1.0),
        ("u1", "INTERACTED", "i2", 1.0),
        ("u2", "INTERACTED", "i2", 1.0),
        ("u2", "INTERACTED", "i3", -1.0),  # negative edge must be dropped
        ("i1", "HAS_GENRE", "drama", 1.0),
        ("i2", "HAS_GENRE", "comedy", 1.0),
        ("i1", "HAS_MOOD", "warm", 1.0),
        ("i1", "DIRECTED", "p1", 1.0),
        ("i2", "ACTED_IN", "p2", 1.0),
        ("i1", "VOICE_ACTED_IN", "p3", 1.0),
        ("i1", "HAS_AGE", "12+", 1.0),
        ("i2", "IN_SERIES", "s1", 1.0),
    ]
    return build_graph(["u1", "u2"], ["i1", "i2", "i3"], edges)


def test_graph_covers_five_groups_and_drops_negative_interactions():
    graph = synthetic_graph()
    assert len(graph.relation_groups) == 5
    assert len(graph.positive_interactions) == 3
    assert "title:i3" in graph.node_ids
    assert not any(
        graph.relation_groups[0][graph.node_index["user:u2"], graph.node_index["title:i3"]]
        for _ in [0]
    )


def test_symmetric_normalization_has_no_self_loop_and_finite_degrees():
    graph = synthetic_graph()
    for matrix in graph.relation_groups:
        dense = matrix.toarray()
        assert np.all(np.isfinite(dense))
        assert np.allclose(dense, dense.T)
        assert np.allclose(np.diag(dense), 0.0)


def test_propagation_is_linear_and_returns_initial_plus_layers():
    graph = synthetic_graph()
    initial = np.arange(graph.num_nodes * 2, dtype=float).reshape(graph.num_nodes, 2)
    layers = propagate(initial, graph.relation_groups, layers=2)
    assert len(layers) == 3
    assert np.array_equal(layers[0], initial)
    assert np.allclose(layers[2], sum(graph.relation_groups[i] @ layers[1] for i in range(5)) / 5)


def test_bpr_adam_produces_real_affinities_and_history_for_new_user():
    graph = synthetic_graph()
    model = LightGCN(
        graph, dimensions=8, layers=2, epochs=3, batch_size=2,
        learning_rate=1e-3, l2=1e-4, seed=7,
    ).fit()
    values = model.affinity("u1", ["i1", "i2", "i3"], history={"i1"})
    assert values.shape == (3,)
    assert np.all(np.isfinite(values))
    assert not np.allclose(values, 0.0)
    new_user = model.user_embedding("brand-new", history={"i1", "i2"})
    assert new_user.shape == (8,)
    assert np.all(np.isfinite(new_user))
    assert len(model.loss_history) == 3  # one loss value per epoch


def test_invalid_relation_and_nonpositive_weights_are_not_silently_training_edges():
    with pytest.raises(ValueError):
        build_graph(["u"], ["i"], [("u", "UNKNOWN", "i", 1.0)])
    graph = build_graph(["u"], ["i"], [("u", "INTERACTED", "i", 0.0)])
    assert graph.positive_interactions == []


def test_bpr_and_affinity_use_global_node_index_for_items_not_user_rows():
    """Regression: item_index is 0-based inside item_ids, while embeddings are indexed by node_index."""
    edges = [
        ("u1", "INTERACTED", "i1", 1.0),
        ("u2", "INTERACTED", "i2", 1.0),
        ("u3", "INTERACTED", "i1", 1.0),
        ("i1", "HAS_GENRE", "drama", 1.0),
        ("i2", "HAS_GENRE", "comedy", 1.0),
    ]
    graph = build_graph(["u1", "u2", "u3"], ["i1", "i2"], edges)
    model = LightGCN(graph, dimensions=8, layers=2, epochs=10, batch_size=2, seed=11).fit()
    # u1 liked i1 (not i2); u3 liked i1; u2 liked i2 (not i1).
    # Global node indices of items must be >= len(user_ids) = 3, never 0 or 1.
    assert graph.node_index["title:i1"] >= len(graph.user_ids)
    # Scores via affinity() must equal direct dot product with node_index embeddings.
    u1_scores = model.affinity("u1", ["i1", "i2"])
    direct = np.array([
        model.embeddings[graph.node_index["title:i1"]] @ model.embeddings[graph.node_index["user:u1"]],
        model.embeddings[graph.node_index["title:i2"]] @ model.embeddings[graph.node_index["user:u1"]],
    ])
    assert np.allclose(u1_scores, direct)
    # Unseen user folding in i1 must match direct mean of node_index["title:i1"], not user row 0.
    unseen_vec = model.user_embedding("unseen", history={"i1"})
    assert np.allclose(unseen_vec, model.embeddings[graph.node_index["title:i1"]])

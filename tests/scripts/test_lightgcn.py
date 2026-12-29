"""Synthetic-graph tests for the dependency-light heterogeneous LightGCN."""

from __future__ import annotations

import numpy as np
import pytest

from apps.api.ml.stage2.lightgcn import (
    LightGCN,
    backprop_through_propagation,
    build_graph,
    infonce_loss_and_gradient,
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


def test_interaction_pairs_are_signed_clipped_and_net_zero_pairs_are_not_edges():
    graph = build_graph(
        ["u"], ["i", "j", "k"],
        [
            ("u", "INTERACTED", "i", 2.0),
            ("u", "INTERACTED", "i", 3.0),
            ("u", "INTERACTED", "j", 1.0),
            ("u", "INTERACTED", "j", -1.0),
            ("u", "INTERACTED", "k", -2.0),
        ],
    )
    user = graph.node_index["user:u"]
    assert graph.positive_interactions == [(user, graph.node_index["title:i"])]
    assert graph.positive_interaction_weights == [3.0]
    assert graph.relation_groups[0][user, graph.node_index["title:j"]] == 0
    assert graph.relation_groups[0][user, graph.node_index["title:k"]] == 0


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


def test_relation_and_layer_weights_are_normalized_and_inactive_groups_are_redistributed():
    graph = build_graph(
        ["u1", "u2"], ["i1", "i2"],
        [
            ("u1", "INTERACTED", "i1", 3.0),
            ("u2", "INTERACTED", "i2", 1.0),
            ("i1", "HAS_GENRE", "drama", 1.0),
        ],
    )
    model = LightGCN(
        graph,
        relation_weights=[0.5, 0.5, 100.0, 100.0, 100.0],
        layer_weights=[0.2, 0.3, 0.5],
    )
    assert model.relation_weights == pytest.approx([0.5, 0.5, 0.0, 0.0, 0.0])
    assert sum(model.relation_weights) == pytest.approx(1.0)
    assert model.layer_weights == pytest.approx([0.2, 0.3, 0.5])
    legacy = LightGCN(graph, relation_weights=None, layer_weights=None)
    assert legacy.relation_weights == pytest.approx([0.2] * 5)
    assert legacy.layer_weights == pytest.approx([1 / 3] * 3)


def test_edge_dropout_is_off_by_default_and_deterministic_when_enabled():
    graph = synthetic_graph()
    plain = LightGCN(graph, edge_dropout=0.0, seed=4)
    dropped = LightGCN(graph, edge_dropout=0.5, seed=4)
    assert plain._dropout_merged().nnz == plain._full_merged.nnz
    first = dropped._dropout_merged().toarray()
    same_seed = LightGCN(graph, edge_dropout=0.5, seed=4)
    second = same_seed._dropout_merged().toarray()
    assert np.array_equal(first, second)
    assert not np.array_equal(first, plain._full_merged.toarray())


def test_infonce_finite_difference_gradient_includes_l2_jacobian():
    rng = np.random.default_rng(12)
    embeddings = rng.normal(size=(6, 3))
    users = np.array([0, 1])
    positives = np.array([2, 3])
    negatives = np.array([[4, 5], [4, 2]])
    _loss, analytic = infonce_loss_and_gradient(
        embeddings, users, positives, negatives, temperature=0.2
    )
    numeric = np.zeros_like(embeddings)
    epsilon = 1e-6
    for row in range(embeddings.shape[0]):
        for column in range(embeddings.shape[1]):
            plus = embeddings.copy()
            minus = embeddings.copy()
            plus[row, column] += epsilon
            minus[row, column] -= epsilon
            numeric[row, column] = (
                infonce_loss_and_gradient(plus, users, positives, negatives)[0]
                - infonce_loss_and_gradient(minus, users, positives, negatives)[0]
            ) / (2 * epsilon)
    assert np.allclose(analytic, numeric, atol=1e-7, rtol=1e-6)


def test_infonce_backprop_to_e0_matches_finite_difference_with_weighted_layers_and_l2():
    graph = build_graph(
        ["u1", "u2"], ["i1", "i2", "i3"],
        [
            ("u1", "INTERACTED", "i1", 1.0),
            ("u1", "INTERACTED", "i2", 1.0),
            ("u2", "INTERACTED", "i2", 1.0),
            ("u2", "INTERACTED", "i3", 1.0),
            ("i1", "HAS_GENRE", "drama", 1.0),
            ("i2", "HAS_GENRE", "comedy", 1.0),
        ],
    )
    rng = np.random.default_rng(19)
    model = LightGCN(
        graph, dimensions=2, layers=2, epochs=1, batch_size=100,
        loss_type="infonce", num_negatives=2, l2=1e-4,
        relation_weights=None, layer_weights=(0.2, 0.3, 0.5), seed=3,
    )
    model.initial_embeddings = rng.normal(size=model.initial_embeddings.shape)
    pairs = np.array([
        [graph.node_index["user:u1"], graph.node_index["title:i1"]],
        [graph.node_index["user:u2"], graph.node_index["title:i2"]],
    ])
    negatives = np.array([
        [graph.node_index["title:i3"], graph.node_index["title:i2"]],
        [graph.node_index["title:i1"], graph.node_index["title:i3"]],
    ])
    merged = model._full_merged
    final = model._readout(model._propagate_with(model.initial_embeddings, merged))
    batch = model._batch_gradient(final, pairs, negatives, merged.T.tocsr(), model.initial_embeddings)

    def objective(initial):
        final_values = model._readout(model._propagate_with(initial, merged))
        value = infonce_loss_and_gradient(
            final_values, pairs[:, 0], pairs[:, 1], negatives, temperature=0.2
        )[0] * len(pairs)
        active = np.unique(np.concatenate((pairs[:, 0], pairs[:, 1], negatives.reshape(-1))))
        return value + 0.5 * model.l2 * np.sum(initial[active] ** 2)

    numeric = np.zeros_like(model.initial_embeddings)
    epsilon = 1e-6
    for row in range(numeric.shape[0]):
        for column in range(numeric.shape[1]):
            plus = model.initial_embeddings.copy()
            minus = model.initial_embeddings.copy()
            plus[row, column] += epsilon
            minus[row, column] -= epsilon
            numeric[row, column] = (objective(plus) - objective(minus)) / (2 * epsilon)
    assert np.allclose(batch.gradient, numeric, atol=1e-7, rtol=1e-6)


def test_bpr_multiple_negatives_and_infonce_support_128_dimensions_and_three_layers():
    graph = synthetic_graph()
    for loss_type, negatives in (("bpr", 4), ("infonce", 8)):
        model = LightGCN(
            graph, dimensions=128, layers=3, epochs=1, batch_size=2,
            loss_type=loss_type, num_negatives=negatives, seed=8,
        ).fit()
        assert model.embeddings.shape == (graph.num_nodes, 128)
        assert np.all(np.isfinite(model.embeddings))
        assert len(model.loss_history) == 1


def test_held_out_pairs_are_excluded_from_negative_sampling_not_added_as_edges():
    graph = build_graph(
        ["u1"], ["i1", "i2", "i3", "i4", "i5"],
        [("u1", "INTERACTED", "i1", 1.0)],
    )
    model = LightGCN(graph, dimensions=4, epochs=1, num_negatives=2, seed=5)
    excluded = model._excluded_items_by_user([
        ("u1", "i2"),  # validation pair
        ("u1", "i3"),  # test pair
    ])
    user = graph.node_index["user:u1"]
    positive = graph.node_index["title:i1"]
    all_items = np.asarray([
        graph.node_index[f"title:i{index}"] for index in range(1, 6)
    ])
    negatives = model._sample_negatives(
        np.asarray([[user, positive]]), all_items, excluded
    )
    assert set(negatives[0]) == {
        graph.node_index["title:i4"], graph.node_index["title:i5"]
    }
    assert len(graph.positive_interactions) == 1
    aliased = model._excluded_items_by_user([
        {"user_id": None, "user_key": "u1", "item_id": None, "title_id": "i2"}
    ])
    assert graph.node_index["title:i2"] in aliased[graph.node_index["user:u1"]]

    # The fit-level mask is accepted without changing the graph or introducing
    # a weighted held-out training row.
    model.fit(
        epochs=1,
        excluded_interactions=[("u1", "i2"), ("u1", "i3")],
    )
    assert len(graph.positive_interactions) == 1

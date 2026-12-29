"""Dependency-light heterogeneous LightGCN implemented with NumPy/SciPy.

The production image intentionally does not contain PyTorch.  This module keeps
that constraint literal: graph construction, propagation, BPR, optional
validation-only sampled-softmax InfoNCE, analytic reverse propagation, Adam and
learning-rate schedules are NumPy/SciPy code.  No optional accelerator is needed
for correctness.

The five approved relation groups are ``INTERACTED``, genre/mood, people, age
and series.  A group is a sum of its relation matrices.  Interaction weights are
retained in the graph and can be disabled for an ablation; relation and layer
weights are normalised independently.  Stage-1 ``type``/``decade`` features do
not create additional graph relations (C-507).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Sequence

import numpy as np
from scipy import sparse


RELATION_GROUPS = (
    ("INTERACTED",),
    ("HAS_GENRE", "HAS_MOOD"),
    ("DIRECTED", "ACTED_IN", "VOICE_ACTED_IN"),
    ("HAS_AGE",),
    ("IN_SERIES",),
)
GROUP_OF_RELATION = {
    relation: group
    for group, relations in enumerate(RELATION_GROUPS)
    for relation in relations
}
# ``None`` means the specification's uniform mean over all five relation
# groups (including empty groups).  Explicit sequences remain available for
# ablations and are normalised over active groups by _normalise_relation_weights.
DEFAULT_RELATION_WEIGHTS = None


def _prefix(relation: str, value: str) -> str:
    """Return an unambiguous internal node key for a raw identifier."""
    value = str(value)
    if ":" in value and value.split(":", 1)[0] in {
        "user", "title", "genre", "mood", "person", "age", "series",
    }:
        return value
    if relation == "HAS_GENRE":
        return f"genre:{value}"
    if relation == "HAS_MOOD":
        return f"mood:{value}"
    if relation in {"DIRECTED", "ACTED_IN", "VOICE_ACTED_IN"}:
        return f"person:{value}"
    if relation == "HAS_AGE":
        return f"age:{value}"
    if relation == "IN_SERIES":
        return f"series:{value}"
    return value


def symmetric_normalize(matrix: sparse.spmatrix) -> sparse.csr_matrix:
    """Symmetrise and symmetrically normalise one relation, without a self loop."""
    adjacency = (matrix + matrix.T).tocsr().astype(np.float64)
    adjacency.sum_duplicates()
    adjacency.setdiag(0)
    adjacency.eliminate_zeros()
    if adjacency.nnz and np.any(adjacency.data < 0):
        raise ValueError("LightGCN relation weights must be non-negative")
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    inverse_sqrt = np.zeros_like(degree, dtype=np.float64)
    nonzero = degree > 0
    inverse_sqrt[nonzero] = 1.0 / np.sqrt(degree[nonzero])
    normalizer = sparse.diags(inverse_sqrt, format="csr")
    return (normalizer @ adjacency @ normalizer).tocsr()


@dataclass
class HeterogeneousGraph:
    """Indexed nodes, five relation operators and positive interaction pairs."""

    node_ids: list[str]
    user_ids: list[str]
    item_ids: list[str]
    relation_groups: list[sparse.csr_matrix]
    positive_interactions: list[tuple[int, int]]
    # Raw matrices let an ablation disable interaction weights without
    # attempting to recover weights from an already normalised matrix.
    raw_relation_groups: list[sparse.csr_matrix] = field(default_factory=list)
    unweighted_relation_groups: list[sparse.csr_matrix] = field(default_factory=list)
    positive_interaction_weights: list[float] = field(default_factory=list)
    _node_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)
    _user_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)
    _item_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._node_index = {node: index for index, node in enumerate(self.node_ids)}
        self._user_index = {node: index for index, node in enumerate(self.user_ids)}
        self._item_index = {node: index for index, node in enumerate(self.item_ids)}
        if not self.raw_relation_groups:
            self.raw_relation_groups = list(self.relation_groups)
        if not self.unweighted_relation_groups:
            self.unweighted_relation_groups = list(self.relation_groups)
        if not self.positive_interaction_weights:
            self.positive_interaction_weights = [1.0] * len(self.positive_interactions)

    @property
    def node_index(self) -> dict[str, int]:
        return self._node_index

    @property
    def user_index(self) -> dict[str, int]:
        return self._user_index

    @property
    def item_index(self) -> dict[str, int]:
        return self._item_index

    @property
    def num_nodes(self) -> int:
        return len(self.node_ids)


def _raw_matrix(entries: Sequence[tuple[int, int, float]], size: int) -> sparse.csr_matrix:
    if not entries:
        return sparse.csr_matrix((size, size), dtype=np.float64)
    rows, columns, values = zip(*entries)
    return sparse.coo_matrix(
        (values, (rows, columns)), shape=(size, size), dtype=np.float64
    ).tocsr()


def build_graph(
    user_ids: Sequence[str],
    item_ids: Sequence[str],
    edges: Iterable[tuple[str, str, str, float]],
) -> HeterogeneousGraph:
    """Build a graph from ``(source, relation, target, weight)`` edges.

    Interaction edges accept raw IDs or ``user:``/``title:`` keys.  Other
    relations use raw item IDs as their source; label/person/series targets are
    prefixed by relation.  Interaction observations are summed per user/item,
    clipped to [-3, 3], and only net-positive pairs become edges.  Non-positive
    content edges are discarded; catalogue nodes remain available.
    """
    users = [str(value) for value in user_ids]
    items = [str(value) for value in item_ids]
    if len(set(users)) != len(users) or len(set(items)) != len(items):
        raise ValueError("user and item identifiers must be unique")
    if set(users) & set(items):
        raise ValueError("a raw identifier cannot be both a user and an item")

    node_ids = [f"user:{value}" for value in users] + [f"title:{value}" for value in items]
    seen_nodes = set(node_ids)
    user_nodes = set(node_ids[: len(users)])
    item_nodes = set(node_ids[len(users) :])
    normalised_edges: list[tuple[str, str, str, float]] = []
    interaction_weights: dict[tuple[str, str], float] = {}
    for source, relation, target, weight in edges:
        relation = str(relation).upper()
        if relation not in GROUP_OF_RELATION:
            raise ValueError(f"unsupported relation: {relation}")
        weight = float(weight)
        if relation == "INTERACTED":
            source_key = str(source) if str(source).startswith("user:") else f"user:{source}"
            target_key = str(target) if str(target).startswith("title:") else f"title:{target}"
            if source_key not in user_nodes or target_key not in item_nodes:
                raise ValueError(f"unknown interaction endpoints: {source} -> {target}")
            if not np.isfinite(weight):
                raise ValueError("interaction weights must be finite")
            # Collapse signed observations only after reading the whole pair.
            # Negative-only and net-zero pairs never become adjacency edges.
            key = (source_key, target_key)
            interaction_weights[key] = interaction_weights.get(key, 0.0) + weight
            continue
        if not np.isfinite(weight) or weight <= 0:
            continue  # content relations are non-negative adjacency matrices
        source_key = str(source) if str(source).startswith("title:") else f"title:{source}"
        target_key = _prefix(relation, str(target))
        if source_key not in item_nodes:
            raise ValueError(f"unknown item endpoint: {source}")
        normalised_edges.append((source_key, relation, target_key, weight))
        if target_key not in seen_nodes:
            seen_nodes.add(target_key)
            node_ids.append(target_key)

    for (source_key, target_key), weight in interaction_weights.items():
        weight = max(-3.0, min(3.0, weight))
        if weight <= 0:
            continue
        normalised_edges.append((source_key, "INTERACTED", target_key, weight))

    index = {node: position for position, node in enumerate(node_ids)}
    groups: list[list[tuple[int, int, float]]] = [[] for _ in RELATION_GROUPS]
    positives: list[tuple[int, int]] = []
    positive_weights: list[float] = []
    for source, relation, target, weight in normalised_edges:
        group = GROUP_OF_RELATION[relation]
        groups[group].append((index[source], index[target], weight))
        if relation == "INTERACTED":
            positives.append((index[source], index[target]))
            positive_weights.append(weight)

    raw_matrices = [_raw_matrix(entries, len(node_ids)) for entries in groups]
    matrices = [symmetric_normalize(matrix) for matrix in raw_matrices]
    unweighted_raw = [
        _raw_matrix(
            [(row, column, 1.0) for row, column, _weight in entries],
            len(node_ids),
        )
        if group_index == 0 else matrix
        for group_index, (entries, matrix) in enumerate(zip(groups, raw_matrices))
    ]
    unweighted = [symmetric_normalize(matrix) for matrix in unweighted_raw]
    return HeterogeneousGraph(
        node_ids=node_ids,
        user_ids=node_ids[: len(users)],
        item_ids=node_ids[len(users) : len(users) + len(items)],
        relation_groups=matrices,
        positive_interactions=positives,
        raw_relation_groups=raw_matrices,
        unweighted_relation_groups=unweighted,
        positive_interaction_weights=positive_weights,
    )


def _normalise_relation_weights(
    weights: Sequence[float] | None,
    matrices: Sequence[sparse.spmatrix],
    *,
    legacy_uniform: bool = False,
) -> list[float]:
    count = len(matrices)
    if count == 0:
        return []
    if weights is None:
        if legacy_uniform:
            return [1.0 / count] * count
        active = [index for index, matrix in enumerate(matrices) if matrix.nnz]
        if not active:
            return [1.0 / count] * count
        result = [0.0] * count
        for index in active:
            result[index] = 1.0 / len(active)
        return result
    if len(weights) != count:
        raise ValueError(f"relation_weights must have {count} entries")
    values = np.asarray(weights, dtype=np.float64)
    if not np.all(np.isfinite(values)) or np.any(values < 0):
        raise ValueError("relation_weights must be finite and non-negative")
    active = [index for index, matrix in enumerate(matrices) if matrix.nnz]
    if not active:
        return [1.0 / count] * count
    result = np.zeros(count, dtype=np.float64)
    active_values = values[active]
    if active_values.sum() <= 0:
        active_values = np.ones(len(active), dtype=np.float64)
    result[active] = active_values / active_values.sum()
    return result.tolist()


def _normalise_layer_weights(weights: Sequence[float] | None, layers: int) -> list[float]:
    count = layers + 1
    if weights is None:
        return [1.0 / count] * count
    if len(weights) != count:
        raise ValueError(f"layer_weights must have {count} entries for {layers} layers")
    values = np.asarray(weights, dtype=np.float64)
    if not np.all(np.isfinite(values)) or np.any(values < 0) or values.sum() <= 0:
        raise ValueError("layer_weights must be finite, non-negative and non-zero")
    return (values / values.sum()).tolist()


def _dropout_operator(
    operator: sparse.spmatrix, probability: float, rng: np.random.Generator
) -> sparse.csr_matrix:
    """Drop symmetric edges and apply inverted-dropout scaling."""
    if probability <= 0 or operator.nnz == 0:
        return operator.tocsr()
    if probability >= 1:
        return sparse.csr_matrix(operator.shape, dtype=np.float64)
    coo = operator.tocoo()
    keep = np.ones(coo.nnz, dtype=bool)
    edge_keep: dict[tuple[int, int], bool] = {}
    for index, (row, column) in enumerate(zip(coo.row, coo.col)):
        key = (min(int(row), int(column)), max(int(row), int(column)))
        if key not in edge_keep:
            edge_keep[key] = bool(rng.random() >= probability)
        keep[index] = edge_keep[key]
    scale = 1.0 / (1.0 - probability)
    return sparse.csr_matrix(
        (coo.data[keep] * scale, (coo.row[keep], coo.col[keep])),
        shape=operator.shape,
        dtype=np.float64,
    )


def propagate(
    embeddings: np.ndarray,
    relation_groups: Sequence[sparse.spmatrix],
    layers: int = 2,
    *,
    relation_weights: Sequence[float] | None = None,
    edge_dropout: float = 0.0,
    rng: np.random.Generator | None = None,
) -> list[np.ndarray]:
    """Return ``[E0, E1, ..., EK]`` using weighted relation operators.

    With ``relation_weights=None`` the historical uniform mean over all five
    groups is retained for compatibility.  Passing an explicit sequence
    redistributes weight away from empty groups and normalises active groups to
    one.  ``edge_dropout`` is primarily used by :class:`LightGCN` during fit.
    """
    if layers < 0:
        raise ValueError("layers must be non-negative")
    if not relation_groups:
        raise ValueError("at least one relation group is required")
    if not 0.0 <= edge_dropout <= 1.0:
        raise ValueError("edge_dropout must be between 0 and 1")
    current = np.asarray(embeddings, dtype=np.float64)
    result = [current]
    weights = _normalise_relation_weights(
        relation_weights, relation_groups, legacy_uniform=relation_weights is None
    )
    random = rng or np.random.default_rng(0)
    for _ in range(layers):
        next_value = np.zeros_like(current, dtype=np.float64)
        for weight, group in zip(weights, relation_groups):
            if weight == 0:
                continue
            operator = _dropout_operator(group, edge_dropout, random)
            next_value += weight * (operator @ current)
        current = next_value
        result.append(current)
    return result


def _sigmoid(value: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(value, -60.0, 60.0)))


def _l2_normalize(vectors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    norms = np.linalg.norm(vectors, axis=-1)
    safe_norms = np.maximum(norms, 1e-12)
    return vectors / safe_norms[..., None], safe_norms


def infonce_loss_and_gradient(
    embeddings: np.ndarray,
    user_indices: np.ndarray,
    positive_indices: np.ndarray,
    negative_indices: np.ndarray,
    *,
    temperature: float = 0.2,
) -> tuple[float, np.ndarray]:
    """Sampled-softmax InfoNCE loss and its exact gradient wrt final vectors.

    For each row the candidate list is ``[positive, negative_1, ...]``.  The
    loss is the mean row cross-entropy.  Cosine logits are divided by
    ``temperature``.  The returned gradient includes the Jacobian of L2
    normalisation, i.e. it is with respect to the *unnormalised* final vectors.
    No L2 penalty is added here; model-level batch-active regularisation is
    added by ``LightGCN`` after backpropagation to ``E0``.
    """
    if temperature <= 0:
        raise ValueError("temperature must be positive")
    final = np.asarray(embeddings, dtype=np.float64)
    users = np.asarray(user_indices, dtype=np.int64).reshape(-1)
    positives = np.asarray(positive_indices, dtype=np.int64).reshape(-1)
    negatives = np.asarray(negative_indices, dtype=np.int64)
    if negatives.ndim == 1:
        negatives = negatives.reshape(len(users), -1)
    if negatives.ndim != 2 or negatives.shape[0] != len(users):
        raise ValueError("negative_indices must have shape (batch, num_negatives)")
    if len(positives) != len(users) or len(users) == 0:
        raise ValueError("user and positive indices must be non-empty and aligned")
    candidate_indices = np.concatenate((positives[:, None], negatives), axis=1)
    user_vectors = final[users]
    candidate_vectors = final[candidate_indices]
    user_hat, user_norms = _l2_normalize(user_vectors)
    candidate_hat, candidate_norms = _l2_normalize(candidate_vectors)
    logits = np.einsum("bd,bcd->bc", user_hat, candidate_hat) / temperature
    logits -= logits.max(axis=1, keepdims=True)
    probabilities = np.exp(logits)
    probabilities /= probabilities.sum(axis=1, keepdims=True)
    loss = float(-np.log(np.maximum(probabilities[:, 0], 1e-300)).mean())

    # d loss / d cosine logit, including the 1/temperature factor.
    coefficients = probabilities.copy()
    coefficients[:, 0] -= 1.0
    # The reported loss is a mean over rows, so its gradient has the same
    # 1/batch factor.  The model scales both back to a batch sum for Adam.
    coefficients /= temperature * len(users)
    grad_user_hat = np.einsum("bc,bcd->bd", coefficients, candidate_hat)
    grad_candidate_hat = coefficients[:, :, None] * user_hat[:, None, :]

    # If h=x/||x||, dL/dx=(dL/dh-h(h^T dL/dh))/||x||.
    grad_user = (
        grad_user_hat
        - user_hat * np.sum(grad_user_hat * user_hat, axis=1)[:, None]
    ) / user_norms[:, None]
    grad_candidates = (
        grad_candidate_hat
        - candidate_hat
        * np.sum(grad_candidate_hat * candidate_hat, axis=2)[:, :, None]
    ) / candidate_norms[:, :, None]

    gradient = np.zeros_like(final, dtype=np.float64)
    np.add.at(gradient, users, grad_user)
    np.add.at(gradient, positives, grad_candidates[:, 0, :])
    if negatives.size:
        np.add.at(
            gradient,
            negatives.reshape(-1),
            grad_candidates[:, 1:, :].reshape(-1, final.shape[1]),
        )
    return loss, gradient


# Readable aliases for finite-difference tests and external evaluators.
infonce_loss_and_grad = infonce_loss_and_gradient
infonce_sampled_softmax = infonce_loss_and_gradient


def backprop_through_propagation(
    grad_final: np.ndarray,
    operator_t: sparse.spmatrix,
    layer_weights: Sequence[float],
) -> np.ndarray:
    """Backpropagate a readout gradient through ``E_k=P^k E0``.

    If ``F=sum_k w_k E_k`` and ``dL/dF=g``, then
    ``dL/dE0=sum_k w_k (P^T)^k g``.  Keeping the weights inside this loop is
    important for non-uniform layer readouts.
    """
    values = np.asarray(layer_weights, dtype=np.float64)
    if len(values) < 1:
        raise ValueError("at least one layer weight is required")
    gradient = values[0] * grad_final
    adjoint = grad_final
    for weight in values[1:]:
        adjoint = operator_t @ adjoint
        gradient = gradient + weight * adjoint
    return gradient


@dataclass
class _BatchGradient:
    loss: float
    gradient: np.ndarray


class LightGCN:
    """Heterogeneous LightGCN with pure NumPy BPR or InfoNCE training."""

    def __init__(
        self,
        graph: HeterogeneousGraph,
        *,
        dimensions: int = 64,
        layers: int = 2,
        learning_rate: float = 1e-3,
        batch_size: int = 4096,
        epochs: int = 40,
        l2: float = 1e-4,
        seed: int = 20261019,
        loss_type: str = "bpr",
        num_negatives: int | None = None,
        temperature: float = 0.2,
        use_edge_weights: bool = True,
        relation_weights: Sequence[float] | None = DEFAULT_RELATION_WEIGHTS,
        layer_weights: Sequence[float] | None = None,
        edge_dropout: float = 0.0,
        warmup_epochs: int = 0,
        min_lr: float = 1e-3,
        lr: float | None = None,
        patience: int = 5,
        fold_in_negative_penalty: float = 0.35,
        loss: str | None = None,
        excluded_interactions: Iterable | None = None,
    ) -> None:
        if loss is not None:
            loss_type = loss
        loss_type = str(loss_type).lower()
        if loss_type not in {"bpr", "infonce"}:
            raise ValueError("loss_type must be 'bpr' or 'infonce'")
        if num_negatives is None:
            # The approved BPR operating point uses three negatives; InfoNCE
            # remains an explicit ablation with its own default.
            num_negatives = 8 if loss_type == "infonce" else 3
        if dimensions <= 0 or layers < 0 or epochs < 0 or batch_size <= 0:
            raise ValueError("invalid LightGCN hyperparameters")
        if num_negatives <= 0 or temperature <= 0 or l2 < 0:
            raise ValueError("invalid negative sampling/temperature/regularisation")
        if not 0.0 <= edge_dropout <= 1.0:
            raise ValueError("edge_dropout must be between 0 and 1")
        if warmup_epochs < 0 or min_lr < 0 or patience < 0:
            raise ValueError("invalid schedule/early-stopping hyperparameters")
        if lr is not None:
            learning_rate = lr
        if learning_rate <= 0:
            raise ValueError("learning_rate must be positive")
        self.graph = graph
        self.dimensions = int(dimensions)
        self.layers = int(layers)
        self.learning_rate = float(learning_rate)
        self.batch_size = int(batch_size)
        self.epochs = int(epochs)
        self.l2 = float(l2)
        self.seed = int(seed)
        self.loss_type = loss_type
        self.num_negatives = int(num_negatives)
        self.temperature = float(temperature)
        self.use_edge_weights = bool(use_edge_weights)
        self.edge_dropout = float(edge_dropout)
        self.warmup_epochs = int(warmup_epochs)
        self.min_lr = float(min_lr)
        self.patience = int(patience)
        self.fold_in_negative_penalty = float(fold_in_negative_penalty)
        # Optional known-pair mask for negative sampling.  It is deliberately
        # separate from ``graph.positive_interactions``: held-out labels may be
        # used only to avoid false negatives, never as training edges.
        self.excluded_interactions = list(excluded_interactions or [])
        self.rng = np.random.default_rng(seed)
        self.initial_embeddings = self.rng.normal(
            0.0, 0.1, size=(graph.num_nodes, self.dimensions)
        )
        self.embeddings = self.initial_embeddings.copy()
        self.layer_embeddings: list[np.ndarray] = [self.embeddings]
        self.loss_history: list[float] = []
        self._adam_step = 0
        self._adam_m = np.zeros_like(self.initial_embeddings)
        self._adam_v = np.zeros_like(self.initial_embeddings)

        source_groups = (
            graph.relation_groups if self.use_edge_weights else graph.unweighted_relation_groups
        )
        self._full_relation_groups = [group.tocsr() for group in source_groups]
        self._legacy_relation_weights = relation_weights is None
        self.relation_weights = _normalise_relation_weights(
            relation_weights,
            self._full_relation_groups,
            legacy_uniform=self._legacy_relation_weights,
        )
        self.layer_weights = _normalise_layer_weights(layer_weights, self.layers)
        self._full_merged = self._merge(self._full_relation_groups)
        self._training_merged = self._full_merged
        self.best_epoch: int | None = None
        self.best_validation_ndcg_at_10: float | None = None
        self.early_stopped_epoch: int | None = None
        self._best_state: tuple[np.ndarray, list[np.ndarray], np.ndarray] | None = None
        self._refresh_embeddings()

    def _merge(self, operators: Sequence[sparse.spmatrix]) -> sparse.csr_matrix:
        if not operators:
            return sparse.csr_matrix((self.graph.num_nodes, self.graph.num_nodes))
        total = sparse.csr_matrix(operators[0].shape, dtype=np.float64)
        for weight, operator in zip(self.relation_weights, operators):
            if weight:
                total = total + weight * operator
        return total.tocsr()

    def _merged_operator(self) -> sparse.csr_matrix:
        return self._full_merged

    def _dropout_merged(self) -> sparse.csr_matrix:
        if self.edge_dropout <= 0:
            return self._full_merged
        operators = [
            _dropout_operator(group, self.edge_dropout, self.rng)
            for group in self._full_relation_groups
        ]
        return self._merge(operators)

    def _propagate_with(self, embeddings: np.ndarray, merged: sparse.spmatrix) -> list[np.ndarray]:
        current = np.asarray(embeddings, dtype=np.float64)
        result = [current]
        for _ in range(self.layers):
            current = merged @ current
            result.append(current)
        return result

    def _readout(self, layer_values: Sequence[np.ndarray]) -> np.ndarray:
        return sum(
            weight * value for weight, value in zip(self.layer_weights, layer_values)
        )

    def _refresh_embeddings(self, merged: sparse.spmatrix | None = None) -> None:
        operator = self._full_merged if merged is None else merged
        self.layer_embeddings = self._propagate_with(self.initial_embeddings, operator)
        self.embeddings = self._readout(self.layer_embeddings)

    def propagate(self, embeddings: np.ndarray | None = None) -> list[np.ndarray]:
        return self._propagate_with(
            self.initial_embeddings if embeddings is None else embeddings,
            self._full_merged,
        )

    def _positive_items_by_user(self) -> dict[int, set[int]]:
        result: dict[int, set[int]] = {}
        for user, item in self.graph.positive_interactions:
            result.setdefault(user, set()).add(item)
        return result

    def _excluded_items_by_user(self, interactions: Iterable) -> dict[int, set[int]]:
        """Resolve known raw user/item pairs to global graph node indices.

        The mask includes both positive and negative known interactions.  A
        user who has no training node is irrelevant to fitting and is skipped;
        an unknown item is likewise not a catalogue negative.  Invalid record
        shapes fail closed instead of silently disabling the mask.
        """
        result = self._positive_items_by_user()
        node_index = self.graph.node_index
        for row in interactions:
            if isinstance(row, Mapping):
                user = next(
                    (row.get(key) for key in ("user_id", "user_key", "user")
                     if row.get(key) not in (None, "")),
                    None,
                )
                item = next(
                    (row.get(key) for key in ("item_id", "title_id", "item")
                     if row.get(key) not in (None, "")),
                    None,
                )
            elif any(hasattr(row, key) for key in ("user_id", "user_key", "user", "item_id", "title_id", "item")):
                user = next(
                    (getattr(row, key, None) for key in ("user_id", "user_key", "user")
                     if getattr(row, key, None) not in (None, "")),
                    None,
                )
                item = next(
                    (getattr(row, key, None) for key in ("item_id", "title_id", "item")
                     if getattr(row, key, None) not in (None, "")),
                    None,
                )
            elif isinstance(row, (tuple, list)) and len(row) >= 2:
                user, item = row[0], row[1]
            else:
                raise TypeError(f"unsupported excluded interaction: {row!r}")
            if user is None or item is None:
                raise ValueError(f"excluded interaction needs user and item: {row!r}")
            user_text = str(user)
            item_text = str(item)
            user_key = user_text if user_text.startswith("user:") else f"user:{user_text}"
            item_key = item_text if item_text.startswith("title:") else f"title:{item_text}"
            user_index = node_index.get(user_key)
            item_index = node_index.get(item_key)
            if user_index is None or item_index is None:
                continue
            result.setdefault(user_index, set()).add(item_index)
        return result

    def learning_rate_at(self, epoch: int) -> float:
        """Linear warmup followed by cosine decay to ``min_lr``."""
        if self.warmup_epochs and epoch < self.warmup_epochs:
            return self.learning_rate * float(epoch + 1) / self.warmup_epochs
        denominator = max(1, self.epochs - self.warmup_epochs - 1)
        progress = min(1.0, max(0.0, (epoch - self.warmup_epochs) / denominator))
        cosine = 0.5 * (1.0 + np.cos(np.pi * progress))
        return float(self.min_lr + (self.learning_rate - self.min_lr) * cosine)

    # American spelling alias used by some offline callers.
    learning_rate_for_epoch = learning_rate_at

    def _sample_negatives(
        self,
        batch_pairs: np.ndarray,
        all_items_arr: np.ndarray,
        positives_by_user: dict[int, set[int]],
        eligible_cache: dict[int, np.ndarray] | None = None,
    ) -> np.ndarray:
        """Sample items not present in the user's known-pair exclusion set.

        ``positives_by_user`` retains its legacy name for callers, but the fit
        path supplies the union of training edges and any explicit held-out
        mask.  Thus a validation/test pair cannot be sampled as a negative.
        """
        count = len(batch_pairs)
        result = np.full((count, self.num_negatives), -1, dtype=np.int64)
        if not len(all_items_arr):
            return result
        if eligible_cache is None:
            eligible_cache = {}
        for row, (user, _positive) in enumerate(batch_pairs):
            user = int(user)
            positive_set = positives_by_user.get(user, set())
            if user not in eligible_cache:
                eligible_cache[user] = np.asarray(
                    [item for item in all_items_arr if int(item) not in positive_set],
                    dtype=np.int64,
                )
            eligible = eligible_cache[user]
            if not len(eligible):
                continue
            if len(eligible) >= self.num_negatives:
                chosen = self.rng.choice(eligible, size=self.num_negatives, replace=False)
            else:
                chosen = self.rng.choice(eligible, size=self.num_negatives, replace=True)
            result[row] = chosen
        return result

    def _batch_gradient(
        self,
        final: np.ndarray,
        batch_pairs: np.ndarray,
        negatives: np.ndarray,
        merged_t: sparse.spmatrix,
        initial: np.ndarray,
    ) -> _BatchGradient:
        if self.loss_type == "infonce":
            data_loss, grad_final = infonce_loss_and_gradient(
                final,
                batch_pairs[:, 0],
                batch_pairs[:, 1],
                negatives,
                temperature=self.temperature,
            )
            # InfoNCE's public function returns a mean over rows.  Scale it to
            # the batch sum so BPR and InfoNCE have comparable Adam updates.
            data_loss *= len(batch_pairs)
            grad_final *= len(batch_pairs)
        else:
            data_loss, grad_final = self._bpr_loss_gradient(final, batch_pairs, negatives)
        gradient0 = backprop_through_propagation(
            grad_final, merged_t, self.layer_weights
        )
        active = np.unique(
            np.concatenate(
                (batch_pairs[:, 0], batch_pairs[:, 1], negatives.reshape(-1))
            )
        )
        if self.l2 and len(active):
            gradient0[active] += self.l2 * initial[active]
            data_loss += 0.5 * self.l2 * float(np.sum(initial[active] ** 2))
        return _BatchGradient(float(data_loss), gradient0)

    def _bpr_loss_gradient(
        self,
        final: np.ndarray,
        batch_pairs: np.ndarray,
        negatives: np.ndarray,
    ) -> tuple[float, np.ndarray]:
        users = batch_pairs[:, 0]
        positives = batch_pairs[:, 1]
        user_vectors = final[users]
        positive_vectors = final[positives]
        negative_vectors = final[negatives]
        differences = np.sum(
            user_vectors[:, None, :]
            * (positive_vectors[:, None, :] - negative_vectors),
            axis=2,
        )
        batch_loss = float(np.logaddexp(0.0, -differences).mean(axis=1).sum())
        coefficients = (_sigmoid(differences) - 1.0) / self.num_negatives
        gradient = np.zeros_like(final, dtype=np.float64)
        np.add.at(
            gradient,
            users,
            np.sum(
                coefficients[:, :, None]
                * (positive_vectors[:, None, :] - negative_vectors),
                axis=1,
            ),
        )
        np.add.at(
            gradient,
            positives,
            np.sum(coefficients[:, :, None] * user_vectors[:, None, :], axis=1),
        )
        np.add.at(
            gradient,
            negatives.reshape(-1),
            (-coefficients[:, :, None] * user_vectors[:, None, :]).reshape(
                -1, self.dimensions
            ),
        )
        return batch_loss, gradient

    def _adam_update(self, gradient: np.ndarray, learning_rate: float | None = None) -> None:
        self._adam_step += 1
        beta1, beta2, epsilon = 0.9, 0.999, 1e-8
        self._adam_m = beta1 * self._adam_m + (1.0 - beta1) * gradient
        self._adam_v = beta2 * self._adam_v + (1.0 - beta2) * gradient * gradient
        correction1 = 1.0 - beta1**self._adam_step
        correction2 = 1.0 - beta2**self._adam_step
        rate = self.learning_rate if learning_rate is None else learning_rate
        self.initial_embeddings -= rate * (self._adam_m / correction1) / (
            np.sqrt(self._adam_v / correction2) + epsilon
        )

    def _snapshot(self) -> tuple[np.ndarray, list[np.ndarray], np.ndarray]:
        return (
            self.initial_embeddings.copy(),
            [value.copy() for value in self.layer_embeddings],
            self.embeddings.copy(),
        )

    def _restore(self, state: tuple[np.ndarray, list[np.ndarray], np.ndarray]) -> None:
        initial, layers, embeddings = state
        self.initial_embeddings = initial.copy()
        self.layer_embeddings = [value.copy() for value in layers]
        self.embeddings = embeddings.copy()

    def _validation_value(self, value) -> float | None:
        if isinstance(value, Mapping):
            value = value.get("ndcg@10", value.get("ndcg", value.get("metric")))
        if value is None:
            return None
        value = float(value)
        return value if np.isfinite(value) else None

    def fit(
        self,
        validation_callback: Callable[["LightGCN", int], float | Mapping] | None = None,
        *,
        epochs: int | None = None,
        patience: int | None = None,
        validation_data=None,
        excluded_interactions: Iterable | None = None,
    ) -> "LightGCN":
        """Fit on the graph's positive interactions only.

        ``validation_callback(model, epoch)`` may return NDCG@10 (or a mapping
        containing it).  It is supplied by the offline validation harness; the
        model never reads ``test_final`` itself.  ``excluded_interactions`` is
        an optional known-pair mask (including validation/test pairs when the
        caller explicitly supplies them); those rows are never added to the
        graph or fitted as weighted examples.  The best embeddings are restored
        when early stopping triggers or training finishes.
        """
        if validation_callback is None and callable(validation_data):
            validation_callback = validation_data
        if validation_data is not None and not callable(validation_data):
            raise TypeError("validation_data must be a callback or None")
        # A fit call starts a new validation/run manifest.  In particular, do
        # not retain a best epoch from an earlier call with different data.
        self.best_epoch = None
        self.best_validation_ndcg_at_10 = None
        self.early_stopped_epoch = None
        self._best_state = None
        if epochs is not None:
            if epochs < 0:
                raise ValueError("epochs must be non-negative")
            self.epochs = int(epochs)
        patience = self.patience if patience is None else int(patience)
        positives = list(self.graph.positive_interactions)
        all_items_arr = np.asarray(
            [self.graph.node_index[item] for item in self.graph.item_ids], dtype=np.int64
        )
        if not positives or not len(all_items_arr) or self.epochs == 0:
            self._refresh_embeddings()
            self.loss_history = [0.0] if not positives else self.loss_history
            return self
        positives_arr = np.asarray(positives, dtype=np.int64)
        excluded_by_user = self._excluded_items_by_user(
            [*self.excluded_interactions, *(excluded_interactions or [])]
        )
        positives_by_user = excluded_by_user
        full_users = {
            user for user, items in positives_by_user.items() if len(items) >= len(all_items_arr)
        }
        merged_t = self._full_merged.T.tocsr()
        self.loss_history = []
        self._adam_step = 0
        self._adam_m = np.zeros_like(self.initial_embeddings)
        self._adam_v = np.zeros_like(self.initial_embeddings)
        best_score = -float("inf")
        stale_epochs = 0
        # Eligible-item lists depend only on the training graph, not on the
        # epoch or batch.  Reusing them avoids rescanning the full catalogue
        # for every positive edge (a major cost on MovieLens-sized graphs).
        eligible_cache: dict[int, np.ndarray] = {}
        for epoch in range(self.epochs):
            training_merged = self._dropout_merged()
            training_t = training_merged.T.tocsr()
            order = self.rng.permutation(len(positives_arr))
            epoch_loss = 0.0
            batches = 0
            rate = self.learning_rate_at(epoch)
            for start in range(0, len(order), self.batch_size):
                batch_pairs = positives_arr[order[start : start + self.batch_size]]
                if full_users:
                    keep = np.asarray(
                        [int(user) not in full_users for user in batch_pairs[:, 0]], dtype=bool
                    )
                    batch_pairs = batch_pairs[keep]
                if not len(batch_pairs):
                    continue
                negatives = self._sample_negatives(
                    batch_pairs, all_items_arr, positives_by_user, eligible_cache
                )
                valid = np.all(negatives >= 0, axis=1)
                if not np.all(valid):
                    batch_pairs = batch_pairs[valid]
                    negatives = negatives[valid]
                if not len(batch_pairs):
                    continue
                layer_values = self._propagate_with(self.initial_embeddings, training_merged)
                final = self._readout(layer_values)
                batch = self._batch_gradient(
                    final, batch_pairs, negatives, training_t, self.initial_embeddings
                )
                self._adam_update(batch.gradient, rate)
                epoch_loss += batch.loss
                batches += 1
            self._refresh_embeddings()
            self.loss_history.append(epoch_loss / max(1, batches))
            if validation_callback is not None:
                value = self._validation_value(validation_callback(self, epoch))
                if value is not None:
                    if value > best_score + 1e-12:
                        best_score = value
                        self.best_epoch = epoch
                        self.best_validation_ndcg_at_10 = value
                        self._best_state = self._snapshot()
                        stale_epochs = 0
                    else:
                        stale_epochs += 1
                    if patience and stale_epochs >= patience:
                        self.early_stopped_epoch = epoch
                        break
        if self._best_state is not None:
            self._restore(self._best_state)
        self._refresh_embeddings()
        return self

    def _history_items(self, history: Iterable[str] | None) -> list[int]:
        if history is None:
            return []
        node_index = self.graph.node_index
        result = []
        for value in history:
            key = str(value) if str(value).startswith("title:") else f"title:{value}"
            if key in node_index:
                result.append(node_index[key])
        return result

    def user_embedding(
        self,
        user_id: str,
        history: Iterable[str] | None = None,
        negative_history: Iterable[str] | None = None,
    ) -> np.ndarray:
        """Return a trained user vector or fold in positive/negative history."""
        user_key = str(user_id) if str(user_id).startswith("user:") else f"user:{user_id}"
        user_index = self.graph.node_index.get(user_key)
        history_items = self._history_items(history)
        if user_index is not None:
            vector = self.embeddings[user_index].copy()
        elif history_items:
            vector = self.embeddings[history_items].mean(axis=0)
        else:
            vector = np.zeros(self.dimensions, dtype=np.float64)
        negative_items = self._history_items(negative_history)
        if negative_items:
            vector -= self.fold_in_negative_penalty * self.embeddings[negative_items].mean(axis=0)
        return vector

    def affinity(
        self,
        user_id: str,
        title_ids: Sequence[str],
        history: Iterable[str] | None = None,
        negative_history: Iterable[str] | None = None,
    ) -> np.ndarray:
        """Return one real dot-product affinity per requested title."""
        if not title_ids:
            return np.asarray([], dtype=np.float64)
        user_vector = self.user_embedding(user_id, history, negative_history)
        node_index = self.graph.node_index
        indices = np.empty(len(title_ids), dtype=np.int64)
        for position, title_id in enumerate(title_ids):
            key = (
                title_id
                if isinstance(title_id, str) and title_id.startswith("title:")
                else f"title:{title_id}"
            )
            index = node_index.get(key)
            if index is None:
                raise KeyError(f"title is not in the trained graph: {title_id}")
            indices[position] = index
        return self.embeddings[indices] @ user_vector

    def score(
        self,
        user_id: str,
        title_ids: Sequence[str],
        history: Iterable[str] | None = None,
        negative_history: Iterable[str] | None = None,
    ) -> np.ndarray:
        return self.affinity(user_id, title_ids, history, negative_history)

    # Explicit method wrappers make the analytic gradient easy to test without
    # relying on a private standalone function name.
    def infonce_loss_and_gradient(
        self,
        embeddings: np.ndarray,
        user_indices: np.ndarray,
        positive_indices: np.ndarray,
        negative_indices: np.ndarray,
        *,
        temperature: float | None = None,
    ) -> tuple[float, np.ndarray]:
        return infonce_loss_and_gradient(
            embeddings,
            user_indices,
            positive_indices,
            negative_indices,
            temperature=self.temperature if temperature is None else temperature,
        )


def train_lightgcn(
    user_ids: Sequence[str],
    item_ids: Sequence[str],
    edges: Iterable[tuple[str, str, str, float]],
    **kwargs,
) -> LightGCN:
    """Convenience entry point used by offline training CLIs and tests."""
    graph = build_graph(user_ids, item_ids, edges)
    return LightGCN(graph, **kwargs).fit()

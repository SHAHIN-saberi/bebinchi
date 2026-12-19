"""Small, dependency-light heterogeneous LightGCN.

Only NumPy and SciPy sparse matrices are required.  The implementation keeps
node identities explicit, drops non-positive interaction edges, symmetrises
each relation before symmetric normalisation, and uses the uniform mean of
the initial and propagated layers (no nonlinearity or self loop).

The five relation groups are ``INTERACTED``, genre/mood, people, age and
series.  A group is the sum of its relation matrices; propagation averages
the five group operators.  This is deliberately small enough for the offline
CLI and for synthetic-graph tests, not a replacement for a distributed graph
training system.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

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


def _prefix(relation: str, value: str) -> str:
    """Return an unambiguous internal node key for a raw identifier."""
    value = str(value)
    if ":" in value and value.split(":", 1)[0] in {
        "user", "title", "genre", "mood", "person", "age", "series"
    }:
        return value
    if relation == "INTERACTED":
        # Callers normally supply already typed keys for mixed graphs.  Raw
        # interaction edges use the conventional user/title prefixes below.
        return value
    if relation in {"HAS_GENRE"}:
        return f"genre:{value}"
    if relation in {"HAS_MOOD"}:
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
    adjacency = (matrix + matrix.T).tocsr()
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

    @property
    def node_index(self) -> dict[str, int]:
        return {node: index for index, node in enumerate(self.node_ids)}

    @property
    def user_index(self) -> dict[str, int]:
        return {node: index for index, node in enumerate(self.user_ids)}

    @property
    def item_index(self) -> dict[str, int]:
        return {node: index for index, node in enumerate(self.item_ids)}

    @property
    def num_nodes(self) -> int:
        return len(self.node_ids)


def build_graph(
    user_ids: Sequence[str],
    item_ids: Sequence[str],
    edges: Iterable[tuple[str, str, str, float]],
) -> HeterogeneousGraph:
    """Build a graph from ``(source, relation, target, weight)`` edges.

    Interaction edges accept raw IDs or ``user:``/``title:`` keys.  For raw
    interaction edges the source is a user and the target an item.  Other
    relations use raw item IDs as their source; label/person/series targets
    are prefixed by relation.  Already prefixed keys are preserved.
    """
    users = [str(value) for value in user_ids]
    items = [str(value) for value in item_ids]
    if len(set(users)) != len(users) or len(set(items)) != len(items):
        raise ValueError("user and item identifiers must be unique")
    if set(users) & set(items):
        raise ValueError("a raw identifier cannot be both a user and an item")

    node_ids = [f"user:{value}" for value in users] + [f"title:{value}" for value in items]
    user_nodes = set(node_ids[: len(users)])
    item_nodes = set(node_ids[len(users) :])
    normalised_edges: list[tuple[str, str, str, float]] = []
    for source, relation, target, weight in edges:
        relation = str(relation).upper()
        if relation not in GROUP_OF_RELATION:
            raise ValueError(f"unsupported relation: {relation}")
        weight = float(weight)
        if not np.isfinite(weight) or weight <= 0:
            continue  # every graph relation is a non-negative adjacency
        if relation == "INTERACTED":
            source_key = str(source) if str(source).startswith("user:") else f"user:{source}"
            target_key = str(target) if str(target).startswith("title:") else f"title:{target}"
            if source_key not in user_nodes or target_key not in item_nodes:
                raise ValueError(f"unknown interaction endpoints: {source} -> {target}")
        else:
            source_key = str(source) if str(source).startswith("title:") else f"title:{source}"
            target_key = _prefix(relation, str(target))
            if source_key not in item_nodes:
                raise ValueError(f"unknown item endpoint: {source}")
        normalised_edges.append((source_key, relation, target_key, weight))
        if target_key not in node_ids:
            node_ids.append(target_key)

    index = {node: position for position, node in enumerate(node_ids)}
    groups: list[list[tuple[int, int, float]]] = [[] for _ in RELATION_GROUPS]
    positives: list[tuple[int, int]] = []
    for source, relation, target, weight in normalised_edges:
        group = GROUP_OF_RELATION[relation]
        groups[group].append((index[source], index[target], weight))
        if relation == "INTERACTED":
            positives.append((index[source], index[target]))

    matrices = []
    for entries in groups:
        if entries:
            rows, columns, values = zip(*entries)
            matrix = sparse.coo_matrix(
                (values, (rows, columns)), shape=(len(node_ids), len(node_ids))
            ).tocsr()
        else:
            matrix = sparse.csr_matrix((len(node_ids), len(node_ids)), dtype=np.float64)
        matrices.append(symmetric_normalize(matrix))

    return HeterogeneousGraph(
        node_ids=node_ids,
        user_ids=node_ids[: len(users)],
        item_ids=node_ids[len(users) : len(users) + len(items)],
        relation_groups=matrices,
        positive_interactions=positives,
    )


def propagate(
    embeddings: np.ndarray, relation_groups: Sequence[sparse.spmatrix], layers: int = 2
) -> list[np.ndarray]:
    """Return ``[E0, E1, ..., EK]`` using the five group operators."""
    if layers < 0:
        raise ValueError("layers must be non-negative")
    current = np.asarray(embeddings, dtype=np.float64)
    result = [current]
    if not relation_groups:
        raise ValueError("at least one relation group is required")
    for _ in range(layers):
        current = sum(group @ current for group in relation_groups) / len(relation_groups)
        result.append(current)
    return result


def _sigmoid(value: np.ndarray) -> np.ndarray:
    # The clipping avoids overflow for synthetic graphs with large scores.
    return 1.0 / (1.0 + np.exp(-np.clip(value, -60.0, 60.0)))


class LightGCN:
    """Heterogeneous LightGCN with BPR and a NumPy Adam optimiser."""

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
    ) -> None:
        if dimensions <= 0 or layers < 0 or epochs < 0 or batch_size <= 0:
            raise ValueError("invalid LightGCN hyperparameters")
        self.graph = graph
        self.dimensions = int(dimensions)
        self.layers = int(layers)
        self.learning_rate = float(learning_rate)
        self.batch_size = int(batch_size)
        self.epochs = int(epochs)
        self.l2 = float(l2)
        self.seed = int(seed)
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

    def propagate(self, embeddings: np.ndarray | None = None) -> list[np.ndarray]:
        return propagate(
            self.initial_embeddings if embeddings is None else embeddings,
            self.graph.relation_groups,
            self.layers,
        )

    def _positive_items_by_user(self) -> dict[int, set[int]]:
        result: dict[int, set[int]] = {}
        for user, item in self.graph.positive_interactions:
            result.setdefault(user, set()).add(item)
        return result

    def fit(self) -> "LightGCN":
        """Fit BPR with one sampled negative per positive and Adam updates."""
        positives = list(self.graph.positive_interactions)
        if not positives:
            self.layer_embeddings = self.propagate()
            self.embeddings = sum(self.layer_embeddings) / (self.layers + 1)
            self.loss_history = [0.0]
            return self
        positives_by_user = self._positive_items_by_user()
        # Global node indices, not positions within the item-only list.
        all_items = sorted(self.graph.item_index.values())
        # Build each user's eligible negative list once, not once per BPR
        # triple.  This keeps the offline CLI usable on the full catalogue.
        negative_candidates = {
            user: [item for item in all_items if item not in items]
            for user, items in positives_by_user.items()
        }
        for epoch in range(self.epochs):
            order = self.rng.permutation(len(positives))
            epoch_loss = 0.0
            batches = 0
            for start in range(0, len(order), self.batch_size):
                # Recompute after every Adam update.  Sharing a stale final
                # matrix across batches would not be mini-batch BPR: later
                # batches would still differentiate through the old parameters.
                layer_values = self.propagate()
                final = sum(layer_values) / (self.layers + 1)
                batch = [positives[int(i)] for i in order[start : start + self.batch_size]]
                grad_final = np.zeros_like(final)
                batch_loss = 0.0
                for user, positive in batch:
                    candidates = negative_candidates.get(user, [])
                    if not candidates:
                        continue
                    negative = int(candidates[int(self.rng.integers(len(candidates)))])
                    user_vector = final[user]
                    positive_vector = final[positive]
                    negative_vector = final[negative]
                    difference = float(user_vector @ (positive_vector - negative_vector))
                    batch_loss += float(np.logaddexp(0.0, -difference))
                    coefficient = float(_sigmoid(np.asarray(difference)) - 1.0)
                    grad_final[user] += coefficient * (positive_vector - negative_vector)
                    grad_final[positive] += coefficient * user_vector
                    grad_final[negative] -= coefficient * user_vector
                if not batch:
                    continue
                # Uniform layer readout and reverse-mode sparse propagation.
                grad_layers = [np.zeros_like(final) for _ in range(self.layers + 1)]
                for layer in range(self.layers + 1):
                    grad_layers[layer] = grad_final / (self.layers + 1)
                for layer in range(self.layers, 0, -1):
                    # The readout factor is already present in grad_layers[layer].
                    # Propagation contributes another adjoint through A_r; it
                    # must not divide by the readout size a second time.
                    previous = sum(
                        group.T @ grad_layers[layer] for group in self.graph.relation_groups
                    ) / len(self.graph.relation_groups)
                    grad_layers[layer - 1] += previous
                gradient = grad_layers[0] + self.l2 * self.initial_embeddings
                self._adam_update(gradient)
                epoch_loss += batch_loss
                batches += 1
            self.embeddings = self.initial_embeddings.copy()
            self.layer_embeddings = self.propagate()
            self.embeddings = sum(self.layer_embeddings) / (self.layers + 1)
            self.loss_history.append(epoch_loss / max(1, batches))
        return self

    def _adam_update(self, gradient: np.ndarray) -> None:
        self._adam_step += 1
        beta1, beta2, epsilon = 0.9, 0.999, 1e-8
        self._adam_m = beta1 * self._adam_m + (1.0 - beta1) * gradient
        self._adam_v = beta2 * self._adam_v + (1.0 - beta2) * gradient * gradient
        correction1 = 1.0 - beta1**self._adam_step
        correction2 = 1.0 - beta2**self._adam_step
        self.initial_embeddings -= self.learning_rate * (
            self._adam_m / correction1
        ) / (np.sqrt(self._adam_v / correction2) + epsilon)

    def _history_items(self, history: Iterable[str] | None) -> list[int]:
        if history is None:
            return []
        item_index = self.graph.item_index
        result = []
        for value in history:
            key = str(value) if str(value).startswith("title:") else f"title:{value}"
            if key in item_index:
                result.append(item_index[key])
        return result

    def user_embedding(self, user_id: str, history: Iterable[str] | None = None) -> np.ndarray:
        """Use a trained user node, or mean propagated history for a new user."""
        user_key = str(user_id) if str(user_id).startswith("user:") else f"user:{user_id}"
        user_index = self.graph.user_index.get(user_key)
        history_items = self._history_items(history)
        if user_index is not None:
            return self.embeddings[user_index]
        if history_items:
            return self.embeddings[history_items].mean(axis=0)
        return np.zeros(self.dimensions, dtype=np.float64)

    def affinity(self, user_id: str, title_ids: Sequence[str], history: Iterable[str] | None = None) -> np.ndarray:
        """Return one real dot-product affinity per requested title."""
        user_vector = self.user_embedding(user_id, history)
        item_index = self.graph.item_index
        vectors = []
        for title_id in title_ids:
            key = str(title_id) if str(title_id).startswith("title:") else f"title:{title_id}"
            index = item_index.get(key)
            if index is None:
                raise KeyError(f"title is not in the trained graph: {title_id}")
            vectors.append(self.embeddings[index])
        if not vectors:
            return np.asarray([], dtype=np.float64)
        return np.asarray(vectors) @ user_vector

    def score(self, user_id: str, title_ids: Sequence[str], history: Iterable[str] | None = None) -> np.ndarray:
        return self.affinity(user_id, title_ids, history)


def train_lightgcn(
    user_ids: Sequence[str],
    item_ids: Sequence[str],
    edges: Iterable[tuple[str, str, str, float]],
    **kwargs,
) -> LightGCN:
    """Convenience entry point used by the offline training CLI and tests."""
    graph = build_graph(user_ids, item_ids, edges)
    return LightGCN(graph, **kwargs).fit()

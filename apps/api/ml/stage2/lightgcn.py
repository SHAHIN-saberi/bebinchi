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

from dataclasses import dataclass, field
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
    _node_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)
    _user_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)
    _item_index: dict[str, int] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._node_index = {node: index for index, node in enumerate(self.node_ids)}
        self._user_index = {node: index for index, node in enumerate(self.user_ids)}
        self._item_index = {node: index for index, node in enumerate(self.item_ids)}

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
    seen_nodes = set(node_ids)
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
        if target_key not in seen_nodes:
            seen_nodes.add(target_key)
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

    def _merged_operator(self) -> sparse.csr_matrix:
        total = self.graph.relation_groups[0].astype(np.float64)
        for group in self.graph.relation_groups[1:]:
            total = total + group
        return (total / len(self.graph.relation_groups)).tocsr()

    def _fit_cuda(self, positives_arr: np.ndarray, positives_by_user: dict[int, set[int]],
                  all_items_arr: np.ndarray, merged: sparse.csr_matrix) -> bool:
        try:
            import torch
        except ImportError:
            return False
        if not torch.cuda.is_available() or self.graph.num_nodes < 1000:
            return False

        device = torch.device("cuda")
        dtype = torch.float32
        coo = merged.tocoo()
        indices = torch.tensor(
            np.vstack((coo.row, coo.col)), dtype=torch.int64, device=device
        )
        values = torch.tensor(coo.data, dtype=dtype, device=device)
        prop_mat = torch.sparse_coo_tensor(
            indices, values, size=merged.shape, device=device
        ).coalesce()

        emb = torch.tensor(self.initial_embeddings, dtype=dtype, device=device, requires_grad=True)
        optimizer = torch.optim.Adam([emb], lr=self.learning_rate)
        num_items = len(all_items_arr)
        item_offset = int(all_items_arr[0]) if num_items and np.array_equal(all_items_arr, np.arange(all_items_arr[0], all_items_arr[0] + num_items)) else None
        full_users = {u for u, s in positives_by_user.items() if len(s) >= num_items}

        self.loss_history = []
        n_pos = len(positives_arr)
        for _epoch in range(self.epochs):
            order = self.rng.permutation(n_pos)
            epoch_loss = 0.0
            batches = 0
            for start in range(0, n_pos, self.batch_size):
                idx = order[start : start + self.batch_size]
                batch_pairs = positives_arr[idx]
                if full_users:
                    keep = np.array([int(u) not in full_users for u in batch_pairs[:, 0]], dtype=bool)
                    batch_pairs = batch_pairs[keep]
                    if len(batch_pairs) == 0:
                        continue
                u_np = batch_pairs[:, 0]
                p_np = batch_pairs[:, 1]
                neg_idx = self.rng.integers(0, num_items, size=len(batch_pairs))
                n_np = all_items_arr[neg_idx] if item_offset is None else (item_offset + neg_idx)
                for row_i in range(len(batch_pairs)):
                    pos_set = positives_by_user[int(u_np[row_i])]
                    while int(n_np[row_i]) in pos_set:
                        cand = int(all_items_arr[int(self.rng.integers(num_items))])
                        n_np[row_i] = cand

                u_t = torch.as_tensor(u_np, dtype=torch.int64, device=device)
                p_t = torch.as_tensor(p_np, dtype=torch.int64, device=device)
                n_t = torch.as_tensor(n_np, dtype=torch.int64, device=device)

                optimizer.zero_grad()
                current = emb
                acc = emb
                for _ in range(self.layers):
                    current = torch.sparse.mm(prop_mat, current)
                    acc = acc + current
                final = acc / float(self.layers + 1)

                uv = final[u_t]
                pv = final[p_t]
                nv = final[n_t]
                diff = (uv * (pv - nv)).sum(dim=1)
                loss = torch.nn.functional.softplus(-diff).sum() + 0.5 * self.l2 * (emb * emb).sum()
                loss.backward()
                optimizer.step()
                epoch_loss += float(torch.nn.functional.softplus(-diff).sum().detach().cpu())
                batches += 1
            self.loss_history.append(epoch_loss / max(1, batches))

        with torch.no_grad():
            self.initial_embeddings = emb.detach().cpu().numpy().astype(np.float64)
            layers_out = [emb.detach()]
            current = emb.detach()
            for _ in range(self.layers):
                current = torch.sparse.mm(prop_mat, current)
                layers_out.append(current)
            self.layer_embeddings = [layer.cpu().numpy().astype(np.float64) for layer in layers_out]
            self.embeddings = (sum(layers_out) / float(self.layers + 1)).cpu().numpy().astype(np.float64)
        return True

    def _fit_cupy(self, positives_arr: np.ndarray, positives_by_user: dict[int, set[int]],
                  all_items_arr: np.ndarray, merged: sparse.csr_matrix) -> bool:
        try:
            import cupy as cp
            from cupyx.scipy import sparse as cpx_sparse
        except ImportError:
            return False
        try:
            if cp.cuda.runtime.getDeviceCount() < 1 or self.graph.num_nodes < 1000:
                return False
        except Exception:
            return False

        prop_gpu = cpx_sparse.csr_matrix(merged.astype(np.float32))
        prop_t_gpu = prop_gpu.T.tocsr()
        emb = cp.asarray(self.initial_embeddings.astype(np.float32))
        m_gpu = cp.zeros_like(emb)
        v_gpu = cp.zeros_like(emb)
        step = 0
        beta1 = cp.float32(0.9)
        beta2 = cp.float32(0.999)
        eps = cp.float32(1e-8)
        lr = cp.float32(self.learning_rate)
        l2 = cp.float32(self.l2)
        readout = cp.float32(1.0 / (self.layers + 1))

        num_items = len(all_items_arr)
        full_users = {u for u, s in positives_by_user.items() if len(s) >= num_items}
        n_pos = len(positives_arr)
        self.loss_history = []

        for _epoch in range(self.epochs):
            order = self.rng.permutation(n_pos)
            epoch_loss = 0.0
            batches = 0
            for start in range(0, n_pos, self.batch_size):
                batch_pairs = positives_arr[order[start : start + self.batch_size]]
                if full_users:
                    keep = np.array([int(u) not in full_users for u in batch_pairs[:, 0]], dtype=bool)
                    batch_pairs = batch_pairs[keep]
                if len(batch_pairs) == 0:
                    continue

                current = emb
                acc = emb
                for _ in range(self.layers):
                    current = prop_gpu @ current
                    acc = acc + current
                final = acc * readout

                u_np = batch_pairs[:, 0]
                p_np = batch_pairs[:, 1]
                n_np = all_items_arr[self.rng.integers(0, num_items, size=len(batch_pairs))]
                for row_i in range(len(batch_pairs)):
                    pos_set = positives_by_user[int(u_np[row_i])]
                    while int(n_np[row_i]) in pos_set:
                        n_np[row_i] = all_items_arr[int(self.rng.integers(num_items))]

                u_g = cp.asarray(u_np, dtype=cp.int64)
                p_g = cp.asarray(p_np, dtype=cp.int64)
                n_g = cp.asarray(n_np, dtype=cp.int64)

                uv = final[u_g]
                pv = final[p_g]
                nv = final[n_g]
                diff = cp.sum(uv * (pv - nv), axis=1)
                batch_loss = float(cp.sum(cp.logaddexp(0.0, -diff)).get())
                clipped = cp.clip(diff, -60.0, 60.0)
                coef = (cp.float32(1.0) / (cp.float32(1.0) + cp.exp(-clipped)) - cp.float32(1.0))[:, None]

                grad_final = cp.zeros_like(final)
                cp.add.at(grad_final, u_g, coef * (pv - nv))
                cp.add.at(grad_final, p_g, coef * uv)
                cp.add.at(grad_final, n_g, -coef * uv)

                adjoint = grad_final * readout
                grad0 = adjoint.copy()
                for _ in range(self.layers):
                    adjoint = prop_t_gpu @ adjoint
                    grad0 += adjoint
                gradient = grad0 + l2 * emb

                step += 1
                m_gpu = beta1 * m_gpu + (cp.float32(1.0) - beta1) * gradient
                v_gpu = beta2 * v_gpu + (cp.float32(1.0) - beta2) * (gradient * gradient)
                m_hat = m_gpu / cp.float32(1.0 - 0.9**step)
                v_hat = v_gpu / cp.float32(1.0 - 0.999**step)
                emb -= lr * m_hat / (cp.sqrt(v_hat) + eps)

                epoch_loss += batch_loss
                batches += 1
            self.loss_history.append(epoch_loss / max(1, batches))

        self.initial_embeddings = cp.asnumpy(emb).astype(np.float64)
        self.layer_embeddings = self.propagate()
        self.embeddings = sum(self.layer_embeddings) / (self.layers + 1)
        return True

    def _fit_cpu_parallel(
        self,
        positives_arr: np.ndarray,
        positives_by_user: dict[int, set[int]],
        all_items_arr: np.ndarray,
        merged: sparse.csr_matrix,
        merged_t: sparse.csr_matrix,
        full_users: set[int],
    ) -> "LightGCN":
        import os
        from concurrent.futures import ThreadPoolExecutor

        n_nodes = self.graph.num_nodes
        workers = min(8, os.cpu_count() or 4)
        chunk = (n_nodes + workers - 1) // workers
        bounds = [(i * chunk, min(n_nodes, (i + 1) * chunk)) for i in range(workers)]
        prop_f = merged.astype(np.float32)
        prop_t = merged_t.astype(np.float32)
        slices_f = [(s, e, prop_f[s:e]) for s, e in bounds if s < e]
        slices_t = [(s, e, prop_t[s:e]) for s, e in bounds if s < e]

        emb = self.initial_embeddings.astype(np.float32, copy=True)
        m_arr = np.zeros_like(emb)
        v_arr = np.zeros_like(emb)
        step = 0
        beta1 = np.float32(0.9)
        beta2 = np.float32(0.999)
        one_minus_b1 = np.float32(0.1)
        one_minus_b2 = np.float32(0.001)
        eps = np.float32(1e-8)
        lr = np.float32(self.learning_rate)
        l2 = np.float32(self.l2)
        readout = np.float32(1.0 / (self.layers + 1))

        num_items = len(all_items_arr)
        n_pos = len(positives_arr)
        self.loss_history = []

        def spmm(slices, src: np.ndarray, dst: np.ndarray, pool: ThreadPoolExecutor) -> None:
            def _run(item):
                s, e, mat = item
                np.copyto(dst[s:e], mat @ src)
            list(pool.map(_run, slices))

        buf_layers = [np.empty_like(emb) for _ in range(max(1, self.layers))]
        buf_adj = np.empty_like(emb)
        eff_batch = max(self.batch_size, 32768) if n_pos > 100_000 else self.batch_size
        eff_lr = np.float32(self.learning_rate * (5.0 if eff_batch > self.batch_size else 1.0))
        with ThreadPoolExecutor(max_workers=len(slices_f)) as pool:
            for _epoch in range(self.epochs):
                order = self.rng.permutation(n_pos)
                epoch_loss = 0.0
                batches = 0
                for start in range(0, n_pos, eff_batch):
                    batch_pairs = positives_arr[order[start : start + eff_batch]]
                    if full_users:
                        keep = np.array([int(u) not in full_users for u in batch_pairs[:, 0]], dtype=bool)
                        batch_pairs = batch_pairs[keep]
                    if len(batch_pairs) == 0:
                        continue

                    final = emb * readout
                    current = emb
                    for layer_idx in range(self.layers):
                        nxt = buf_layers[layer_idx]
                        spmm(slices_f, current, nxt, pool)
                        final += nxt * readout
                        current = nxt

                    u_idx = batch_pairs[:, 0]
                    p_idx = batch_pairs[:, 1]
                    n_idx = all_items_arr[self.rng.integers(0, num_items, size=len(batch_pairs))]
                    for row_i in range(len(batch_pairs)):
                        pos_set = positives_by_user[int(u_idx[row_i])]
                        while int(n_idx[row_i]) in pos_set:
                            n_idx[row_i] = all_items_arr[int(self.rng.integers(num_items))]

                    uv = final[u_idx]
                    pv = final[p_idx]
                    nv = final[n_idx]
                    diff = np.sum(uv * (pv - nv), axis=1)
                    batch_loss = float(np.sum(np.logaddexp(0.0, -diff)))
                    coef = (1.0 / (1.0 + np.exp(-np.clip(diff, -60.0, 60.0))) - 1.0).astype(np.float32)[:, None]

                    grad_final = np.zeros_like(final)
                    np.add.at(grad_final, u_idx, coef * (pv - nv))
                    np.add.at(grad_final, p_idx, coef * uv)
                    np.add.at(grad_final, n_idx, -coef * uv)

                    adjoint = grad_final * readout
                    grad0 = adjoint.copy()
                    for _ in range(self.layers):
                        spmm(slices_t, adjoint, buf_adj, pool)
                        grad0 += buf_adj
                        adjoint, buf_adj = buf_adj, adjoint
                    # Apply L2 regularization ONLY to batch-active nodes; decaying
                    # all idle nodes inside Adam crushes unseen embeddings toward zero.
                    np.add.at(grad0, u_idx, l2 * emb[u_idx])
                    np.add.at(grad0, p_idx, l2 * emb[p_idx])
                    np.add.at(grad0, n_idx, l2 * emb[n_idx])

                    step += 1
                    m_arr *= beta1
                    m_arr += one_minus_b1 * grad0
                    v_arr *= beta2
                    v_arr += one_minus_b2 * (grad0 * grad0)
                    step_lr = np.float32(eff_lr * (np.sqrt(1.0 - 0.999**step) / (1.0 - 0.9**step)))
                    emb -= step_lr * m_arr / (np.sqrt(v_arr) + eps)

                    epoch_loss += batch_loss
                    batches += 1
                self.loss_history.append(epoch_loss / max(1, batches))

        self.initial_embeddings = emb.astype(np.float64)
        self.layer_embeddings = self.propagate()
        self.embeddings = sum(self.layer_embeddings) * (1.0 / (self.layers + 1))
        return self

    def fit(self) -> "LightGCN":
        """Fit BPR with one sampled negative per positive and Adam updates."""
        positives = list(self.graph.positive_interactions)
        if not positives:
            self.layer_embeddings = self.propagate()
            self.embeddings = sum(self.layer_embeddings) / (self.layers + 1)
            self.loss_history = [0.0]
            return self
        positives_by_user = self._positive_items_by_user()
        all_items_arr = np.array(
            [self.graph.node_index[item] for item in self.graph.item_ids],
            dtype=np.int64,
        )
        num_items = len(all_items_arr)
        if num_items == 0:
            self.layer_embeddings = self.propagate()
            self.embeddings = sum(self.layer_embeddings) / (self.layers + 1)
            self.loss_history = [0.0]
            return self
        positives_arr = np.asarray(positives, dtype=np.int64)
        merged = self._merged_operator()

        if self._fit_cuda(positives_arr, positives_by_user, all_items_arr, merged):
            return self
        if self._fit_cupy(positives_arr, positives_by_user, all_items_arr, merged):
            return self

        merged_t = merged.T.tocsr()
        full_users = {u for u, s in positives_by_user.items() if len(s) >= num_items}
        if self.graph.num_nodes >= 1000:
            return self._fit_cpu_parallel(
                positives_arr, positives_by_user, all_items_arr, merged, merged_t, full_users
            )
        readout = 1.0 / (self.layers + 1)
        for _epoch in range(self.epochs):
            order = self.rng.permutation(len(positives_arr))
            epoch_loss = 0.0
            batches = 0
            for start in range(0, len(order), self.batch_size):
                batch_pairs = positives_arr[order[start : start + self.batch_size]]
                if full_users:
                    keep = np.array([int(u) not in full_users for u in batch_pairs[:, 0]], dtype=bool)
                    batch_pairs = batch_pairs[keep]
                if len(batch_pairs) == 0:
                    continue

                current = self.initial_embeddings
                layer_values = [current]
                for _ in range(self.layers):
                    current = merged @ current
                    layer_values.append(current)
                final = sum(layer_values) * readout

                u_idx = batch_pairs[:, 0]
                p_idx = batch_pairs[:, 1]
                n_idx = all_items_arr[self.rng.integers(0, num_items, size=len(batch_pairs))]
                for row_i in range(len(batch_pairs)):
                    pos_set = positives_by_user[int(u_idx[row_i])]
                    while int(n_idx[row_i]) in pos_set:
                        n_idx[row_i] = all_items_arr[int(self.rng.integers(num_items))]

                uv = final[u_idx]
                pv = final[p_idx]
                nv = final[n_idx]
                diff = np.sum(uv * (pv - nv), axis=1)
                batch_loss = float(np.sum(np.logaddexp(0.0, -diff)))
                coef = (_sigmoid(diff) - 1.0)[:, None]

                grad_final = np.zeros_like(final)
                np.add.at(grad_final, u_idx, coef * (pv - nv))
                np.add.at(grad_final, p_idx, coef * uv)
                np.add.at(grad_final, n_idx, -coef * uv)

                adjoint = grad_final * readout
                grad0 = adjoint.copy()
                for _ in range(self.layers):
                    adjoint = merged_t @ adjoint
                    grad0 += adjoint
                np.add.at(grad0, u_idx, self.l2 * self.initial_embeddings[u_idx])
                np.add.at(grad0, p_idx, self.l2 * self.initial_embeddings[p_idx])
                np.add.at(grad0, n_idx, self.l2 * self.initial_embeddings[n_idx])
                self._adam_update(grad0)
                epoch_loss += batch_loss
                batches += 1
            self.layer_embeddings = self.propagate()
            self.embeddings = sum(self.layer_embeddings) * readout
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
        node_index = self.graph.node_index
        result = []
        for value in history:
            key = str(value) if str(value).startswith("title:") else f"title:{value}"
            if key in node_index:
                result.append(node_index[key])
        return result

    def user_embedding(self, user_id: str, history: Iterable[str] | None = None) -> np.ndarray:
        """Use a trained user node, or mean propagated history for a new user."""
        user_key = str(user_id) if str(user_id).startswith("user:") else f"user:{user_id}"
        user_index = self.graph.node_index.get(user_key)
        history_items = self._history_items(history)
        if user_index is not None:
            return self.embeddings[user_index]
        if history_items:
            return self.embeddings[history_items].mean(axis=0)
        return np.zeros(self.dimensions, dtype=np.float64)

    def affinity(self, user_id: str, title_ids: Sequence[str], history: Iterable[str] | None = None) -> np.ndarray:
        """Return one real dot-product affinity per requested title."""
        if not title_ids:
            return np.asarray([], dtype=np.float64)
        user_vector = self.user_embedding(user_id, history)
        node_index = self.graph.node_index
        indices = np.empty(len(title_ids), dtype=np.int64)
        for pos, title_id in enumerate(title_ids):
            key = title_id if isinstance(title_id, str) and title_id.startswith("title:") else f"title:{title_id}"
            index = node_index.get(key)
            if index is None:
                raise KeyError(f"title is not in the trained graph: {title_id}")
            indices[pos] = index
        return self.embeddings[indices] @ user_vector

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

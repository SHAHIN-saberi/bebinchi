"""Inference facade used by the recommendations app (§16.12).

The API must never import LightFM or a graph model *at module import time*:
a deployment without artefacts has to serve the catalogue, comments, and
account routes normally and degrade only the recommendation endpoint to 503.
So this module defines the contract and loads the real implementation lazily
from `models/` (git-ignored artefacts plus a registry JSON).

Contract:

* `stage1_pool(user_id, exclude_ids, limit)` → ordered candidates with
  `title_id`, `stage1_score`, `rank`, `genre_keys`, `mood_keys`, `age_band`;
* `rerank(user_id, candidates)` → the same candidates with `probability`;
* `has_stage2` says whether the cascade can run at all;
* `model_version` is written into every snapshot so a served list can be
  traced back to the artefact that produced it.

When no artefact exists, `load_engine()` raises `FileNotFoundError` and the
service turns that into the approved 503 with its Persian message.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

logger = logging.getLogger("bbchi")

MODELS_DIR = Path(settings.BASE_DIR) / "models"
REGISTRY_NAME = "registry.json"


@dataclass(slots=True)
class Candidate:
    title_id: str
    stage1_score: float
    rank: int
    genre_keys: list[str]
    mood_keys: list[str]
    age_band: str | None
    # ``None`` means that no graph model supplied a genuine affinity.  It is
    # deliberately not zero: zero is a possible dot product, but also a
    # placeholder that would silently turn a missing Stage-2 model into a
    # apparently valid cascade feature.
    gcn_affinity: float | None = None
    probability: float | None = None
    # Stage-2 mood values are the centres of the same buckets used by the
    # Stage-1 feature strings.  Missing/unassessed intensities are omitted,
    # never replaced with an invented neutral value.
    moods: dict[str, int] = field(default_factory=dict)
    # Parallel retrieval adds a second raw score/rank stream.  The original
    # ``stage1_score`` and ``rank`` fields remain populated for web and legacy
    # callers; the explicit fields prevent LightFM and LightGCN values from
    # being confused with one another.
    gcn_score: float | None = None
    ml_score: float | None = None
    rank_gcn: int | None = None
    rank_ml: int | None = None
    gcn_rank: int | None = None
    ml_rank: int | None = None
    gcn_score_norm: float | None = None
    ml_score_norm: float | None = None
    # Internal content fields used by the ten-feature ranker, MMR and the
    # two-hop explanation reader.  They are not additional HTTP response
    # fields and never alter the approved wire shape.
    release_year: int | None = None
    content_type: str | None = None
    creator_ids: tuple[str, ...] = ()
    series_ids: tuple[str, ...] = ()
    interaction_count: int = 0
    reason_codes: list[str] | None = None


class Engine:
    """Thin wrapper over the trained artefacts; no training code runs here."""

    def __init__(self, registry: dict):
        self.registry = registry
        self.model_version: str = registry["model_version"]
        self.has_stage2: bool = bool(registry.get("stage2"))

    def stage1_pool(self, user_id: str, exclude_ids: set[str],
                    limit: int) -> list[Candidate]:
        raise NotImplementedError

    def rerank(self, user_id: str, candidates: list[Candidate]) -> list[Candidate]:
        raise NotImplementedError


def registry_path() -> Path:
    return MODELS_DIR / REGISTRY_NAME


def load_engine() -> Engine:
    """Load the registered bundle, or raise `FileNotFoundError`.

    The registry is deliberately a small JSON file with an explicit
    `model_version`, so an operator can tell from one `cat` which models are
    live and when they were trained.
    """
    path = registry_path()
    if not path.is_file():
        raise FileNotFoundError(path)
    registry = json.loads(path.read_text(encoding="utf-8"))
    if not registry.get("model_version"):
        raise FileNotFoundError(path)

    from .runtime import TrainedEngine

    return TrainedEngine(registry)

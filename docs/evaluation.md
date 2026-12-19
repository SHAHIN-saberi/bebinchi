# Offline evaluation

**Status: NOT RUN for the production catalogue.** No production interaction snapshot and trained artefacts were supplied in this workspace, so this file intentionally contains no invented metrics.

`scripts/evaluate.py` generates this report from an interactions CSV and catalogue JSON. It implements a global chronological split, Popularity, Content-only LightFM, LightFM, heterogeneous LightGCN, and Cascade configurations; Recall@10/NDCG@10, Recall@20/NDCG@20, catalogue coverage, paired bootstrap (1,000 resamples), and three seeds.

Run when the approved local data is available:

```bash
python scripts/evaluate.py \
  --interactions data/derived/train_<snapshot>.csv \
  --catalogue data/derived/catalogue.json \
  --output docs/evaluation.md \
  --grid
```

The interaction CSV must contain `user_id,title_id,weight,ts_utc,source`; only `first_party`, `movielens` (including the `ml25m` alias), and `anime` sources are accepted. TMDB and IMDb metadata are not training sources. A missing optional model is reported as `unavailable`, never assigned a fabricated score. The generated report records split boundaries, per-model metrics, paired-bootstrap intervals, seeds, and an input environment hash. Cuts are made only between distinct UTC timestamps, so events at T1/T2 cannot leak into the preceding window. `--grid` runs the approved LightFM 3×3 validation grid and LightGCN 3×3 ablation on validation data, then uses the selected settings for the train+validation retrain; without it the report explicitly says `not_run`.

Synthetic-graph unit tests validate the harness mechanics; they are not production evaluation results.

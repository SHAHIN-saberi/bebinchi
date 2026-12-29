# Data provenance and use gates

## MovieLens status (reviewed 2026-12-26)

The official ML-25M README describes research use subject to attribution, no
endorsement, no commercial/revenue-bearing use without permission, and **no
redistribution without separate permission**. The official GroupLens dataset
page also says public redistribution is generally not permitted. Source:
<https://files.grouplens.org/datasets/movielens/ml-25m-README.html> and
<https://grouplens.org/datasets/movielens/25m/>.

The `ml-latest-small` README permits redistribution only under the same license
conditions, but explicitly labels that dataset a development dataset that is
not appropriate for shared research results. It is not a substitute for an
approved ML-25M benchmark input.

This repository does not contain an official ML-25M ZIP/checksum, a rights
approval for the intended use, or a reviewed catalogue-to-MovieLens crosswalk.
The temporary mirror under `/tmp/bebinchi-movielens` and files derived from it
are diagnostic only. They are not approved training data, are not evidence for
model selection, and must not be used in a thesis or public evaluation report.

## Required before a real validation run

1. The user and supervisor approve the dataset version, intended research use,
   attribution, and any redistribution/derivative-artifact handling.
2. Download the official dataset and verify its published checksum; record the
   source URL, retrieval time, version, and checksum in the run manifest.
3. Review every `movielens` alias used by the converter. An exact ID string or
   `match_method: exact_id` alone is not a reviewer decision. Record the
   canonical title ID, source ID, match evidence, reviewer, and review date.
   Ambiguous aliases must remain excluded.
4. Keep raw source ratings and derived weights separate. Regenerate the derived
   CSV with the linear C-153/project mapping; do not reuse old ±1 files.
5. Include the Harper and Konstan (2015) citation in resulting publications and
   do not imply GroupLens or University of Minnesota endorsement.

Until those gates are complete, `scripts/validate_candidates.py` may be used
only with synthetic data or an explicitly labelled local diagnostic. Its
`test_final_evaluated: false` flag must remain true; it is not a final model
comparison.

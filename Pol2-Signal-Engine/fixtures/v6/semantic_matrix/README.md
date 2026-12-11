# WP9 active-atom semantic matrix

`active_atoms_v1.yaml` is a frozen semantic acceptance fixture for the 35
active v6 atoms. It is separate from `feature_fixtures/`:

- row fixtures prove that one expression can be satisfied by its generated
  minimal fact list;
- semantic cases store a complete explicit fact state, a scenario class, and a
  gold outcome;
- tests never derive expected outcomes from the decision table or from the
  existing row fixtures;
- timestamps live only in provenance metadata and are excluded from semantic
  fingerprints and assertions.

The matrix contains three cases per atom: primary semantics, a counterexample
or conservative counterexample conflict, and missing evidence. The matrix is
an engineering-reviewed draft. Domain-owner review remains pending and is a
release gate.

The YAML is the authored semantic source. The helper validates active-atom
coverage and refreshes fingerprints after an intentional edit. It never reads
decision rows or row fixtures to invent cases.

Validate or refresh fingerprints after review:

```text
.venv/bin/python scripts/build_wp9_semantic_matrix.py --check
.venv/bin/python scripts/build_wp9_semantic_matrix.py --write
```

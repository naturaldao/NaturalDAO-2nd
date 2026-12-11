# G2A-04R Projection Runtime Report

## Status

Revision complete and passing. The earlier G2A-04 candidate was held in REVISE
until all evidence, time, fingerprint, policy and payload probes passed. The
runtime remains at G2A and its artifact acceptance gate remains G2B. G3 feature
manifests and policy were not started.

## Revision Findings Closed

- Source-object, evidence-index and field-evidence references are all checked.
- Source known time and evidence known time must be no later than
  `evidence_cutoff`.
- `source_known_at` uses the rule only after passing the cutoff gate and cannot
  replace the cutoff with a later timestamp.
- Required time failures produce unknown with no fact. Optional time failures
  produce partial and retain the required fact.
- `max_required_known_at`, `max_all_known_at` and `source_known_at` now use the
  correct source subsets.
- Fact fingerprints include `view_status` and confidence, sort source refs and
  are invariant to source-array ordering.
- `proof_inclusion=required` forces complete facts to contain evidence.
- `fingerprint_inclusion=none` excludes fact fingerprints from the container
  fingerprint while preserving deterministic source refs.
- Missing required, future/unknown and conflict review triggers are propagated
  through `unknown_refs` and status rollup.
- Unsupported `priority`, `explicit_custom` and unimplemented policy paths are
  rejected during registry validation/load.
- Duplicate fact-selector aliases are rejected before projection.
- `all_required_non_null` consumes only required, present values.
- Wildcard source-ref grouping uses `(owner_type, owner_id)` to avoid cross-type
  ID collisions.
- Full view payload objects are validated against the domain payload schema with
  `additionalProperties=false`, rather than validating one field in isolation.

## Runtime Output

The canonical snapshot produces all nine views. With canonical evidence wired to
the source segments and contexts, all nine seed views are `complete`:

| View | Payload |
|---|---|
| relationships | segment/context participant refs |
| harm_rights | source segment refs |
| influences | frame and assertion values |
| governance | decision request ID |
| ai_roles | mention kinds |
| productions | document context |
| ecologies | source refs |
| repairs | segment/context refs |
| positive_connections | non-null source count |

## Tests

The runtime probes cover:

- all nine views and seed values;
- required and optional missing;
- first-non-null conflict;
- source identity failure and invalid aliases;
- empty-facts trigger false/true;
- wildcard multi-owner refs and owner-type collision;
- future and missing source/evidence/field-evidence;
- source-known cutoff override attempts;
- optional future retaining a required fact;
- complete/partial fingerprint divergence;
- source array reorder stability;
- proof and fingerprint inclusion;
- unsupported policy rejection;
- deterministic fact/container IDs and deep immutability;
- absence of feature-outcome dependencies.

## Verification

```text
.venv/bin/python -m pytest tests/test_v6_projection_runtime.py -q -o console_output_style=count
13/13 passed

.venv/bin/python -m pytest tests/test_v6_projection_runtime.py tests/test_v6_fact_dictionary.py tests/test_v6_observation_schema.py tests/test_v6_projection_registry.py tests/test_v6_segmentation_windows.py tests/test_v6_segmentation_runtime.py tests/test_v6_segmentation.py tests/test_v6_contracts.py -q -o console_output_style=count
230/230 passed

.venv/bin/python -m pytest tests/test_fact_event_blind_inputs.py tests/test_input_workflow.py tests/test_runtime_assets.py tests/test_wheel_assets.py -q -o console_output_style=count
21/21 passed
```

Combined v6 plus regression: 251 passed.

JSON Schema Draft 2020-12, `py_compile`, `uv lock --check`, `git diff --check`
and whitespace checks pass. No external model was called.

# G3B Three-Slice Closure Report

## Status

`PASS` for the three-slice typed selector and observation closure. The rule
engine, decision-row execution, fixtures and end-to-end feature evaluation were
not started.

## Typed Semantics Closed

### HONESTY

- `InformationWithheldLink` binds claim, withheld proposition, known-at and
  evidence refs.
- Claim identity proposition refs, identity claim refs and verification evidence
  refs are program-generated final fields.
- Draft models cannot author these conclusions.
- Influence view exposes withheld, identity and verification refs through real
  projection rules.

### HARM_OCCURRED

- Outcome carries baseline evidence refs for delayed or longitudinal harm.
- Program-generated causal binding accepts only event/outcome endpoints and
  preserves edge identity, from-ref, to-ref, causal basis and strength.
- Harm-rights view projects baseline refs plus causal edge/from/to refs.

### VIOLENT_HARM

- Typed DefenseContext contains threat events, protective intent claims,
  response events, necessity and proportionality evidence, and external
  standard refs.
- Harm-rights view projects all defense fields.
- Defense status derivation remains G5 work.

## Dictionary and Projection

- Fact Dictionary: 543 entries after G5 helper-derived registration.
- Fact Dictionary digest:
  `e749d89dfce696ac8be80455215a7b838dd4cc271afff0fc39e3c8580c6a4d6a`.
- Projection Registry digest:
  `0e03a27be62567e1a525d753b081b9ef8f36789c70f15b1ce4ec7b92c2b3b3d9`.
- Projection rules increased from 9 seed rules to 29.
- Shared fact selectors point to observation/segmentation schemas.
- Domain-view facts map to real projection field rules and their schema
  sources.

## Feature Contracts

- FeatureInputContract total: 63 canonical fact refs.
- HONESTY: 23, HARM_OCCURRED: 24, VIOLENT_HARM: 16.
- Decision rows remain exactly 18/9/8.
- No feature-outcome fact is used as input. HARM_OCCURRED remains a declared
  same-event dependency of VIOLENT_HARM.

## Bidirectional Closure

- Forward: manifest fact -> Fact Dictionary entry -> shared schema or domain
  view projection rule -> observation source selector.
- Reverse: every enabled projection rule has either a feature consumer or an
  explicit infrastructure consumer.
- Closure result: `ok=true`, `issues=0`, consumed facts 57, projection rules 29.
- Dangling invented domain view fields and orphan projection fields fail.

## Evidence/Review Behavior

- pass1/pass2 drafts do not expose typed conclusion fields. Their shared
  observations feed the program-only `FeatureSemanticsBundle`, registered as
  `feature_semantics_bundle.schema.json`. `ObservationNormalizationContext`
  embeds this bundle and the normalizer applies it before returning the final
  snapshot, so the tested path is pass -> snapshot -> projection.
- Missing evidence refs fail program generation.
- Evidence or withheld facts later than the evidence cutoff fail.
- A defense context with missing proportionality evidence projects
  `harm_rights=unknown` with review and no default-ready facts.
- An event with no defense context projects `harm_rights=unknown`.
- One claim with complete honesty semantics cannot mask another claim with no
  semantics. One complete harm event cannot mask another event with no defense.
- Future identity/withheld targets, defense event refs and causal bindings fail
  the owner known-at gate.
- Wrong causal ref kinds and duplicate causal edge IDs fail closed.
- Projection preserves withheld claim refs, defense context/event IDs and causal
  edge/from/to bindings, and the three contracts consume those binding facts.
- Program semantics are deterministic and return a deep-frozen snapshot copied
  from the source snapshot.

## Verification

```text
.venv/bin/python -m pytest tests/test_v6_feature_semantics.py -q -o console_output_style=count
6/6 passed

.venv/bin/python -m pytest tests/test_v6_feature_semantics.py tests/test_v6_feature_manifests.py tests/test_v6_projection_runtime.py tests/test_v6_fact_dictionary.py tests/test_v6_observation_schema.py tests/test_v6_projection_registry.py tests/test_v6_segmentation_windows.py tests/test_v6_segmentation_runtime.py tests/test_v6_segmentation.py tests/test_v6_contracts.py -q -o console_output_style=count
248/248 passed

.venv/bin/python -m pytest tests/test_fact_event_blind_inputs.py tests/test_input_workflow.py tests/test_runtime_assets.py tests/test_wheel_assets.py -q -o console_output_style=count
21/21 passed
```

Combined v6 plus regression: 269 passed. No external model was called.

## Remaining Work

- G5 executable row/rule evaluation and proof.
- G5 defense-exception status derivation.
- Fixture binding and table coverage.
- Exact quote verification for the principle ledger.

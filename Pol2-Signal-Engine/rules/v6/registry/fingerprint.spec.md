# PoL2 v6 Fingerprint Specification

**Contract:** `pol2-v6-fingerprint-v1`  
**Hash:** SHA-256 over UTF-8 bytes  
**Status:** frozen for G0

## 1. Canonical JSON

- JSON must use UTF-8.
- Object keys are sorted lexicographically by Unicode code point.
- JSON separators are comma and colon without extra whitespace.
- Strings are emitted with `ensure_ascii=false`.
- Text payloads are normalized to Unicode NFC before hashing unless the field is explicitly a raw source field.
- Nulls are retained. Missing keys are not silently converted to null.
- Sets of references are sorted by canonical key before hashing.
- Arrays with semantic order, including segment order and chronological event order, preserve their order.
- Arrays used as sets must be normalized by the producing schema before fingerprint calculation.
- `created_at`, model latency, retry count, display order, transport headers and random trace IDs are excluded unless the contract explicitly includes them.
- NaN and positive/negative Infinity are forbidden.
- Floating point and Decimal values are encoded as `{"$number": "<normalized decimal>"}` before canonical JSON serialization. Integral values omit `.0`, trailing decimal zeros are removed, negative zero becomes `"0"`, and scientific notation is expanded to fixed decimal form.
- `$number` is a reserved hash-normalization marker. Business payloads must not use that key in objects supplied to the fingerprint hasher.

Reference implementation behavior must match `canonical_json` in `src/pol2_ir/io.py` for key ordering and compact separators, with NFC applied before serialization where applicable.

G0 implementation exposes `canonical_hash(payload)` for NFC-normalized object hashing, and `raw_source_hash(text)` / `raw_span_hash(text)` for byte-exact source evidence. Raw source hashing is the only normalization opt-out.

Example normalization:

```text
{"x": 1.25, "values": [1e-7, -0.0, 2.0]}
=>
{"x": {"$number": "1.25"},
 "values": [{"$number": "0.0000001"}, {"$number": "0"}, {"$number": "2"}]}
```

## 2. Raw source hash

```text
source_sha256 = sha256(raw_source_text.encode("utf-8"))
```

Raw source hashes do not normalize or trim the original document. Offset semantics are Unicode codepoint half-open intervals `[start, end)`.

```text
span_sha256 = sha256(raw_source_text[start:end].encode("utf-8"))
```

Byte offsets, when present, are additional metadata and cannot replace codepoint offsets.

## 3. Segment and segmentation fingerprints

```text
segment_fingerprint = sha256(canonical_json({
  contract_version,
  document_id,
  start,
  end,
  span_sha256,
  block_kind,
  discourse_roles,
  context_id,
  utterance_ids,
  evidence_refs
}))
```

```text
segmentation_fingerprint = sha256(canonical_json({
  contract_version,
  source_sha256,
  decision_request_id,
  decision_time,
  evidence_cutoff,
  schema_version,
  prompt_version,
  prompt_sha256,
  model_profile,
  ordered_segments,
  ordered_contexts,
  ordered_utterances,
  ordered_discourse_relations,
  coverage,
  review_flags,
  excluded_future_refs
}))
```

The model's raw response and `created_at` are not part of `segmentation_fingerprint`. They remain separately auditable in provenance.

## 4. Object and canonical ID rules

Canonical IDs use a stable content preimage. A recommended format is:

```text
<object-prefix>-<first 24 hex chars of sha256(canonical payload)>
```

The full hash must be retained in object metadata. Prefix collision triggers `E_CID_COLLISION`.

Shared preimage inputs:

- object type and schema version
- case ID and document or document-set ID where applicable
- canonical business fields
- canonical source object references
- effective interval
- registry digest and relevant rule version

Excluded preimage inputs:

- random UUID
- creation wall-clock time
- model latency
- retry attempt number
- UI or array insertion order that does not carry semantics

## 5. Event and outcome fingerprints

```text
event_fingerprint = sha256(canonical_json({
  event_kind, action_term, participants,
  object_refs, resource_refs, event_time,
  frame, occurrence_assertion,
  primary_segment_ref, supporting_segment_refs,
  schema_version
}))

outcome_fingerprint = sha256(canonical_json({
  source_event_id, affected, effect_direction,
  effect_dimensions, realized_status, effective_interval,
  schema_version
}))
```

Participant and evidence collections are canonicalized as semantically ordered or set collections according to their schema declaration.

## 6. View projection fingerprint

```text
projection_fingerprint = sha256(canonical_json({
  projection_rule_version,
  source_object_ids,
  generated_fact_ids,
  view_status,
  facts_payload,
  unknown_refs,
  evidence_refs,
  field_evidence,
  confidence
}))
```

The fingerprint covers the complete container status. It is recomputed after decision-time projection.

## 7. Scope evidence manifest fingerprint

```text
manifest_fingerprint = sha256(canonical_json({
  observation_snapshot_id,
  segmentation_id,
  feature_id,
  evaluation_scope_kind,
  evaluation_scope_id,
  ordered_fact_refs,
  discourse_relation_refs,
  evidence_refs,
  runtime_coverage,
  decision_time,
  evidence_cutoff,
  excluded_future_refs,
  versions
}))
```

## 8. Fact graph fingerprint

```text
fact_graph_fingerprint = sha256(canonical_json({
  schema_version,
  decision_time,
  evidence_cutoff,
  ordered_fact_refs,
  evidence_index_hashes,
  registry_digests,
  segmentation_fingerprint,
  projection_fingerprints
}))
```

`ordered_fact_refs` is sorted by typed namespace, object reference and schema version. Duplicate refs collapse before ordering.

## 9. Feature support, outcome and proof fingerprints

```text
support_fingerprint = sha256(canonical_json({
  eval_id, feature_id, evaluation_scope_kind,
  evaluation_scope_id, decision_table_id,
  decision_table_version, support_state, row_id,
  rule_group_id, rule_version, fact_refs, evidence_ids
}))

scope_outcome_fingerprint = sha256(canonical_json({
  eval_id, feature_id, evaluation_scope_kind,
  evaluation_scope_id, table_outcome, feature_state,
  review_required, conflict_code, row_ids,
  runtime_coverage
}))

case_proof_fingerprint = sha256(canonical_json({
  eval_id, case_id, feature_id, scope_proof_ids,
  aggregation_mode, feature_state, review_required,
  runtime_coverage, decision_time, evidence_cutoff,
  observation_snapshot_id, segmentation_id,
  excluded_future_refs
}))
```

## 10. Replay invariant

Given the same contract, source, decision context, registry snapshots and rule bundle, all fingerprints must be identical. If any input is version-mismatched or not canonicalizable, emit `E_FINGERPRINT_REPLAY_MISMATCH` or the applicable typed error and fail closed.

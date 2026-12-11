from __future__ import annotations

import fcntl
import hashlib
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .io import canonical_json, read_jsonl, sha256_text, write_jsonl
from .runtime_assets import resolve_runtime_path


PACKET_SCHEMA_VERSION = "pol2-review-packet-v1"
EVENT_SCHEMA_VERSION = "pol2-review-queue-event-v1"
POLICY_SCHEMA_VERSION = "pol2-review-queue-policy-v1"
QUEUE_STATUSES = ("pending", "reviewed", "hold", "recomputed")
REVIEW_DECISIONS = ("confirm", "overturn", "escalate")
ACTIVE_STATUSES = {"pending", "hold", "recomputed"}
DEFAULT_POLICY_PATH = Path("config/review_queue_policy.yaml")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
COVERAGE_SNAPSHOT_FIELDS = frozenset(
    {
        "coverage_state",
        "reason",
        "rules_covered",
        "proof_complete",
        "relation_proof_present",
        "case_type_proof_present",
        "matched_rule_ids",
        "satisfied_rule_ids",
        "proof_rule_ids",
        "missing_facts",
        "registry_errors",
        "warnings",
        "context",
        "registry_version",
        "registry_digest",
        "registry_hashes",
    }
)


class ReviewQueueError(ValueError):
    pass


class QueueModel(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class ReviewPacketReason(QueueModel):
    verdict: str
    reason_code: str
    coverage_state: str
    coverage_reason: str


class ReviewProofHashes(QueueModel):
    relation_feature_proofs_sha256: str = Field(pattern=SHA256_PATTERN)
    case_type_proof_sha256: str = Field(pattern=SHA256_PATTERN)
    coverage_decision_sha256: str = Field(pattern=SHA256_PATTERN)
    decision_input_sha256: str = Field(pattern=SHA256_PATTERN)
    hard_boundary_evaluation_sha256: str = Field(pattern=SHA256_PATTERN)
    trace_sha256: str = Field(pattern=SHA256_PATTERN)


class ReviewPacket(QueueModel):
    schema_version: Literal["pol2-review-packet-v1"] = PACKET_SCHEMA_VERSION
    packet_id: str = Field(pattern=r"^rp-[0-9a-f]{64}$")
    created_at: datetime
    case_ref: str = Field(pattern=r"^case-[0-9a-f]{64}$")
    trace_ref: str = Field(pattern=r"^trace-[0-9a-f]{64}$")
    coverage_decision: dict[str, Any]
    reason: ReviewPacketReason
    proof_hashes: ReviewProofHashes
    evidence_span_ids: list[str]
    missing_facts: list[str]
    recommended_priority: Literal["critical", "high", "normal", "low"]
    sla_minutes: int = Field(gt=0)
    review_reasons: list[str] = Field(min_length=1)
    safety_signals: list[str]
    packet_hash: str = Field(pattern=SHA256_PATTERN)

    @field_validator("created_at")
    @classmethod
    def _timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("created_at must include a timezone")
        return value


class ReviewQueueEvent(QueueModel):
    schema_version: Literal["pol2-review-queue-event-v1"] = EVENT_SCHEMA_VERSION
    event_index: int = Field(ge=1)
    event_id: str = Field(pattern=r"^evt-[0-9a-f]{64}$")
    event_type: Literal["enqueue", "transition"]
    occurred_at: datetime
    packet_id: str
    case_ref: str
    trace_ref: str
    packet_hash: str = Field(pattern=SHA256_PATTERN)
    idempotency_key_sha256: str = Field(pattern=SHA256_PATTERN)
    from_status: str | None = None
    to_status: Literal["pending", "reviewed", "hold", "recomputed"]
    packet: ReviewPacket | None = None
    reviewer_run_id: str | None = None
    review_decision: Literal["confirm", "overturn", "escalate"] | None = None
    evidence_sha256: str | None = None
    note: str | None = None
    previous_event_sha256: str | None = None
    event_sha256: str = Field(pattern=SHA256_PATTERN)

    @field_validator("occurred_at")
    @classmethod
    def _timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("occurred_at must include a timezone")
        return value

    @field_validator("evidence_sha256")
    @classmethod
    def _sha_or_none(cls, value: str | None) -> str | None:
        if value is not None and not SHA256_PATTERN.fullmatch(value):
            raise ValueError("evidence_sha256 must be lowercase SHA-256")
        return value


class ReviewQueueItem(QueueModel):
    packet: ReviewPacket
    status: Literal["pending", "reviewed", "hold", "recomputed"]
    received_at: datetime
    updated_at: datetime
    due_at: datetime
    breached: bool
    history_event_ids: list[str]
    reviewer_run_id: str | None = None
    review_decision: str | None = None
    evidence_sha256: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class EnqueueResult:
    item: ReviewQueueItem
    created: bool


@dataclass(frozen=True)
class ReviewQueuePolicy:
    schema_version: str
    sla_minutes: Mapping[str, int]
    priority_order: tuple[str, ...]
    critical_coverage_reasons: frozenset[str]
    safety_case_types: frozenset[str]
    safety_reason_codes: frozenset[str]
    safety_coverage_reasons: frozenset[str]
    safety_missing_facts: frozenset[str]
    safety_contexts: frozenset[str]

    @classmethod
    def load(cls, path: Path | str | None = None) -> "ReviewQueuePolicy":
        policy_path = (
            Path(path)
            if path is not None
            else resolve_runtime_path(DEFAULT_POLICY_PATH)
        )
        try:
            document = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ReviewQueueError(f"cannot load review queue policy: {exc}") from None
        if not isinstance(document, dict):
            raise ReviewQueueError("review queue policy must be an object")
        if document.get("schema_version") != POLICY_SCHEMA_VERSION:
            raise ReviewQueueError("review queue policy schema version mismatch")
        sla = document.get("sla_minutes")
        priorities = document.get("priority_order")
        safety = document.get("safety")
        if not isinstance(sla, dict) or not isinstance(priorities, list) or not isinstance(safety, dict):
            raise ReviewQueueError("review queue policy is missing required sections")
        normalized_sla = {}
        for priority in ("critical", "high", "normal", "low"):
            value = sla.get(priority)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ReviewQueueError(f"invalid SLA for priority {priority}")
            normalized_sla[priority] = value
        if not all(isinstance(item, str) and item in normalized_sla for item in priorities):
            raise ReviewQueueError("priority_order contains an unknown priority")

        def string_set(name: str) -> frozenset[str]:
            value = safety.get(name)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise ReviewQueueError(f"safety.{name} must be a string list")
            return frozenset(value)

        critical = document.get("critical_coverage_reasons")
        if not isinstance(critical, list) or any(not isinstance(item, str) for item in critical):
            raise ReviewQueueError("critical_coverage_reasons must be a string list")
        return cls(
            schema_version=POLICY_SCHEMA_VERSION,
            sla_minutes=normalized_sla,
            priority_order=tuple(priorities),
            critical_coverage_reasons=frozenset(critical),
            safety_case_types=string_set("case_types"),
            safety_reason_codes=string_set("reason_codes"),
            safety_coverage_reasons=string_set("coverage_reasons"),
            safety_missing_facts=string_set("missing_fact_names"),
            safety_contexts=string_set("context_values"),
        )

    @property
    def priority_rank(self) -> dict[str, int]:
        return {value: index for index, value in enumerate(self.priority_order)}

    def recommend(self, trace: Mapping[str, Any], coverage: Mapping[str, Any]) -> tuple[str, list[str]]:
        safety: list[str] = []
        case_type = str(trace.get("case_type", "unknown"))
        reason_code = str(trace.get("reason_code", "unknown"))
        coverage_reason = str(coverage.get("reason", "unknown"))
        context = str(coverage.get("context", trace.get("context", "unknown")))
        decision = trace.get("decision_input")
        if case_type in self.safety_case_types:
            safety.append(f"case_type:{case_type}")
        if reason_code in self.safety_reason_codes:
            safety.append(f"reason_code:{reason_code}")
        if coverage_reason in self.safety_coverage_reasons:
            safety.append(f"coverage_reason:{coverage_reason}")
        if context in self.safety_contexts:
            safety.append(f"context:{context}")
        if isinstance(decision, dict) and decision.get("negative_priority") is True:
            safety.append("negative_priority")
        hard_boundary = trace.get("hard_boundary_evaluation")
        if isinstance(hard_boundary, dict) and hard_boundary.get("effective_action") == "review":
            safety.append("hard_boundary_review")
            safety.extend(
                f"hard_boundary:{item}"
                for item in hard_boundary.get("insufficient_evidence_boundary_ids", [])
            )
            safety.extend(
                f"out_of_scope:{item}"
                for item in hard_boundary.get("out_of_scope_boundary_ids", [])
            )
        for value in coverage.get("missing_facts", []):
            name = str(value).rsplit(":", 1)[-1]
            if name in self.safety_missing_facts:
                safety.append(f"missing_fact:{name}")
        safety = list(dict.fromkeys(safety))
        if coverage_reason in self.critical_coverage_reasons:
            return "critical", safety
        if safety:
            return "high", safety
        return "normal", safety


def build_review_packet(
    source: Any,
    *,
    policy: ReviewQueuePolicy | None = None,
    created_at: datetime | str | None = None,
) -> ReviewPacket | None:
    trace = _trace_payload(source)
    if not _requires_review(trace):
        return None
    coverage = trace.get("coverage_decision")
    if not isinstance(coverage, dict):
        raise ReviewQueueError("review packet requires a coverage decision")
    coverage_snapshot = {
        key: value for key, value in coverage.items() if key in COVERAGE_SNAPSHOT_FIELDS
    }
    effective_policy = policy or ReviewQueuePolicy.load()
    priority, safety = effective_policy.recommend(trace, coverage)
    timestamp = _parse_time(created_at) if created_at is not None else _utc_now()
    case_id = str(trace["case_id"])
    trace_id = str(trace["trace_id"])
    proof_hashes = ReviewProofHashes(
        relation_feature_proofs_sha256=_hash_value(trace.get("relation_feature_proofs")),
        case_type_proof_sha256=_hash_value(trace.get("case_type_proof")),
        coverage_decision_sha256=_hash_value(coverage),
        decision_input_sha256=_hash_value(trace.get("decision_input")),
        hard_boundary_evaluation_sha256=_hash_value(
            trace.get("hard_boundary_evaluation")
        ),
        trace_sha256=_hash_value(trace),
    )
    missing_facts = [str(item) for item in coverage.get("missing_facts", [])]
    reasons = _review_reasons(trace, coverage_snapshot, safety)
    case_ref = _opaque_ref("case", case_id)
    trace_ref = _opaque_ref("trace", trace_id)
    evidence_span_ids = trace.get("evidence_span_ids")
    if not isinstance(evidence_span_ids, list):
        evidence_span_ids = (trace.get("relation_presence_detail") or {}).get(
            "evidence_span_ids", []
        )
    base = {
        "schema_version": PACKET_SCHEMA_VERSION,
        "created_at": timestamp,
        "case_ref": case_ref,
        "trace_ref": trace_ref,
        "coverage_decision": coverage_snapshot,
        "reason": ReviewPacketReason(
            verdict=str(trace.get("verdict", "unknown")),
            reason_code=str(trace.get("reason_code", "unknown")),
            coverage_state=str(coverage.get("coverage_state", trace.get("coverage_state", "unknown"))),
            coverage_reason=str(coverage.get("reason", "unknown")),
        ).model_dump(mode="json"),
        "proof_hashes": proof_hashes.model_dump(mode="json"),
        "evidence_span_ids": [str(item) for item in evidence_span_ids],
        "missing_facts": missing_facts,
        "recommended_priority": priority,
        "sla_minutes": effective_policy.sla_minutes[priority],
        "review_reasons": reasons,
        "safety_signals": safety,
    }
    provisional = ReviewPacket.model_validate(
        {**base, "packet_id": "rp-" + "0" * 64, "packet_hash": "0" * 64}
    ).model_dump(mode="json")
    identity = {
        key: value
        for key, value in provisional.items()
        if key not in {"packet_id", "packet_hash", "created_at", "sla_minutes"}
    }
    packet_id = "rp-" + _hash_value(identity)
    with_id = {**provisional, "packet_id": packet_id}
    packet_hash = _hash_value({key: value for key, value in with_id.items() if key != "packet_hash"})
    return ReviewPacket.model_validate({**with_id, "packet_hash": packet_hash})


class ReviewQueue:
    def __init__(
        self,
        path: Path | str,
        *,
        policy: ReviewQueuePolicy | None = None,
    ) -> None:
        self.path = Path(path)
        self.policy = policy or ReviewQueuePolicy.load()

    def enqueue(
        self,
        packet: ReviewPacket,
        *,
        idempotency_key: str,
        now: datetime | str | None = None,
    ) -> EnqueueResult:
        self._validate_packet(packet)
        key_hash = _idempotency_hash(idempotency_key)
        occurred_at = _parse_time(now) if now is not None else _utc_now()
        with self._lock():
            events = self._load_events()
            existing_key = next(
                (event for event in events if event.idempotency_key_sha256 == key_hash),
                None,
            )
            if existing_key is not None:
                if (
                    existing_key.event_type == "enqueue"
                    and existing_key.packet_id == packet.packet_id
                    and existing_key.packet_hash == packet.packet_hash
                ):
                    return EnqueueResult(item=self._item(packet.packet_id, events, occurred_at), created=False)
                raise ReviewQueueError("idempotency key already used for different content")
            if any(event.packet_id == packet.packet_id for event in events):
                raise ReviewQueueError("duplicate review packet")
            event = self._build_event(
                events,
                event_type="enqueue",
                occurred_at=occurred_at,
                packet=packet,
                packet_id=packet.packet_id,
                case_ref=packet.case_ref,
                trace_ref=packet.trace_ref,
                packet_hash=packet.packet_hash,
                idempotency_key_sha256=key_hash,
                from_status=None,
                to_status="pending",
            )
            self._write_events([*events, event])
            return EnqueueResult(item=self._item(packet.packet_id, [*events, event], occurred_at), created=True)

    def transition(
        self,
        packet_id: str,
        *,
        to_status: Literal["reviewed", "hold", "recomputed"],
        packet_hash: str,
        case_ref: str,
        trace_ref: str,
        idempotency_key: str,
        reviewer_run_id: str | None = None,
        decision: Literal["confirm", "overturn", "escalate"] | None = None,
        evidence_sha256: str | None = None,
        note: str | None = None,
        now: datetime | str | None = None,
    ) -> ReviewQueueItem:
        occurred_at = _parse_time(now) if now is not None else _utc_now()
        key_hash = _idempotency_hash(idempotency_key)
        with self._lock():
            events = self._load_events()
            current = self._item(packet_id, events, occurred_at)
            if current.packet.packet_hash != packet_hash:
                raise ReviewQueueError("stale packet hash")
            if current.packet.case_ref != case_ref or current.packet.trace_ref != trace_ref:
                raise ReviewQueueError("packet case_ref/trace_ref mismatch")
            existing_key = next(
                (event for event in events if event.idempotency_key_sha256 == key_hash),
                None,
            )
            request = {
                "event_type": "transition",
                "packet_id": packet_id,
                "packet_hash": packet_hash,
                "case_ref": case_ref,
                "trace_ref": trace_ref,
                "to_status": to_status,
                "reviewer_run_id": reviewer_run_id,
                "review_decision": decision,
                "evidence_sha256": evidence_sha256,
                "note": note,
            }
            if existing_key is not None:
                if existing_key.event_type == "transition" and _event_request(existing_key) == request:
                    return self._item(packet_id, events, occurred_at)
                raise ReviewQueueError("idempotency key already used for different content")
            self._validate_transition(current.status, to_status)
            self._validate_review_fields(
                to_status,
                reviewer_run_id,
                decision,
                evidence_sha256,
                note,
            )
            event = self._build_event(
                events,
                event_type="transition",
                occurred_at=occurred_at,
                packet=None,
                packet_id=packet_id,
                case_ref=case_ref,
                trace_ref=trace_ref,
                packet_hash=packet_hash,
                idempotency_key_sha256=key_hash,
                from_status=current.status,
                to_status=to_status,
                reviewer_run_id=reviewer_run_id,
                review_decision=decision,
                evidence_sha256=evidence_sha256,
                note=note,
            )
            self._write_events([*events, event])
            return self._item(packet_id, [*events, event], occurred_at)

    def get(self, packet_id: str, *, now: datetime | str | None = None) -> ReviewQueueItem:
        effective_now = _parse_time(now) if now is not None else _utc_now()
        return self._item(packet_id, self._load_events(), effective_now)

    def query(
        self,
        *,
        status: str | None = None,
        priority: str | None = None,
        due_before: datetime | str | None = None,
        breached_only: bool = False,
        now: datetime | str | None = None,
    ) -> list[ReviewQueueItem]:
        effective_now = _parse_time(now) if now is not None else _utc_now()
        cutoff = _parse_time(due_before) if due_before is not None else None
        items = list(self._state(self._load_events(), effective_now).values())
        if status is not None:
            items = [item for item in items if item.status == status]
        if priority is not None:
            items = [item for item in items if item.packet.recommended_priority == priority]
        if cutoff is not None:
            items = [item for item in items if item.due_at <= cutoff]
        if breached_only:
            items = [item for item in items if item.breached]
        rank = self.policy.priority_rank
        return sorted(
            items,
            key=lambda item: (
                rank.get(item.packet.recommended_priority, 99),
                item.due_at,
                item.received_at,
                item.packet.packet_id,
            ),
        )

    def due(
        self,
        *,
        priority: str | None = None,
        now: datetime | str | None = None,
    ) -> list[ReviewQueueItem]:
        effective_now = _parse_time(now) if now is not None else _utc_now()
        items = self.query(
            priority=priority,
            due_before=effective_now,
            now=effective_now,
        )
        return [item for item in items if item.status in ACTIVE_STATUSES]

    def _load_events(self) -> list[ReviewQueueEvent]:
        if not self.path.exists():
            return []
        raw_rows = read_jsonl(self.path)
        events = [ReviewQueueEvent.model_validate(row) for row in raw_rows]
        self._validate_ledger(events)
        return events

    def _validate_ledger(self, events: list[ReviewQueueEvent]) -> None:
        previous_sha: str | None = None
        packets: dict[str, ReviewPacket] = {}
        statuses: dict[str, str] = {}
        keys: set[str] = set()
        for index, event in enumerate(events, 1):
            if event.event_index != index:
                raise ReviewQueueError("review queue event order is invalid")
            if event.event_sha256 != _event_hash(event):
                raise ReviewQueueError(f"event hash mismatch at index {index}")
            if event.previous_event_sha256 != previous_sha:
                raise ReviewQueueError(f"event chain mismatch at index {index}")
            if event.idempotency_key_sha256 in keys:
                raise ReviewQueueError("duplicate idempotency key in review queue")
            keys.add(event.idempotency_key_sha256)
            if event.event_type == "enqueue":
                if event.packet is None or event.to_status != "pending" or event.from_status is not None:
                    raise ReviewQueueError("invalid enqueue event")
                packet = event.packet
                self._validate_packet(packet)
                if packet.packet_id in packets:
                    raise ReviewQueueError("duplicate review packet")
                if (
                    event.packet_id != packet.packet_id
                    or event.packet_hash != packet.packet_hash
                    or event.case_ref != packet.case_ref
                    or event.trace_ref != packet.trace_ref
                ):
                    raise ReviewQueueError("enqueue event packet binding mismatch")
                packets[packet.packet_id] = packet
                statuses[packet.packet_id] = "pending"
            else:
                if event.packet is not None or event.packet_id not in packets:
                    raise ReviewQueueError("transition references unknown packet")
                packet = packets[event.packet_id]
                if (
                    event.packet_hash != packet.packet_hash
                    or event.case_ref != packet.case_ref
                    or event.trace_ref != packet.trace_ref
                ):
                    raise ReviewQueueError("transition packet binding mismatch")
                if event.from_status != statuses[event.packet_id]:
                    raise ReviewQueueError("transition from_status mismatch")
                self._validate_transition(event.from_status, event.to_status)
                self._validate_review_fields(
                    event.to_status,
                    event.reviewer_run_id,
                    event.review_decision,
                    event.evidence_sha256,
                    event.note,
                )
                statuses[event.packet_id] = event.to_status
            previous_sha = event.event_sha256

    def _state(
        self,
        events: list[ReviewQueueEvent],
        now: datetime,
    ) -> dict[str, ReviewQueueItem]:
        packets: dict[str, ReviewPacket] = {}
        states: dict[str, dict[str, Any]] = {}
        histories: dict[str, list[str]] = {}
        for event in events:
            if event.event_type == "enqueue" and event.packet is not None:
                packets[event.packet_id] = event.packet
                histories[event.packet_id] = [event.event_id]
                states[event.packet_id] = {
                    "status": "pending",
                    "received_at": event.occurred_at,
                    "updated_at": event.occurred_at,
                    "reviewer_run_id": None,
                    "review_decision": None,
                    "evidence_sha256": None,
                    "note": None,
                }
            else:
                histories[event.packet_id].append(event.event_id)
                state = states[event.packet_id]
                state.update(
                    {
                        "status": event.to_status,
                        "updated_at": event.occurred_at,
                        "reviewer_run_id": event.reviewer_run_id,
                        "review_decision": event.review_decision,
                        "evidence_sha256": event.evidence_sha256,
                        "note": event.note,
                    }
                )
        result: dict[str, ReviewQueueItem] = {}
        for packet_id, packet in packets.items():
            state = states[packet_id]
            due_at = state["received_at"] + timedelta(minutes=packet.sla_minutes)
            result[packet_id] = ReviewQueueItem(
                packet=packet,
                status=state["status"],
                received_at=state["received_at"],
                updated_at=state["updated_at"],
                due_at=due_at,
                breached=state["status"] != "reviewed" and now >= due_at,
                history_event_ids=histories[packet_id],
                reviewer_run_id=state["reviewer_run_id"],
                review_decision=state["review_decision"],
                evidence_sha256=state["evidence_sha256"],
                note=state["note"],
            )
        return result

    def _item(
        self,
        packet_id: str,
        events: list[ReviewQueueEvent],
        now: datetime,
    ) -> ReviewQueueItem:
        item = self._state(events, now).get(packet_id)
        if item is None:
            raise ReviewQueueError("review packet not found")
        return item

    def _build_event(
        self,
        events: list[ReviewQueueEvent],
        **values: Any,
    ) -> ReviewQueueEvent:
        occurred = values.pop("occurred_at")
        packet = values.pop("packet", None)
        base = {
            "schema_version": EVENT_SCHEMA_VERSION,
            "event_index": len(events) + 1,
            "event_type": values.pop("event_type"),
            "occurred_at": occurred,
            "packet_id": values.pop("packet_id"),
            "case_ref": values.pop("case_ref"),
            "trace_ref": values.pop("trace_ref"),
            "packet_hash": values.pop("packet_hash"),
            "idempotency_key_sha256": values.pop("idempotency_key_sha256"),
            "from_status": values.pop("from_status"),
            "to_status": values.pop("to_status"),
            "packet": packet,
            "reviewer_run_id": values.pop("reviewer_run_id", None),
            "review_decision": values.pop("review_decision", None),
            "evidence_sha256": values.pop("evidence_sha256", None),
            "note": values.pop("note", None),
            "previous_event_sha256": events[-1].event_sha256 if events else None,
        }
        if values:
            raise ReviewQueueError(f"unexpected event fields: {sorted(values)}")
        provisional = ReviewQueueEvent.model_validate(
            {
                **base,
                "event_id": "evt-" + "0" * 64,
                "event_sha256": "0" * 64,
            }
        ).model_dump(mode="json")
        event_id = "evt-" + _hash_value(
            {
                key: value
                for key, value in provisional.items()
                if key not in {"event_id", "event_sha256", "schema_version"}
            }
        )
        with_id = {**provisional, "event_id": event_id}
        event_hash = _hash_value(
            {key: value for key, value in with_id.items() if key != "event_sha256"}
        )
        return ReviewQueueEvent.model_validate({**with_id, "event_sha256": event_hash})

    def _write_events(self, events: list[ReviewQueueEvent]) -> None:
        write_jsonl(self.path, [event.model_dump(mode="json") for event in events])

    def _validate_packet(self, packet: ReviewPacket) -> None:
        payload = packet.model_dump(mode="json")
        expected_hash = _hash_value({key: value for key, value in payload.items() if key != "packet_hash"})
        if packet.packet_hash != expected_hash:
            raise ReviewQueueError("review packet hash mismatch")
        identity = {
            key: value
            for key, value in payload.items()
            if key not in {"packet_id", "packet_hash", "created_at", "sla_minutes"}
        }
        expected_id = "rp-" + _hash_value(identity)
        if packet.packet_id != expected_id:
            raise ReviewQueueError("review packet ID mismatch")

    @staticmethod
    def _validate_transition(from_status: str | None, to_status: str) -> None:
        allowed = {
            "pending": {"reviewed", "hold", "recomputed"},
            "reviewed": {"hold", "recomputed"},
            "hold": {"reviewed", "recomputed"},
            "recomputed": {"reviewed", "hold"},
        }
        if from_status not in allowed or to_status not in allowed[from_status]:
            raise ReviewQueueError(f"illegal review queue transition: {from_status}->{to_status}")

    @staticmethod
    def _validate_review_fields(
        to_status: str,
        reviewer_run_id: str | None,
        decision: str | None,
        evidence_sha256: str | None,
        note: str | None,
    ) -> None:
        if to_status == "reviewed":
            if not reviewer_run_id or not reviewer_run_id.strip():
                raise ReviewQueueError("reviewed transition requires reviewer_run_id")
            if decision not in REVIEW_DECISIONS:
                raise ReviewQueueError("reviewed transition requires a valid decision")
            if evidence_sha256 is None or not SHA256_PATTERN.fullmatch(evidence_sha256):
                raise ReviewQueueError("reviewed transition requires evidence_sha256")
        elif to_status in {"hold", "recomputed"}:
            if not reviewer_run_id or not reviewer_run_id.strip():
                raise ReviewQueueError(f"{to_status} transition requires reviewer_run_id")
            if not note or not note.strip():
                raise ReviewQueueError(f"{to_status} transition requires a note")
            if to_status == "recomputed" and (
                evidence_sha256 is None or not SHA256_PATTERN.fullmatch(evidence_sha256)
            ):
                raise ReviewQueueError("recomputed transition requires evidence_sha256")

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(f".{self.path.name}.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)


def _trace_payload(source: Any) -> dict[str, Any]:
    if isinstance(source, Mapping):
        return dict(source)
    if hasattr(source, "model_dump"):
        return dict(source.model_dump(mode="json"))
    try:
        from .trace import trace_from_result

        return trace_from_result(source)
    except Exception as exc:
        raise ReviewQueueError(f"cannot build review packet from source: {exc}") from None


def _requires_review(trace: Mapping[str, Any]) -> bool:
    hard_boundary = trace.get("hard_boundary_evaluation")
    policy_verdict = trace.get("policy_verdict", trace.get("verdict", ""))
    return (
        str(trace.get("case_type", "")) == "unknown"
        or str(trace.get("verdict", "")) in {"review", "not_covered"}
        or str(policy_verdict) in {"review", "not_covered"}
        or str(trace.get("coverage_state", "")) == "not_covered"
        or (
            isinstance(hard_boundary, dict)
            and hard_boundary.get("effective_action") == "review"
        )
    )


def _review_reasons(
    trace: Mapping[str, Any],
    coverage: Mapping[str, Any],
    safety: list[str],
) -> list[str]:
    reasons = [
        f"case_type:{trace.get('case_type', 'unknown')}",
        f"verdict:{trace.get('verdict', 'unknown')}",
        f"coverage:{coverage.get('coverage_state', trace.get('coverage_state', 'unknown'))}",
        f"coverage_reason:{coverage.get('reason', 'unknown')}",
    ]
    if coverage.get("proof_complete") is not True:
        reasons.append("proof_incomplete")
    hard_boundary = trace.get("hard_boundary_evaluation")
    if isinstance(hard_boundary, dict) and hard_boundary.get("effective_action") == "review":
        reasons.append(f"hard_boundary:{hard_boundary.get('reason_code', 'review')}")
    reasons.extend(f"safety:{item}" for item in safety)
    return list(dict.fromkeys(reasons))


def _event_request(event: ReviewQueueEvent) -> dict[str, Any]:
    return {
        "event_type": event.event_type,
        "packet_id": event.packet_id,
        "packet_hash": event.packet_hash,
        "case_ref": event.case_ref,
        "trace_ref": event.trace_ref,
        "to_status": event.to_status,
        "reviewer_run_id": event.reviewer_run_id,
        "review_decision": event.review_decision,
        "evidence_sha256": event.evidence_sha256,
        "note": event.note,
    }


def _event_hash(event: ReviewQueueEvent) -> str:
    value = event.model_dump(mode="json")
    value.pop("event_sha256", None)
    return _hash_value(value)


def _hash_value(value: Any) -> str:
    return sha256_text(canonical_json(value))


def _opaque_ref(prefix: str, value: str) -> str:
    return f"{prefix}-" + sha256_text(value)


def _idempotency_hash(value: str) -> str:
    if not value or not value.strip():
        raise ReviewQueueError("idempotency_key must be non-empty")
    return sha256_text(value)


def _parse_time(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ReviewQueueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)

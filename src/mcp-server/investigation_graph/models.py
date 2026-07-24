"""Pydantic 校验模型与枚举常量。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

Confidence = Literal["high", "medium", "low"]
ExplorationStatus = Literal[
    "unexplored",
    "exploring",
    "explored",
    "partial",
    "skipped",
    "exhausted",
]
VerificationStatus = Literal["unverified", "verified", "contradicted", "retracted"]
Direction = Literal["directed", "undirected"]
SourceReliability = Literal["A", "B", "C", "D", "E", "X"]
InfoCredibility = Literal["1", "2", "3", "4", "5", "6"]
Severity = Literal["high", "medium", "low"]
UncertaintyKind = Literal[
    "conflicting",
    "unverified",
    "inferred",
    "identity_suspect",
    "extract_low_confidence",
    "vocab_fallback",
]
GapReason = Literal[
    "not_found",
    "access_denied",
    "extract_failed",
    "out_of_scope",
    "unverified_identity",
    "round_limit",
    "partial",
    "vocab_missing",
    "scope_limited",
]
UncertaintyTargetType = Literal["node", "edge", "fact", "event"]
BfsStatus = Literal["pending", "processing", "done", "failed", "skipped"]

# ---------------------------------------------------------------------------
# Source chain
# ---------------------------------------------------------------------------


class SourceChainEntry(BaseModel):
    """节点、边、事实、事件、缺口、不确定性的来源链条目。"""

    source_name: str
    source_type: str = "web_search"
    source_reliability: SourceReliability = "X"
    info_credibility: InfoCredibility = "6"
    discovery_time: str | None = None
    discovery_agent: str | None = None
    discovery_context: str | None = None
    raw_data: str = "{}"


# ---------------------------------------------------------------------------
# Session tools
# ---------------------------------------------------------------------------


class SessionCreateInput(BaseModel):
    workspace_path: str
    name: str
    goal: str = ""
    depth_limit: int = Field(default=3, ge=1)


class SessionOpenInput(BaseModel):
    case_path: str


# ---------------------------------------------------------------------------
# Node tools
# ---------------------------------------------------------------------------


class NodeCreateInput(BaseModel):
    type: str
    name: str
    body: str = ""
    usci: str | None = None
    aliases: list[str] | None = None
    metadata: dict | None = None
    confidence: Confidence = "medium"
    source_chain_entry: SourceChainEntry | None = None


class NodeGetInput(BaseModel):
    node_id: str


class NodeUpdateInput(BaseModel):
    node_id: str
    body: str | None = None
    confidence: Confidence | None = None
    exploration_status: ExplorationStatus | None = None
    anomaly_flags: list[str] | None = None
    usci: str | None = None
    aliases: list[str] | None = None
    metadata: dict | None = None


class NodeSearchInput(BaseModel):
    type: str | None = None
    name_pattern: str | None = None
    usci: str | None = None
    limit: int = Field(default=50, gt=0)


class NodeListGapsInput(BaseModel):
    type: str | None = None


# ---------------------------------------------------------------------------
# Edge tools
# ---------------------------------------------------------------------------


class EdgeCreateInput(BaseModel):
    source_id: str
    target_id: str
    type: str
    direction: Direction = "directed"
    body: str = ""
    params: dict | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    confidence: Confidence = "medium"
    source_chain_entry: SourceChainEntry | None = None


class EdgesFromNodeInput(BaseModel):
    node_id: str
    edge_type: str | None = None
    direction: Direction | None = None
    as_of: str | None = None


class EdgeGetInput(BaseModel):
    edge_id: str


class EdgeUpdateInput(BaseModel):
    edge_id: str
    body: str | None = None
    confidence: Confidence | None = None
    verification_status: VerificationStatus | None = None
    params: dict | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    anomaly_flags: list[str] | None = None
    contradicted_by: list[str] | None = None


# ---------------------------------------------------------------------------
# Graph tools
# ---------------------------------------------------------------------------


class GraphSnapshotInput(BaseModel):
    pass


class GraphPathInput(BaseModel):
    source_node_id: str
    target_node_id: str
    max_depth: int = Field(default=5, ge=1)


class GraphNeighborsInput(BaseModel):
    node_id: str
    depth: int = Field(default=1, ge=1)


# ---------------------------------------------------------------------------
# Identity / merge tools
# ---------------------------------------------------------------------------


class IdentityEdgeCreateInput(BaseModel):
    node_a_id: str
    node_b_id: str
    match_basis: str = "name_match"


class IdentityEdgeUpdateInput(BaseModel):
    identity_edge_id: str
    evidence_entry: dict | None = None
    verification_status: VerificationStatus | None = None


class NodeMergeInput(BaseModel):
    node_ids: list[str] = Field(min_length=2)
    reason: str = ""
    # v0.6 起新增(都可选,向后兼容旧调用)
    evidence_signals: list[dict] | None = None
    identity_edge_id: str | None = None


class NodeUnmergeInput(BaseModel):
    node_id: str
    merge_event_index: int | None = None


# ---------------------------------------------------------------------------
# Report tools
# ---------------------------------------------------------------------------


class ReportSummaryInput(BaseModel):
    node_id: str


# ---------------------------------------------------------------------------
# Facts tools
# ---------------------------------------------------------------------------


class FactUpsertInput(BaseModel):
    entity_id: str
    metric: str
    period: str
    value: float | None = None
    unit: str = ""
    scale: str = ""
    params: dict | None = None
    as_reported_at: str | None = None
    confidence: Confidence = "medium"
    source_chain_entry: SourceChainEntry | None = None


class FactGetInput(BaseModel):
    entity_id: str
    metric: str
    period: str


class FactSeriesInput(BaseModel):
    entity_id: str
    metric: str
    from_period: str | None = None
    to_period: str | None = None


# ---------------------------------------------------------------------------
# Events tools
# ---------------------------------------------------------------------------


class EventCreateInput(BaseModel):
    at: str
    type: str
    primary_entity_id: str | None = None
    related_ids: list[str] | None = None
    summary: str = ""
    params: dict | None = None
    disclosed_at: str | None = None
    confidence: Confidence = "medium"
    source_chain_entry: SourceChainEntry | None = None


class EventGetInput(BaseModel):
    event_id: str


class EventListInput(BaseModel):
    entity_id: str | None = None
    type: str | None = None
    from_at: str | None = None
    to_at: str | None = None
    limit: int = Field(default=200, gt=0)


# ---------------------------------------------------------------------------
# Gaps tools
# ---------------------------------------------------------------------------


class GapCreateInput(BaseModel):
    entity_id: str | None = None
    expected_field: str
    reason: GapReason
    detail: str = ""
    severity: Severity = "medium"


class GapListInput(BaseModel):
    entity_id: str | None = None
    reason: GapReason | None = None


class GapUpdateInput(BaseModel):
    gap_id: str
    detail: str | None = None
    severity: Severity | None = None
    reason: GapReason | None = None


# ---------------------------------------------------------------------------
# Uncertainty tools
# ---------------------------------------------------------------------------


class UncertaintyCreateInput(BaseModel):
    kind: UncertaintyKind
    target_type: UncertaintyTargetType
    target_id: str
    detail: str = ""
    severity: float = Field(default=0.5, ge=0.0, le=1.0)


class UncertaintyListInput(BaseModel):
    target_type: UncertaintyTargetType
    target_id: str


class UncertaintyByKindInput(BaseModel):
    kind: UncertaintyKind


# ---------------------------------------------------------------------------
# BFS tools
# ---------------------------------------------------------------------------


class BfsEnqueueInput(BaseModel):
    node_id: str
    round: int = Field(ge=1)
    parent_node_id: str | None = None
    parent_edge_id: str | None = None


class BfsNextInput(BaseModel):
    round: int = Field(ge=1)
    limit: int = Field(default=10, gt=0)


class BfsMarkProcessingInput(BaseModel):
    ids: list[str] = Field(min_length=1)


class BfsMarkDoneInput(BaseModel):
    node_id: str


class BfsMarkFailedInput(BaseModel):
    node_id: str
    reason: str = ""


class BfsResetRoundInput(BaseModel):
    round: int = Field(ge=1)

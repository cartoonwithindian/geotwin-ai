"""Cross-source validation, conflict detection and provenance policy.

Policy highlights:
* A single secondary source yields ``estimated``.
* Authorized documents yield ``verified``.
* Two independent strong public sources (e.g. OSM + official site) can corroborate
  to ``verified``.
* An unresolved conflict leaves the building value ``null``; candidates remain
  visible in the report.
* When a document value conflicts with secondary sources, the document value wins
  but the conflict is still reported (``preferred_authoritative``).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

from core.confidence import claim_confidence, report_confidence
from core.domain import (
    BuildingRef,
    Claim,
    Conflict,
    ConflictCandidate,
    MissingField,
    SourceRecord,
    ValidationOutcome,
)

_STRONG_KINDS = {"osm", "official_website", "google_places", "google_maps", "nominatim"}
_DOCUMENT_KIND = "document"


@dataclass
class _Cluster:
    value: Any
    claims: list[Claim] = field(default_factory=list)
    source_ids: set[str] = field(default_factory=set)
    document_backed: bool = False


class ValidationAgent:
    name = "validation"

    def validate(
        self,
        *,
        location_id: str,
        sources: list[SourceRecord],
        claims: list[Claim],
        buildings: list[BuildingRef],
    ) -> ValidationOutcome:
        source_by_id = {source.source_id: source for source in sources}
        warnings: list[str] = []
        valid_claims: list[Claim] = []
        for claim in claims:
            missing = [sid for sid in claim.source_ids if sid not in source_by_id]
            if missing:
                warnings.append(
                    f"Dropped claim {claim.field!r} because its source reference was missing."
                )
                continue
            valid_claims.append(claim)

        groups: dict[tuple[str, str, str], list[Claim]] = {}
        for claim in valid_claims:
            groups.setdefault((claim.subject_type, claim.subject_id, claim.field), []).append(claim)

        conflicts: list[Conflict] = []
        updated_claims: list[Claim] = []
        for (subject_type, subject_id, field_name), group in groups.items():
            clusters = _cluster_claims(group, source_by_id, field_name)
            if len(clusters) > 1:
                conflict = _build_conflict(subject_type, subject_id, field_name, clusters)
                conflicts.append(conflict)
                document_cluster = next(
                    (cluster for cluster in clusters if cluster.document_backed), None
                )
                if document_cluster is not None:
                    conflict.resolution = "preferred_authoritative"
                    conflict.notes = (
                        "An authorized document disagrees with other sources; the documented "
                        "value is preferred but the disagreement is preserved."
                    )
                    for cluster in clusters:
                        for claim in cluster.claims:
                            if cluster is document_cluster:
                                updated_claims.append(
                                    claim.model_copy(
                                        update={
                                            "status": "verified",
                                            "confidence": max(0.88, claim.confidence),
                                            "notes": _append_note(
                                                claim.notes,
                                                "Document-backed value preferred over conflicting sources.",
                                            ),
                                        }
                                    )
                                )
                            else:
                                updated_claims.append(
                                    claim.model_copy(
                                        update={
                                            "status": "conflicting",
                                            "confidence": min(claim.confidence, 0.45),
                                            "notes": _append_note(
                                                claim.notes,
                                                "Conflicts with an authorized document.",
                                            ),
                                        }
                                    )
                                )
                else:
                    for cluster in clusters:
                        for claim in cluster.claims:
                            updated_claims.append(
                                claim.model_copy(
                                    update={
                                        "status": "conflicting",
                                        "confidence": min(claim.confidence, 0.4),
                                        "notes": _append_note(
                                            claim.notes,
                                            "Unresolved conflict between sources; value not asserted.",
                                        ),
                                    }
                                )
                            )
                continue

            cluster = clusters[0]
            referenced_sources = [
                source_by_id[sid] for sid in sorted(cluster.source_ids) if sid in source_by_id
            ]
            kinds = {source.kind for source in referenced_sources}
            document_backed = _DOCUMENT_KIND in kinds
            corroborating = max(0, len(referenced_sources) - 1)
            verified = document_backed or _corroborated(kinds, referenced_sources)
            confidence = claim_confidence(
                referenced_sources,
                corroborating_sources=corroborating,
                document_backed=document_backed,
            )
            for claim in cluster.claims:
                updated_claims.append(
                    claim.model_copy(
                        update={
                            "status": "verified" if verified else "estimated",
                            "confidence": round(
                                max(claim.confidence if document_backed else 0.0, confidence),
                                4,
                            ),
                        }
                    )
                )

        # Preserve claims order deterministically.
        order = {claim.claim_id: index for index, claim in enumerate(valid_claims)}
        updated_claims.sort(key=lambda claim: order.get(claim.claim_id, 10**9))

        missing = _missing_fields(location_id, updated_claims, buildings)
        confidence = report_confidence(updated_claims, len(conflicts))
        verified_count = sum(1 for claim in updated_claims if claim.status == "verified")
        estimated_count = sum(1 for claim in updated_claims if claim.status == "estimated")
        summary = (
            f"Validated {len(updated_claims)} claims from {len(sources)} sources: "
            f"{verified_count} verified, {estimated_count} estimated, "
            f"{len(conflicts)} conflicts, {len(missing)} missing fields."
        )
        if conflicts:
            warnings.append(
                f"{len(conflicts)} field conflict(s) detected; unresolved values are null."
            )
        return ValidationOutcome(
            claims=updated_claims,
            conflicts=conflicts,
            missing=missing,
            confidence=confidence,
            summary=summary,
            warnings=warnings,
        )


def _cluster_claims(
    claims: list[Claim], source_by_id: dict[str, SourceRecord], field_name: str
) -> list[_Cluster]:
    clusters: list[_Cluster] = []
    ordered = sorted(
        claims,
        key=lambda claim: (
            0
            if any(
                (source_by_id.get(sid).kind if source_by_id.get(sid) else "") == _DOCUMENT_KIND
                for sid in claim.source_ids
            )
            else 1,
            -claim.confidence,
        ),
    )
    for claim in ordered:
        if claim.value is None:
            continue
        target = next(
            (
                cluster
                for cluster in clusters
                if _equivalent(field_name, cluster.value, claim.value)
            ),
            None,
        )
        document_backed = any(
            (source_by_id.get(sid).kind if source_by_id.get(sid) else "") == _DOCUMENT_KIND
            for sid in claim.source_ids
        )
        if target is None:
            target = _Cluster(
                value=claim.value,
                claims=[],
                source_ids=set(),
                document_backed=document_backed,
            )
            clusters.append(target)
        target.claims.append(claim)
        target.source_ids.update(claim.source_ids)
        target.document_backed = target.document_backed or document_backed
    return clusters


def _build_conflict(
    subject_type: str, subject_id: str, field_name: str, clusters: list[_Cluster]
) -> Conflict:
    candidates = []
    for cluster in clusters:
        candidates.append(
            ConflictCandidate(
                value=cluster.value,
                source_ids=sorted(cluster.source_ids),
                confidence=max((claim.confidence for claim in cluster.claims), default=0.0),
                status="verified" if cluster.document_backed else "estimated",
            )
        )
    return Conflict(
        subject_type=subject_type,  # type: ignore[arg-type]
        subject_id=subject_id,
        field=field_name,
        candidates=candidates,
        resolution="unresolved",
        notes="Sources disagree on this field.",
    )


def _equivalent(field_name: str, left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if field_name == "height_meters":
            tolerance = max(1.0, 0.05 * max(abs(float(left)), abs(float(right))))
            return abs(float(left) - float(right)) <= tolerance
        if field_name in {"floors", "year_built"}:
            return float(left) == float(right)
        return math.isclose(float(left), float(right), rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(left, str) and isinstance(right, str):
        return _norm_text(left) == _norm_text(right)
    try:
        return json.dumps(left, sort_keys=True, default=str) == json.dumps(
            right, sort_keys=True, default=str
        )
    except (TypeError, ValueError):
        return left == right


def _norm_text(value: str) -> str:
    return " ".join("".join(char.lower() if char.isalnum() else " " for char in value).split())


def _corroborated(kinds: set[str], sources: list[SourceRecord]) -> bool:
    independent = {
        source.source_id
        for source in sources
        if source.reliability >= 0.55 and source.kind in _STRONG_KINDS
    }
    if len(independent) < 2:
        return False
    return len(kinds & _STRONG_KINDS) >= 2


def _missing_fields(
    location_id: str, claims: list[Claim], buildings: list[BuildingRef]
) -> list[MissingField]:
    missing: list[MissingField] = []
    if not buildings:
        missing.append(
            MissingField(
                field="buildings",
                subject_type="location",
                subject_id=location_id,
                importance="required_for_model",
                notes="No building footprints were found; the model cannot be reconstructed.",
            )
        )
        return missing
    for building in buildings:
        if not building.has_footprint:
            missing.append(
                MissingField(
                    field="footprint",
                    subject_type="building",
                    subject_id=building.building_id,
                    importance="required_for_model",
                    notes="No usable GeoJSON footprint is available.",
                )
            )
        if building.height_meters is None and building.floors is None:
            missing.append(
                MissingField(
                    field="height_meters",
                    subject_type="building",
                    subject_id=building.building_id,
                    importance="required_for_model",
                    notes="Height and floor count are both unknown; no height can be estimated.",
                )
            )
        elif building.height_meters is None:
            missing.append(
                MissingField(
                    field="height_meters",
                    subject_type="building",
                    subject_id=building.building_id,
                    importance="nice_to_have",
                    notes="A height can only be estimated from the stated floor count.",
                )
            )
        if building.floors is None:
            missing.append(
                MissingField(
                    field="floors",
                    subject_type="building",
                    subject_id=building.building_id,
                    importance="nice_to_have",
                )
            )
        if not building.name:
            missing.append(
                MissingField(
                    field="name",
                    subject_type="building",
                    subject_id=building.building_id,
                    importance="nice_to_have",
                )
            )
    return missing


def _append_note(existing: str | None, addition: str) -> str:
    return f"{existing} {addition}".strip() if existing else addition

"""Validate a supplied exporter claim against exact stage bytes, with no I/O."""
from __future__ import annotations

import hashlib
import json

from .removal import _identity, _profile
from .restore import _digest
from .snapshot import _fields
from .snapshot_binding import _reject_number, _unicode_scalars, _unique_object

SCHEME = "lumina-handoff-receipt-v1"
MAX_STAGE_BYTES = 1024 * 1024
MAX_RECEIPT_BYTES = 16 * 1024
FIELDS = ("version", "scheme", "profile", "capture_id", "stage_sha256", "export_status")


def validate_handoff_receipt(profile: str, stage: bytes, receipt: dict, *,
                             capture_id: str) -> dict:
    """Return a detached report of matching bytes and a declared outcome.

    The caller must select/retain receipt independently. Null status is unknown;
    even declared success is not observed execution, authenticity or permission.
    No parsing of stage content, receipt creation, persistence or action occurs.
    """
    profile = _profile(profile)
    capture_id = _identity(capture_id, 200)
    try:
        capture_id.encode("utf-8", errors="strict")
    except UnicodeError:
        raise ValueError("Invalid capture identity Unicode") from None
    if type(stage) is not bytes or len(stage) > MAX_STAGE_BYTES:
        raise ValueError("Stage must be bounded bytes")
    _fields(receipt, FIELDS)
    if (type(receipt["version"]) is not int or receipt["version"] != 1
            or receipt["scheme"] != SCHEME or receipt["profile"] != profile
            or receipt["capture_id"] != capture_id):
        raise ValueError("Invalid receipt identity or version")
    status = receipt["export_status"]
    if status is not None and (type(status) is not int or not -(2**31) <= status < 2**31):
        raise ValueError("Export status must be null or a signed 32-bit integer")
    if _digest(receipt["stage_sha256"]) != hashlib.sha256(stage).hexdigest():
        raise ValueError("Stage digest mismatch")
    outcome = "unknown" if status is None else "declared_success" if status == 0 else "declared_failure"
    return dict(version=1, scheme=SCHEME, profile=profile, capture_id=capture_id,
                status="supplied_stage_bytes_match", export_outcome=outcome,
                receipt=dict(receipt), authenticity="not_assessed",
                durability="not_assessed", authority="not_assessed")


def inspect_handoff_receipt(profile: str, stage: bytes, payload: bytes, *,
                            capture_id: str) -> dict:
    """Decode bounded UTF-8 receipt bytes and validate the supplied claim.

    Duplicate decoded keys, non-integer numbers and invalid Unicode reject.
    No file access, persistence, authentication or permission to act is added.
    Errors deliberately omit source text and the internal failure reason.
    """
    try:
        if type(payload) is not bytes or len(payload) > MAX_RECEIPT_BYTES:
            raise ValueError("Receipt must be bounded bytes")
        raw = json.loads(payload.decode("utf-8", errors="strict"),
                         object_pairs_hook=_unique_object,
                         parse_float=_reject_number, parse_constant=_reject_number)
        _unicode_scalars(raw)
        return validate_handoff_receipt(profile, stage, raw, capture_id=capture_id)
    except (ValueError, RecursionError):
        raise ValueError("Invalid, ambiguous or mismatched handoff receipt") from None


MAX_SUPPLIED_RECEIPTS = 16


def compare_handoff_receipts(profile: str, stage: bytes, payloads: list[bytes], *,
                              capture_id: str) -> dict:
    """Compare 1..16 explicitly supplied claims, validating all before comparison.

    Agreement is equality of declared status integers/null, not observed success.
    Repeated claims are retained, not counted as independent evidence. Input order
    is retained in detached reports. Invalid evidence raises rather than returning
    a conflict report. No discovery, persistence, selection or action occurs.
    """
    try:
        if type(payloads) is not list or not 1 <= len(payloads) <= MAX_SUPPLIED_RECEIPTS:
            raise ValueError("Expected a bounded nonempty receipt list")
        reports = [inspect_handoff_receipt(profile, stage, payload,
                   capture_id=capture_id) for payload in payloads]
    except (ValueError, RecursionError):
        raise ValueError("Invalid supplied handoff receipt comparison") from None
    first = reports[0]
    agree = all(r["receipt"]["export_status"] == first["receipt"]["export_status"]
                for r in reports)
    return dict(version=1, scheme="lumina-handoff-comparison-v1",
                profile=first["profile"], capture_id=first["capture_id"],
                status="supplied_claims_agree" if agree else "supplied_claims_conflict",
                receipts=reports, coverage="supplied_only",
                authenticity="not_assessed", completeness="not_assessed",
                durability="not_assessed", authority="not_assessed")

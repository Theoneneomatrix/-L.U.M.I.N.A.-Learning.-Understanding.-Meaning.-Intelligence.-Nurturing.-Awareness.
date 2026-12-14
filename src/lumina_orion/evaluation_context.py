"""Pure byte bindings for declared offline curriculum evaluation context."""
from __future__ import annotations

import hashlib
import json
import math

from .curriculum import CURRICULUM_ID, INPUT_LIMIT, SPLITS, grade
from .memory import PROFILES

SCHEME = "lumina-evaluation-context-sha256-v1"
CONTEXT_LIMIT = 100000
_FIELDS = {"version", "scheme", "profile", "curriculum_id", "split", "rubric_version",
           "submission_sha256", "report_sha256", "context", "binding_sha256"}


def _text(value, limit):
    if type(value) is not str or not value.strip():
        raise ValueError("Context identifiers must be nonempty strings")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise ValueError("Invalid context identifier Unicode") from None
    if size > limit:
        raise ValueError("Context identifier exceeds byte limit")
    return value  # Preserve exact identifiers, including surrounding whitespace.


def _context(value):
    if type(value) is not dict or set(value) != {"prompt_version", "source_versions", "exposure", "assistance"}:
        raise ValueError("Context requires prompt/source versions and exposure/assistance labels")
    prompt = _text(value["prompt_version"], 200)
    if type(value["exposure"]) is not str or value["exposure"] not in ("disclosed", "none_declared", "unknown"):
        raise ValueError("Invalid exposure label")
    if type(value["assistance"]) is not str or value["assistance"] not in ("provided", "none_declared", "unknown"):
        raise ValueError("Invalid assistance label")
    sources = value["source_versions"]
    if type(sources) is not list or len(sources) > 64:
        raise ValueError("Source versions must be a list of at most 64 declarations")
    copied = []
    for source in sources:
        if type(source) is not dict or set(source) != {"locator", "version"}:
            raise ValueError("Each source requires exactly locator and version")
        copied.append({"locator": _text(source["locator"], 2000),
                       "version": _text(source["version"], 200)})
    return {"prompt_version": prompt, "source_versions": copied,
            "exposure": value["exposure"], "assistance": value["assistance"]}


def _object(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= INPUT_LIMIT:
        raise ValueError("Evaluation payload must be 1..100000 exact bytes")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate evaluation JSON key")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError("Non-finite evaluation JSON number")

    def finite(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("Non-finite evaluation JSON number")
        return result

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                            parse_constant=reject_constant, parse_float=finite)
    except (UnicodeError, RecursionError):
        raise ValueError("Invalid evaluation JSON encoding or nesting") from None
    if type(result) is not dict:
        raise ValueError("Evaluation payload must be a JSON object")
    return result


def bind_evaluation_context(profile: str, submission_raw: bytes, report_raw: bytes, *, context: dict) -> dict:
    """Bind exact bytes and detached context declarations; perform no I/O or grading.

    Validate current curriculum identity fields, not answers, score correctness,
    source content, authorship, independence, interpretation or permission.
    Source ordering matters; an explicit empty list declares no source versions.
    """
    if type(profile) is not str or profile not in PROFILES:
        raise ValueError("Choose a configured profile")
    submission, report = _object(submission_raw), _object(report_raw)
    if (type(submission.get("version")) is not int or submission["version"] != 1
            or type(report.get("rubric_version")) is not int or report["rubric_version"] != 1):
        raise ValueError("Unsupported submission or rubric version")
    for payload in (submission, report):
        if (payload.get("curriculum_id") != CURRICULUM_ID or payload.get("profile") != profile
                or payload.get("split") not in SPLITS):
            raise ValueError("Evaluation identity mismatch")
    if submission["split"] != report["split"]:
        raise ValueError("Evaluation split mismatch")
    envelope = {"version": 1, "scheme": SCHEME, "profile": profile, "curriculum_id": CURRICULUM_ID,
                "split": submission["split"], "rubric_version": 1,
                "submission_sha256": hashlib.sha256(submission_raw).hexdigest(),
                "report_sha256": hashlib.sha256(report_raw).hexdigest(), "context": _context(context)}
    encoded = json.dumps(envelope, sort_keys=True, ensure_ascii=True,
                         separators=(",", ":"), allow_nan=False).encode("ascii")
    envelope["binding_sha256"] = hashlib.sha256(SCHEME.encode("ascii") + b"\0" + encoded).hexdigest()
    if len(json.dumps(envelope, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")) > CONTEXT_LIMIT:
        raise ValueError("Evaluation context envelope exceeds 100000 bytes")
    return envelope


def require_evaluation_context(profile: str, submission_raw: bytes, report_raw: bytes,
                               expected: dict, *, context: dict) -> dict:
    """Compare candidate bytes/context to an independently retained envelope.

    Return a detached matching envelope, never a permission or completion flag.
    Replacing both the candidate and expected envelope bypasses comparison.
    """
    if (type(expected) is not dict or set(expected) != _FIELDS
            or type(expected["version"]) is not int or expected["version"] != 1
            or type(expected["rubric_version"]) is not int or expected["rubric_version"] != 1):
        raise ValueError("Invalid expected evaluation context envelope")
    _context(expected["context"])
    actual = bind_evaluation_context(profile, submission_raw, report_raw, context=context)
    # Canonical JSON comparison also distinguishes boolean and integer values.
    try:
        wanted = json.dumps(expected, sort_keys=True, ensure_ascii=True,
                            separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Invalid expected evaluation context envelope") from None
    if len(wanted.encode("ascii")) > CONTEXT_LIMIT or wanted != json.dumps(
            actual, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False):
        raise ValueError("Evaluation context binding conflict")
    return actual


def decode_evaluation_context(profile: str, raw: bytes) -> dict:
    """Decode a bounded retained envelope without reading files or payloads.

    Check v1 shape, profile and internal digest only. The caller must still use
    require_evaluation_context against candidate bytes and declared context.
    A self-consistent envelope does not establish authenticity or permission.
    Keep the original raw bytes separately; this function never rewrites them.
    """
    try:
        if type(profile) is not str or profile not in PROFILES:
            raise ValueError("Choose a configured profile")
        envelope = _object(raw)
        if (set(envelope) != _FIELDS
                or type(envelope["version"]) is not int or envelope["version"] != 1
                or type(envelope["rubric_version"]) is not int or envelope["rubric_version"] != 1
                or envelope["scheme"] != SCHEME or envelope["profile"] != profile
                or envelope["curriculum_id"] != CURRICULUM_ID
                or envelope["split"] not in SPLITS):
            raise ValueError("Invalid envelope identity, version or shape")
        envelope["context"] = _context(envelope["context"])
        for field in ("submission_sha256", "report_sha256", "binding_sha256"):
            value = envelope[field]
            if (type(value) is not str or len(value) != 64
                    or any(char not in "0123456789abcdef" for char in value)):
                raise ValueError("Invalid envelope digest")
        encoded = json.dumps(envelope, sort_keys=True, ensure_ascii=True,
                             separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(encoded) > CONTEXT_LIMIT:
            raise ValueError("Canonical envelope exceeds byte limit")
        body = {key: value for key, value in envelope.items() if key != "binding_sha256"}
        encoded_body = json.dumps(body, sort_keys=True, ensure_ascii=True,
                                  separators=(",", ":"), allow_nan=False).encode("ascii")
        digest = hashlib.sha256(SCHEME.encode("ascii") + b"\0" + encoded_body).hexdigest()
        if envelope["binding_sha256"] != digest:
            raise ValueError("Envelope digest conflict")
        return envelope
    except (ValueError, RecursionError):
        # Deliberately omit private source text and internal parsing diagnostics.
        raise ValueError("Invalid, ambiguous or mismatched evaluation context envelope") from None


def inspect_evaluation_context(profile: str, submission_raw: bytes, report_raw: bytes,
                               expected_raw: bytes, *, context: dict) -> dict:
    """Decode the retained reference before parsing candidate payloads; no I/O.

    Return only a completed byte/context comparison. Refusal leaves wider task
    outcomes unknown. Matching is not grading, authenticity or permission.
    """
    try:
        expected = decode_evaluation_context(profile, expected_raw)
        return require_evaluation_context(profile, submission_raw, report_raw,
                                          expected, context=context)
    except ValueError:
        raise ValueError("Invalid or conflicting evaluation context inspection") from None


def check_evaluation_report(profile: str, submission_raw: bytes, report_raw: bytes, *, split: str) -> dict:
    """Compare a report with unchanged regrading; no byte binding, I/O or storage.

    Return an explicit Boolean report_consistent, even for low-scoring answers.
    Invalid input/identity raises; a well-formed conflicting report returns False.
    Agreement is not authenticity, independent understanding or permission.
    """
    try:
        if type(profile) is not str or profile not in PROFILES or type(split) is not str or split not in SPLITS:
            raise ValueError("Invalid requested identity")
        submission, report = _object(submission_raw), _object(report_raw)
        expected = grade(submission, profile=profile, split=split)
        if (report.get("profile") != profile or report.get("split") != split
                or report.get("curriculum_id") != CURRICULUM_ID
                or type(report.get("rubric_version")) is not int or report["rubric_version"] != 1):
            raise ValueError("Invalid report identity")
        # Sorted JSON ignores object key order but preserves list order and
        # Boolean/integer/float distinctions that ordinary dict equality loses.
        def canonical(value):
            return json.dumps(value, sort_keys=True, ensure_ascii=True,
                              separators=(",", ":"), allow_nan=False)
        consistent = canonical(report) == canonical(expected)
        return {"version": 1, "curriculum_id": CURRICULUM_ID, "rubric_version": 1,
                "profile": profile, "split": split, "report_consistent": consistent,
                "scope": "agreement_with_current_grader_only"}
    except (ValueError, RecursionError):
        raise ValueError("Invalid evaluation report check") from None

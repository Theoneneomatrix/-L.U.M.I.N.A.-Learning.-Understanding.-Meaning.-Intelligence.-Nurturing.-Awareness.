"""Pure comparisons of saved attempts against the current offline rubric."""
from __future__ import annotations

import json

from .evaluation_context import bind_evaluation_context, check_evaluation_report


def compare_evaluation_attempts(profile: str, before_submission_raw: bytes,
                                before_report_raw: bytes, after_submission_raw: bytes,
                                after_report_raw: bytes, *, split: str,
                                before_context: dict, after_context: dict) -> dict:
    """Validate both reports before comparing; no I/O, persistence or model calls.

    Reject invalid/incompatible or inconsistent reports. Compare declared context
    separately from byte identity and scored decisions. Neither agreement nor a
    positive delta establishes authentic context, understanding or learning.
    Unexpected checker failures propagate rather than becoming a zero delta.
    """
    try:
        attempts = []
        for submission, report, context in (
                (before_submission_raw, before_report_raw, before_context),
                (after_submission_raw, after_report_raw, after_context)):
            checked = check_evaluation_report(profile, submission, report, split=split)
            if checked["report_consistent"] is not True:
                raise ValueError("Inconsistent report")
            envelope = bind_evaluation_context(profile, submission, report, context=context)
            # The checker has already bounded, decoded and validated these bytes.
            attempts.append((json.loads(report), envelope))
    except ValueError:
        raise ValueError("Invalid or incompatible evaluation comparison") from None

    (before, before_binding), (after, after_binding) = attempts
    changes = []
    for old, new in zip(before["decisions"], after["decisions"], strict=True):
        if old != new:
            changes.append({"case_id": old["case_id"], "question_id": old["question_id"],
                            "before_answer": old["answer"], "after_answer": new["answer"],
                            "before_correct": old["correct"], "after_correct": new["correct"]})
    return {"version": 1, "profile": profile, "split": split,
            "curriculum_id": before["curriculum_id"], "rubric_version": before["rubric_version"],
            "scope": "current_rubric_score_comparison_only",
            "before_correct": before["correct"], "after_correct": after["correct"],
            "total": before["total"], "correct_delta": after["correct"] - before["correct"],
            "score_delta": after["score"] - before["score"],
            "before_missing": before["missing"], "after_missing": after["missing"],
            "decision_changes": changes,
            "identity": {"submission_bytes_equal": before_submission_raw == after_submission_raw,
                         "report_bytes_equal": before_report_raw == after_report_raw,
                         "declared_context_equal": before_binding["context"] == after_binding["context"],
                         "before_binding_sha256": before_binding["binding_sha256"],
                         "after_binding_sha256": after_binding["binding_sha256"]}}

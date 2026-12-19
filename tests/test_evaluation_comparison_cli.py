import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion import evaluation_comparison as comparison
from lumina_orion.curriculum import CURRICULUM_ID, grade
from lumina_orion.memory import PROFILES


class EvaluationComparisonCommandTests(unittest.TestCase):
    def fixture(self, root, profile="orion", split="evaluation"):
        case = "p-origins" if split == "practice" else "e-origins"
        context = dict(prompt_version="invented:1", source_versions=[],
                       exposure="disclosed", assistance="unknown")
        for side, answer in (("before", "three"), ("after", "one" if split == "practice" else "two")):
            sub = dict(version=1, curriculum_id=CURRICULUM_ID, profile=profile,
                       split=split, answers={case: dict(origins=answer, independent="no")})
            for kind, value in (("submission", sub), ("report", grade(sub, profile=profile, split=split)),
                                ("context", context)):
                (root / f"{side}-{kind}").write_text(json.dumps(value), encoding="utf-8")
        (root / "original").write_bytes(b"invented original; do not replace")

    def arguments(self, root, profile="orion", split="evaluation"):
        return [profile, "--split", split, *[arg for side in ("before", "after")
                for kind in ("submission", "report", "context")
                for arg in (f"--{side}-{kind}", str(root / f"{side}-{kind}"))]]

    def snapshot(self, root):
        return {p.name: p.read_bytes() for p in root.iterdir()}

    def run_command(self, root, profile="orion", split="evaluation", accepted=True):
        original = self.snapshot(root)
        proc = subprocess.run([sys.executable, "-m", "lumina_orion.evaluation_comparison",
                               *self.arguments(root, profile, split)],
                              capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0 if accepted else 2, proc.stderr)
        if accepted:
            self.assertEqual(proc.stderr, b"")
        else:
            self.assertEqual(proc.stdout, b"")
            self.assertEqual(proc.stderr, b"Evaluation comparison refused: invalid, unreadable or incompatible inputs\n")
        self.assertEqual(self.snapshot(root), original)
        return proc.stdout

    def test_restart_known_scores_and_foreign_profiles_all_splits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                for split in ("practice", "evaluation"):
                    self.fixture(root, profile, split)
                    first = self.run_command(root, profile, split)
                    result = json.loads(first)
                    self.assertEqual((result["before_correct"], result["after_correct"],
                                      result["total"], result["correct_delta"],
                                      result["before_missing"], result["after_missing"]), (1, 2, 9, 1, 7, 7))
                    self.assertEqual(len(result["decision_changes"]), 1)
                    self.assertEqual(result["scope"], "current_rubric_score_comparison_only")
                    self.assertEqual(first, self.run_command(root, profile, split))
                    for foreign in PROFILES:
                        if foreign != profile:
                            self.run_command(root, foreign, split, accepted=False)

    def test_each_input_refuses_ambiguous_invalid_and_oversized_bytes(self):
        variants = (b"", b"[]", b"{", b"\xff", b" " * 100001,
                    b'{"x":1,"x":2}', b'{"nested":{"x":1,"x":2}}',
                    b'{"x":NaN}', b'{"x":1e999}')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            for side in ("before", "after"):
                for kind in ("submission", "report", "context"):
                    path = root / f"{side}-{kind}"
                    original = path.read_bytes()
                    for invalid in variants:
                        path.write_bytes(invalid)
                        self.run_command(root, accepted=False)
                    path.write_bytes(original)

    def test_inconsistent_report_context_and_split_refuse_then_recover(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            baseline = self.run_command(root)
            for side in ("before", "after"):
                for kind, change in (("report", {"correct": 9}),
                                     ("context", {"assistance": "unsupported"})):
                    path = root / f"{side}-{kind}"
                    original = path.read_bytes()
                    path.write_text(json.dumps(dict(json.loads(original), **change)), encoding="utf-8")
                    self.run_command(root, accepted=False)
                    path.write_bytes(original)
            self.run_command(root, split="practice", accepted=False)
            self.assertEqual(baseline, self.run_command(root))
            (root / "after-report").unlink()
            self.run_command(root, accepted=False)

    def test_complete_arguments_required_before_reading(self):
        with patch.object(comparison, "_read") as read, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                comparison.main(["orion", "--split", "evaluation"])
            self.assertEqual(error.exception.code, 2)
            read.assert_not_called()

    def test_reads_are_bounded_and_exact_limit_is_allowed(self):
        for length, accepted in ((100000, True), (200000, False)):
            stream = io.BytesIO(b" " * length)
            with patch("builtins.open", return_value=contextlib.nullcontext(stream)):
                if accepted:
                    self.assertEqual(len(comparison._read("invented")), 100000)
                else:
                    with self.assertRaises(ValueError): comparison._read("invented")
                self.assertEqual(stream.tell(), min(length, 100001))

    def test_unexpected_checker_failure_never_prints_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = io.StringIO()
            with patch.object(comparison, "check_evaluation_report", side_effect=RuntimeError("unavailable")), \
                    contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, "unavailable"):
                    comparison.main(self.arguments(root))
            self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

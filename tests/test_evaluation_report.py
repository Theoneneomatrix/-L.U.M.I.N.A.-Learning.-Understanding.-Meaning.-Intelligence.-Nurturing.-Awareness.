import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion import evaluation_context as ec
from lumina_orion.curriculum import CURRICULUM_ID, grade
from lumina_orion.memory import PROFILES


class EvaluationReportTests(unittest.TestCase):
    def fixture(self, profile="orion", split="evaluation"):
        case = "p-origins" if split == "practice" else "e-origins"
        sub = dict(version=1, curriculum_id=CURRICULUM_ID, profile=profile, split=split,
                   answers={case: dict(origins="three", independent="no")})
        report = grade(sub, profile=profile, split=split)
        self.assertEqual((report["correct"], report["total"], report["missing"]), (1, 9, 7))
        return json.dumps(sub).encode(), json.dumps(report).encode()

    def test_profiles_splits_low_scores_equivalent_json_and_detached_results(self):
        for profile in PROFILES:
            for split in ("practice", "evaluation"):
                sub, raw = self.fixture(profile, split)
                original = bytes(raw)
                result = ec.check_evaluation_report(profile, sub, raw, split=split)
                self.assertIs(result["report_consistent"], True)
                reordered = json.dumps(json.loads(raw), sort_keys=True, indent=2).encode()
                self.assertEqual(ec.check_evaluation_report(profile, sub, reordered, split=split), result)
                result["report_consistent"] = False
                self.assertIs(ec.check_evaluation_report(profile, sub, raw, split=split)["report_consistent"], True)
                self.assertEqual(raw, original)

    def test_altered_scores_decisions_shapes_and_numeric_types_are_inconsistent(self):
        sub, raw = self.fixture()
        base = json.loads(raw)
        variants = []
        for field, value in (("correct", 9), ("total", 8), ("missing", 0), ("score", 1.0),
                             ("correct", True), ("correct", 1.0), ("extra", "private-sentinel")):
            variants.append(dict(base, **{field: value}))
        for field, value in (("correct", 0), ("correct", True), ("expected", "three"), ("answer", "two")):
            altered = copy.deepcopy(base)
            altered["decisions"][0][field] = value
            variants.append(altered)
        variants.append({k: v for k, v in base.items() if k != "decisions"})
        variants.append(dict(base, decisions=list(reversed(base["decisions"]))))
        for report in variants:
            with self.subTest(report=report):
                before = copy.deepcopy(report)
                self.assertIs(ec.check_evaluation_report("orion", sub, json.dumps(report).encode(),
                                                       split="evaluation")["report_consistent"], False)
                self.assertEqual(report, before)

    def test_invalid_payloads_identities_and_unexpected_failures_are_not_false_results(self):
        sub, raw = self.fixture()
        for invalid in (b"", b"[]", b"{broken", b"\xff", b" " * 100001,
                        raw[:-1] + b',"score":1}', raw[:-1] + b',"score":NaN}',
                        raw[:-1] + b',"score":1e999}'):
            for left, right in ((invalid, raw), (sub, invalid)):
                with self.assertRaisesRegex(ValueError, "^Invalid evaluation report check$"):
                    ec.check_evaluation_report("orion", left, right, split="evaluation")
        self.assertIs(ec.check_evaluation_report("orion", sub.ljust(100000), raw.ljust(100000),
                                                split="evaluation")["report_consistent"], True)
        for profile in PROFILES:
            for other in PROFILES:
                if other != profile:
                    left, right = self.fixture(other)
                    with self.assertRaises(ValueError):
                        ec.check_evaluation_report(profile, left, right, split="evaluation")
        for profile, split in (([], "evaluation"), ("orion", []), ("orion", "other")):
            with self.assertRaises(ValueError):
                ec.check_evaluation_report(profile, sub, raw, split=split)
        for field, value in (("rubric_version", True), ("profile", "theo"), ("split", "practice")):
            with self.assertRaises(ValueError):
                ec.check_evaluation_report("orion", sub, json.dumps(dict(json.loads(raw), **{field: value})).encode(),
                                           split="evaluation")
        with patch.object(ec, "grade", side_effect=RuntimeError("probe")):
            with self.assertRaisesRegex(RuntimeError, "probe"):
                ec.check_evaluation_report("orion", sub, raw, split="evaluation")

    def test_replacing_byte_reference_does_not_make_forged_report_consistent(self):
        sub, raw = self.fixture()
        forged = json.dumps(dict(json.loads(raw), correct=9, score=1.0, missing=0)).encode()
        context = dict(prompt_version="fixture:1", source_versions=[], exposure="disclosed", assistance="provided")
        reference = json.dumps(ec.bind_evaluation_context("orion", sub, forged, context=context)).encode()
        self.assertIsInstance(ec.inspect_evaluation_context("orion", sub, forged, reference, context=context), dict)
        self.assertIs(ec.check_evaluation_report("orion", sub, forged, split="evaluation")["report_consistent"], False)

    def test_fresh_process_match_conflict_and_foreign_refusal_preserve_originals(self):
        code = '''
import json,pathlib,sys
from lumina_orion.evaluation_context import check_evaluation_report
p=pathlib.Path(sys.argv[1])
try:
    result=check_evaluation_report(sys.argv[2],(p/'submission').read_bytes(),
        (p/sys.argv[3]).read_bytes(),split='evaluation')
except ValueError:
    sys.exit(2)
print(json.dumps(result,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                sub, raw = self.fixture(profile)
                forged = json.dumps(dict(json.loads(raw), correct=9, score=1.0)).encode()
                files = dict(submission=sub, report=raw, forged=forged, original_note=b"Invented original")
                for name, data in files.items():
                    (root / name).write_bytes(data)

                def run(label, filename, expected):
                    result = subprocess.run([sys.executable, "-c", code, str(root), label, filename],
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 2 if expected is None else 0)
                    self.assertEqual(result.stderr, b"")
                    if expected is None:
                        self.assertEqual(result.stdout, b"")
                    else:
                        self.assertIs(json.loads(result.stdout)["report_consistent"], expected)
                        self.assertEqual(json.loads(result.stdout)["profile"], profile)
                    self.assertEqual({p.name for p in root.iterdir()}, set(files))
                    for name, data in files.items():
                        self.assertEqual((root / name).read_bytes(), data)
                    return result.stdout

                self.assertEqual(run(profile, "report", True), run(profile, "report", True))
                self.assertEqual(run(profile, "forged", False), run(profile, "forged", False))
                for other in PROFILES:
                    if other != profile:
                        run(other, "report", None)


if __name__ == "__main__":
    unittest.main()

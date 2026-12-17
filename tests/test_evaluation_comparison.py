import copy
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


class EvaluationComparisonTests(unittest.TestCase):
    def fixture(self, profile="orion", split="evaluation"):
        case = "p-origins" if split == "practice" else "e-origins"
        before = dict(version=1, curriculum_id=CURRICULUM_ID, profile=profile,
                      split=split, answers={case: dict(origins="three", independent="no")})
        after = copy.deepcopy(before)
        after["answers"][case]["origins"] = "one" if split == "practice" else "two"
        raws = []
        for sub in (before, after):
            raws.extend((json.dumps(sub).encode(), json.dumps(grade(sub, profile=profile, split=split)).encode()))
        return raws

    def context(self):
        return dict(prompt_version="synthetic:1", source_versions=[], exposure="disclosed", assistance="unknown")

    def compare(self, raws, profile="orion", split="evaluation", **contexts):
        return comparison.compare_evaluation_attempts(profile, *raws, split=split,
                    before_context=contexts.get("before_context", self.context()),
                    after_context=contexts.get("after_context", self.context()))

    def test_scores_decisions_and_reverse_direction_all_profiles_splits(self):
        for profile in PROFILES:
            for split in ("practice", "evaluation"):
                raws = self.fixture(profile, split)
                result = self.compare(raws, profile, split)
                self.assertEqual((result["before_correct"], result["after_correct"], result["total"],
                                  result["correct_delta"], result["before_missing"], result["after_missing"]),
                                 (1, 2, 9, 1, 7, 7))
                self.assertAlmostEqual(result["score_delta"], 1 / 9)
                self.assertEqual(result["decision_changes"], [{"case_id": "p-origins" if split == "practice" else "e-origins",
                    "question_id": "origins", "before_answer": "three", "after_answer": "one" if split == "practice" else "two",
                    "before_correct": False, "after_correct": True}])
                self.assertTrue(result["identity"]["declared_context_equal"])
                self.assertEqual(self.compare(raws[2:] + raws[:2], profile, split)["correct_delta"], -1)
                result["decision_changes"].clear()
                self.assertEqual(len(self.compare(raws, profile, split)["decision_changes"]), 1)

    def test_equal_answers_distinguish_serialization_context_and_changed_wrong_answers(self):
        raws = self.fixture()
        same = [*raws[:2], *raws[:2]]
        control = self.compare(same)
        self.assertEqual((control["correct_delta"], control["decision_changes"]), (0, []))
        self.assertTrue(control["identity"]["submission_bytes_equal"])
        changed = dict(self.context(), assistance="provided")
        same[2:] = [json.dumps(json.loads(raw), sort_keys=True, indent=2).encode() for raw in same[2:]]
        result = self.compare(same, after_context=changed)
        self.assertEqual((result["correct_delta"], result["decision_changes"]), (0, []))
        self.assertEqual([result["identity"][k] for k in ("submission_bytes_equal", "report_bytes_equal", "declared_context_equal")], [False]*3)
        self.assertEqual(changed, dict(self.context(), assistance="provided"))
        sub = json.loads(raws[0]); sub["answers"]["e-origins"]["origins"] = "two"
        sub["answers"]["e-origins"]["independent"] = "yes"
        result = self.compare(raws[:2] + [json.dumps(sub).encode(), json.dumps(grade(sub, profile="orion", split="evaluation")).encode()])
        self.assertEqual(result["correct_delta"], 0)
        self.assertEqual(len(result["decision_changes"]), 2)
        self.assertEqual(result["scope"], "current_rubric_score_comparison_only")

    def test_invalid_and_incompatible_inputs_refuse_without_results(self):
        raws = self.fixture()
        variants = [b"", b"[]", b"{broken", b"\xff", b" "*100001,
                    raws[1][:-1] + b',"score":1}', raws[1][:-1] + b',"score":NaN}']
        for index in range(4):
            for invalid in variants:
                supplied = list(raws); supplied[index] = invalid
                with self.assertRaisesRegex(ValueError, "^Invalid or incompatible evaluation comparison$"):
                    self.compare(supplied)
        for index in (1, 3):
            for field, value in (("correct", 9), ("rubric_version", 2), ("rubric_version", True),
                                 ("curriculum_id", "other"), ("profile", "theo"), ("split", "practice")):
                supplied = list(raws); supplied[index] = json.dumps(dict(json.loads(supplied[index]), **{field:value})).encode()
                with self.assertRaises(ValueError): self.compare(supplied)
        with self.assertRaises(ValueError): self.compare(raws, after_context={})
        with patch.object(comparison, "check_evaluation_report", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"): self.compare(raws)

    def test_missing_answer_transition_is_retained(self):
        raws = self.fixture(); sub = json.loads(raws[2]); sub["answers"]["e-origins"].pop("independent")
        raws[2:] = [json.dumps(sub).encode(), json.dumps(grade(sub, profile="orion", split="evaluation")).encode()]
        result = self.compare(raws)
        self.assertEqual((result["before_missing"], result["after_missing"], result["correct_delta"]), (7,8,0))
        self.assertIsNone(result["decision_changes"][1]["after_answer"])

    def test_fresh_restarts_foreign_refusal_and_preservation(self):
        code = '''
import json,pathlib,sys
from lumina_orion.evaluation_comparison import compare_evaluation_attempts
p=pathlib.Path(sys.argv[1]); context=json.loads((p/'context').read_bytes())
try:
 result=compare_evaluation_attempts(sys.argv[2], *[(p/n).read_bytes() for n in
 ('before-sub','before-report','after-sub',sys.argv[3])], split='evaluation',
 before_context=context,after_context=context)
except ValueError: sys.exit(2)
print(json.dumps(result,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                raws = self.fixture(profile)
                files = dict(zip(("before-sub","before-report","after-sub","after-report"), raws))
                files.update(context=json.dumps(self.context()).encode(), forged=b'{}', original_note=b'invented original')
                for name, raw in files.items(): (root/name).write_bytes(raw)
                def run(label, filename, accepted):
                    proc = subprocess.run([sys.executable,"-c",code,str(root),label,filename],capture_output=True,timeout=10)
                    self.assertEqual(proc.returncode, 0 if accepted else 2)
                    self.assertEqual(proc.stderr,b'')
                    if not accepted: self.assertEqual(proc.stdout,b'')
                    self.assertEqual({p.name:p.read_bytes() for p in root.iterdir()},files)
                    return proc.stdout
                first = run(profile,"after-report",True)
                self.assertEqual(json.loads(first)["correct_delta"],1)
                self.assertEqual(first,run(profile,"after-report",True))
                self.assertEqual(run(profile,"forged",False),run(profile,"forged",False))
                for foreign in PROFILES:
                    if foreign != profile: run(foreign,"after-report",False)


if __name__ == "__main__":
    unittest.main()

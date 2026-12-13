import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lumina_orion.curriculum import CURRICULUM_ID, grade
from lumina_orion.evaluation_context import bind_evaluation_context
from lumina_orion.memory import PROFILES


class EvaluationGraderIntegrationTests(unittest.TestCase):
    def test_real_report_restart_preserves_errors_and_distinguishes_replacement(self):
        # Explicit answers reviewed against the public evaluation scenarios.
        # Two wrong decisions and two omitted decisions must survive inspection.
        answers = {
            "e-classify": {"hypothesis": "evidence", "sound": "evidence",
                           "memory": "remembered_claim"},
            "e-origins": {"origins": "three", "independent": "no"},
            "e-missing": {"status": "partial", "second_claim": "unsupported"},
        }
        context = dict(prompt_version="integration-fixture:1", source_versions=[],
                       exposure="disclosed", assistance="provided")
        code = '''
import json,pathlib,sys
from lumina_orion.curriculum import grade
from lumina_orion.evaluation_context import inspect_evaluation_context
root=pathlib.Path(sys.argv[1])
profile,report_name,reference_name=sys.argv[2:]
submission=(root/'submission').read_bytes()
report=(root/report_name).read_bytes()
try:
    envelope=inspect_evaluation_context(profile,submission,report,
        (root/reference_name).read_bytes(),context=json.loads((root/'context').read_bytes()))
except ValueError:
    sys.exit(2)
# Regrading is an independent observation, not part of byte inspection.
regraded=grade(json.loads(submission),profile=profile,split='evaluation')
print(json.dumps(dict(envelope=envelope,report=json.loads(report),regraded=regraded),sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                with self.subTest(profile=profile):
                    submission = dict(version=1, curriculum_id=CURRICULUM_ID,
                                      profile=profile, split="evaluation", answers=copy.deepcopy(answers))
                    before = copy.deepcopy(submission)
                    report = grade(submission, profile=profile, split="evaluation")
                    self.assertEqual(submission, before)
                    self.assertEqual((report["correct"], report["total"], report["missing"]), (5, 9, 2))
                    self.assertEqual(report["score"], 5 / 9)
                    wrong = [(d["case_id"], d["question_id"]) for d in report["decisions"]
                             if d["answer"] is not None and not d["correct"]]
                    missing = [(d["case_id"], d["question_id"]) for d in report["decisions"]
                               if d["answer"] is None]
                    self.assertEqual(wrong, [("e-classify", "hypothesis"), ("e-origins", "origins")])
                    self.assertEqual(missing, [("e-correction", "count"), ("e-correction", "old_status")])
                    sub_raw, rep_raw = json.dumps(submission).encode(), json.dumps(report).encode()
                    bound = bind_evaluation_context(profile, sub_raw, rep_raw, context=context)
                    altered = copy.deepcopy(report)
                    altered.update(correct=9, missing=0, score=1.0)
                    altered_raw = json.dumps(altered).encode()
                    replacement = bind_evaluation_context(profile, sub_raw, altered_raw, context=context)
                    files = dict(submission=sub_raw, report=rep_raw,
                                 reference=json.dumps(bound).encode(),
                                 altered_report=altered_raw,
                                 replaced_reference=json.dumps(replacement).encode(),
                                 context=json.dumps(context).encode(),
                                 original_note=b"Invented original; never revised by inspection")
                    for name, raw in files.items():
                        (root / name).write_bytes(raw)

                    def run(label, report_name="report", reference_name="reference", expected=None):
                        result = subprocess.run([sys.executable, "-c", code, str(root), label,
                                                 report_name, reference_name],
                                                capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0 if expected is not None else 2)
                        self.assertEqual(result.stderr, b"")
                        if expected is None:
                            self.assertEqual(result.stdout, b"")
                        else:
                            self.assertEqual(json.loads(result.stdout), expected)
                        self.assertEqual({p.name for p in root.iterdir()}, set(files))
                        for name, raw in files.items():
                            self.assertEqual((root / name).read_bytes(), raw)
                        return result.stdout

                    expected = dict(envelope=bound, report=report, regraded=report)
                    self.assertEqual(run(profile, expected=expected), run(profile, expected=expected))
                    for other in PROFILES:
                        if other != profile:
                            run(other)
                    # Score edits fail against the independently retained original.
                    run(profile, report_name="altered_report")
                    # Replacing both report and reference passes byte comparison,
                    # even though the unchanged real grader still returns 5/9.
                    replaced = dict(envelope=replacement, report=altered, regraded=report)
                    self.assertEqual(run(profile, "altered_report", "replaced_reference", replaced),
                                     run(profile, "altered_report", "replaced_reference", replaced))
                    run(profile, expected=expected)


if __name__ == "__main__":
    unittest.main()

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


class CombinedEvaluationRestartTests(unittest.TestCase):
    def test_restart_keeps_byte_inspection_consistency_and_unavailability_separate(self):
        answers = {
            "e-classify": {"hypothesis": "evidence", "sound": "evidence",
                           "memory": "remembered_claim"},
            "e-origins": {"origins": "three", "independent": "no"},
            "e-missing": {"status": "partial", "second_claim": "unsupported"},
        }
        context = dict(prompt_version="combined-restart-fixture:1", source_versions=[],
                       exposure="disclosed", assistance="provided")
        code = '''
import json,pathlib,sys
from unittest.mock import patch
from lumina_orion import evaluation_context as ec
root=pathlib.Path(sys.argv[1])
profile,report_name,reference_name,mode=sys.argv[2:]
submission=(root/'submission').read_bytes()
report=(root/report_name).read_bytes()
observation=dict(byte_state='rejected',report_state='not_run',report_consistent=None)
with patch.object(ec,'check_evaluation_report',wraps=ec.check_evaluation_report) as checker:
    try:
        envelope=ec.inspect_evaluation_context(profile,submission,report,
            (root/reference_name).read_bytes(),context=json.loads((root/'context').read_bytes()))
    except ValueError:
        assert checker.call_count==0
    else:
        observation.update(byte_state='matched',envelope=envelope,report=json.loads(report))
        if mode=='failure':
            with patch.object(ec,'grade',side_effect=RuntimeError('injected checker failure')) as grader:
                try:
                    checker(profile,submission,report,split='evaluation')
                except RuntimeError:
                    observation['report_state']='unavailable'
                else:
                    raise AssertionError('checker swallowed injected failure')
                assert grader.call_count==1
        else:
            result=checker(profile,submission,report,split='evaluation')
            assert type(result['report_consistent']) is bool
            observation.update(report_state='completed',report_consistent=result['report_consistent'])
        assert checker.call_count==1
    observation['checker_calls']=checker.call_count
print(json.dumps(observation,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                with self.subTest(profile=profile):
                    submission = dict(version=1, curriculum_id=CURRICULUM_ID, profile=profile,
                                      split="evaluation", answers=copy.deepcopy(answers))
                    report = grade(submission, profile=profile, split="evaluation")
                    # Expectations come from the public scenarios, not another call to grade().
                    self.assertEqual((report["correct"], report["total"], report["missing"]), (5, 9, 2))
                    self.assertEqual(report["score"], 5 / 9)
                    self.assertEqual([(d["case_id"], d["question_id"]) for d in report["decisions"]
                                      if d["answer"] is not None and not d["correct"]],
                                     [("e-classify", "hypothesis"), ("e-origins", "origins")])
                    self.assertEqual([(d["case_id"], d["question_id"]) for d in report["decisions"]
                                      if d["answer"] is None],
                                     [("e-correction", "count"), ("e-correction", "old_status")])
                    sub_raw, rep_raw = json.dumps(submission).encode(), json.dumps(report).encode()
                    bound = bind_evaluation_context(profile, sub_raw, rep_raw, context=context)
                    forged = dict(report, correct=9, missing=0, score=1.0)
                    forged_raw = json.dumps(forged).encode()
                    replacement = bind_evaluation_context(profile, sub_raw, forged_raw, context=context)
                    files = dict(submission=sub_raw, report=rep_raw, forged=forged_raw,
                                 reference=json.dumps(bound).encode(),
                                 replaced_reference=json.dumps(replacement).encode(),
                                 context=json.dumps(context).encode(), original_note=b"Invented original",
                                 earlier_destination=b"Earlier destination must remain unchanged")
                    for name, raw in files.items():
                        (root / name).write_bytes(raw)

                    def run(label, expected, report_name="report", reference_name="reference", mode="normal"):
                        result = subprocess.run([sys.executable, "-c", code, str(root), label,
                                                 report_name, reference_name, mode],
                                                capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr.decode())
                        self.assertEqual(result.stderr, b"")
                        self.assertEqual(json.loads(result.stdout), expected)
                        self.assertEqual({p.name for p in root.iterdir()}, set(files))
                        for name, raw in files.items():
                            self.assertEqual((root / name).read_bytes(), raw)
                        return result.stdout

                    good = dict(byte_state="matched", envelope=bound, report=report,
                                report_state="completed", report_consistent=True, checker_calls=1)
                    refused = dict(byte_state="rejected", report_state="not_run",
                                   report_consistent=None, checker_calls=0)
                    conflict = dict(good, envelope=replacement, report=forged, report_consistent=False)
                    unavailable = dict(good, report_state="unavailable", report_consistent=None)
                    self.assertEqual(run(profile, good), run(profile, good))
                    self.assertEqual(run(profile, refused, "forged"), run(profile, refused, "forged"))
                    self.assertEqual(run(profile, conflict, "forged", "replaced_reference"),
                                     run(profile, conflict, "forged", "replaced_reference"))
                    self.assertEqual(run(profile, unavailable, mode="failure"),
                                     run(profile, unavailable, mode="failure"))
                    for other in PROFILES:
                        if other != profile:
                            run(other, refused)
                    # A later normal restart must still use the original report and reference.
                    self.assertEqual(run(profile, good), run(profile, good))


if __name__ == "__main__":
    unittest.main()

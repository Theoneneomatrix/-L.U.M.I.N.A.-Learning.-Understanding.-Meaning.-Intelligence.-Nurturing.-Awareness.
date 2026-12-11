import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lumina_orion.curriculum import CURRICULUM_ID, grade
from lumina_orion.evaluation_context import bind_evaluation_context, require_evaluation_context
from lumina_orion.memory import PROFILES


class EvaluationContextTests(unittest.TestCase):
    def context(self):
        return {"prompt_version": "fixture-prompt:1", "source_versions": [
            {"locator": "fixture:instructions", "version": "1"},
            {"locator": "fixture:catalog", "version": "public-v1"}],
            "exposure": "disclosed", "assistance": "none_declared"}

    def payloads(self, profile="orion", split="evaluation"):
        # A deliberately incomplete invented attempt: one right and one wrong decision.
        answers = ({"e-origins": {"origins": "three", "independent": "no"}} if split == "evaluation"
                   else {"p-origins": {"origins": "three", "independent": "no"}})
        submission = {"version": 1, "curriculum_id": CURRICULUM_ID, "profile": profile,
                      "split": split, "answers": answers}
        report = grade(submission, profile=profile, split=split)
        self.assertEqual((report["correct"], report["missing"]), (1, 7))
        return json.dumps(submission).encode(), json.dumps(report).encode()

    def test_all_profiles_splits_preserve_inputs_and_return_detached_context(self):
        for profile in PROFILES:
            for split in ("practice", "evaluation"):
                with self.subTest(profile=profile, split=split):
                    submission, report = self.payloads(profile, split)
                    context = self.context(); original = copy.deepcopy(context)
                    bound = bind_evaluation_context(profile, submission, report, context=context)
                    self.assertEqual(bound["submission_sha256"], hashlib.sha256(submission).hexdigest())
                    self.assertEqual(bound["report_sha256"], hashlib.sha256(report).hexdigest())
                    self.assertEqual((bound["profile"], bound["split"]), (profile, split))
                    retained = copy.deepcopy(bound)
                    got = require_evaluation_context(profile, submission, report, bound, context=context)
                    got["context"]["source_versions"][0]["version"] = "changed"
                    self.assertEqual(bound, retained)
                    bound["context"]["source_versions"][0]["version"] = "local-change"
                    self.assertEqual(context, original)
                    self.assertEqual(self.payloads(profile, split), (submission, report))

    def test_foreign_profiles_and_mixed_identity_payloads_reject(self):
        for profile in PROFILES:
            sub, rep = self.payloads(profile)
            ctx = self.context(); bound = bind_evaluation_context(profile, sub, rep, context=ctx)
            for foreign in PROFILES:
                if foreign == profile:
                    continue
                foreign_sub, foreign_rep = self.payloads(foreign)
                with self.assertRaises(ValueError):
                    require_evaluation_context(foreign, sub, rep, bound, context=ctx)
                for left, right in ((sub, foreign_rep), (foreign_sub, rep)):
                    with self.assertRaises(ValueError):
                        bind_evaluation_context(profile, left, right, context=ctx)
        sub, _ = self.payloads(); _, practice_rep = self.payloads(split="practice")
        with self.assertRaises(ValueError):
            bind_evaluation_context("orion", sub, practice_rep, context=self.context())

    def test_exact_bytes_and_each_context_change_conflict_without_mutation(self):
        sub, rep = self.payloads(); ctx = self.context()
        bound = bind_evaluation_context("orion", sub, rep, context=ctx)
        original = copy.deepcopy(bound)
        variants = [((sub + b"\n"), rep, ctx), (sub, rep + b" ", ctx)]
        for field, value in (("prompt_version", "fixture-prompt:2"), ("exposure", "unknown"),
                             ("assistance", "provided"), ("source_versions", list(reversed(ctx["source_versions"]))),
                             ("source_versions", [{"locator": "fixture:catalog", "version": "2"}])):
            changed = {**ctx, field: value}; variants.append((sub, rep, changed))
        for left, right, context in variants:
            with self.assertRaises(ValueError):
                require_evaluation_context("orion", left, right, bound, context=context)
        self.assertEqual(bound, original)

    def test_missing_unknown_and_wrong_type_metadata_reject(self):
        sub, rep = self.payloads(); ctx = self.context()
        variants = [None, {}, {**ctx, "extra": "x"}, {**ctx, "prompt_version": " "},
                    {**ctx, "prompt_version": "\ud800"}, {**ctx, "prompt_version": "x" * 201},
                    {**ctx, "exposure": True}, {**ctx, "exposure": "independent"},
                    {**ctx, "assistance": []}, {**ctx, "source_versions": ()},
                    {**ctx, "source_versions": [{}]},
                    {**ctx, "source_versions": [{"locator": "x", "version": "1", "extra": 0}]},
                    {**ctx, "source_versions": [{"locator": "x", "version": "1"}] * 65},
                    {**ctx, "source_versions": [{"locator": "x" * 2000, "version": "y" * 200}] * 64}]
        for context in variants:
            with self.subTest(context=str(context)[:80]), self.assertRaises(ValueError):
                bind_evaluation_context("orion", sub, rep, context=context)
        for profile in (None, [], "unknown"):
            with self.assertRaises(ValueError):
                bind_evaluation_context(profile, sub, rep, context=ctx)
        empty = {**ctx, "source_versions": [], "exposure": "unknown", "assistance": "unknown"}
        self.assertEqual(bind_evaluation_context("orion", sub, rep, context=empty)["context"], empty)

    def test_bounded_strict_json_and_identity_versions(self):
        sub, rep = self.payloads(); ctx = self.context()
        invalid = [b"", sub.decode(), bytearray(sub), b" " * 100001, b"\xff", b"{}", b"[]",
                   b"[" * 1100, b'{"profile":"orion","profile":"orion"}',
                   sub.replace(b'"version": 1', b'"version": true'),
                   sub.replace(b'"version": 1', b'"version": 1.0'),
                   sub.replace(b'"version": 1', b'"version": 2'),
                   sub.replace(b'"answers": {', b'"unused": NaN, "answers": {'),
                   sub.replace(b'"answers": {', b'"unused": 1e400, "answers": {')]
        for value in invalid:
            with self.subTest(value=str(value)[:60]), self.assertRaises(ValueError):
                bind_evaluation_context("orion", value, rep, context=ctx)
        for field, value in (("rubric_version", True), ("rubric_version", 1.0), ("rubric_version", 2),
                             ("curriculum_id", "foreign"), ("split", "foreign")):
            changed = {**json.loads(rep), field: value}
            with self.assertRaises(ValueError):
                bind_evaluation_context("orion", sub, json.dumps(changed).encode(), context=ctx)
        at_limit = sub + b" " * (100000 - len(sub))
        self.assertNotEqual(bind_evaluation_context("orion", at_limit, rep, context=ctx)["submission_sha256"],
                            bind_evaluation_context("orion", sub, rep, context=ctx)["submission_sha256"])

    def test_tampered_or_invalid_expected_envelopes_reject(self):
        sub, rep = self.payloads(); ctx = self.context()
        bound = bind_evaluation_context("orion", sub, rep, context=ctx)
        variants = [None, {}, {**bound, "version": True}, {**bound, "rubric_version": True},
                    {**bound, "binding_sha256": "0" * 64}, {**bound, "extra": 1},
                    {**bound, "context": {**ctx, "assistance": "provided"}},
                    {**bound, "context": {**ctx, "source_versions": tuple(ctx["source_versions"])}},
                    {**bound, "context": {"nested": object()}}]
        for expected in variants:
            with self.assertRaises(ValueError):
                require_evaluation_context("orion", sub, rep, expected, context=ctx)

    def test_binding_does_not_regrade_or_authenticate_assertions(self):
        sub, rep = self.payloads(); ctx = self.context()
        altered_report = {**json.loads(rep), "correct": 9, "score": 1.0}
        forged = json.dumps(altered_report).encode()
        first = bind_evaluation_context("orion", sub, rep, context=ctx)
        with self.assertRaises(ValueError):
            require_evaluation_context("orion", sub, forged, first, context=ctx)
        # Replacing the independently retained reference defeats comparison: no authenticity claim.
        replacement = bind_evaluation_context("orion", sub, forged, context=ctx)
        self.assertEqual(require_evaluation_context("orion", sub, forged, replacement, context=ctx), replacement)

    def test_fresh_process_round_trip_and_conflicts_preserve_original_files(self):
        code = '''
import json,pathlib,sys
from lumina_orion.evaluation_context import require_evaluation_context
p=pathlib.Path(sys.argv[1])
try:
    result=require_evaluation_context(sys.argv[2],(p/'submission').read_bytes(),(p/'report').read_bytes(),
        json.loads((p/'manifest').read_bytes()),context=json.loads((p/'context').read_bytes()))
except ValueError:
    sys.exit(2)
print(json.dumps(result,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                sub, rep = self.payloads(profile); ctx = self.context()
                bound = bind_evaluation_context(profile, sub, rep, context=ctx)
                files = {"submission": sub, "report": rep, "manifest": json.dumps(bound).encode(),
                         "context": json.dumps(ctx).encode(), "original_note": b"invented original"}
                for name, raw in files.items(): (root / name).write_bytes(raw)
                command = [sys.executable, "-c", code, str(root), profile]
                first = subprocess.run(command, capture_output=True, timeout=10)
                second = subprocess.run(command, capture_output=True, timeout=10)
                self.assertEqual((first.returncode, second.returncode), (0, 0))
                self.assertEqual(first.stdout, second.stdout)
                self.assertEqual(json.loads(first.stdout), bound)
                self.assertEqual(first.stderr + second.stderr, b"")
                for name, raw in files.items(): self.assertEqual((root / name).read_bytes(), raw)
                (root / "submission").write_bytes(sub + b"\n")
                failed = subprocess.run(command, capture_output=True, timeout=10)
                self.assertEqual((failed.returncode, failed.stdout, failed.stderr), (2, b"", b""))
                for name, raw in files.items():
                    self.assertEqual((root / name).read_bytes(), raw + (b"\n" if name == "submission" else b""))
                self.assertEqual(set(p.name for p in root.iterdir()), set(files))


if __name__ == "__main__":
    unittest.main()

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion import evaluation_context as ec
from lumina_orion.curriculum import CURRICULUM_ID
from lumina_orion.memory import PROFILES


class EvaluationContextInspectTests(unittest.TestCase):
    def fixture(self, profile="orion", split="evaluation"):
        identity = dict(curriculum_id=CURRICULUM_ID, profile=profile, split=split)
        sub = json.dumps(dict(version=1, **identity)).encode()
        rep = json.dumps(dict(rubric_version=1, **identity)).encode()
        ctx = dict(prompt_version="fixture:1", source_versions=[],
                   exposure="unknown", assistance="unknown")
        bound = ec.bind_evaluation_context(profile, sub, rep, context=ctx)
        return sub, rep, ctx, bound, json.dumps(bound).encode()

    def test_all_profiles_splits_parse_reference_first_and_return_detached_match(self):
        for profile in PROFILES:
            for split in ("practice", "evaluation"):
                sub, rep, ctx, bound, raw = self.fixture(profile, split)
                before = copy.deepcopy(ctx)
                with patch.object(ec, "_object", wraps=ec._object) as parser:
                    result = ec.inspect_evaluation_context(profile, sub, rep, raw, context=ctx)
                self.assertEqual([call.args[0] for call in parser.call_args_list], [raw, sub, rep])
                self.assertEqual(result, bound)
                result["context"]["prompt_version"] = "changed"
                self.assertEqual(ctx, before)
                self.assertEqual(json.loads(raw), bound)

    def test_invalid_or_foreign_references_refuse_before_candidate_boundary(self):
        for profile in PROFILES:
            sub, rep, ctx, bound, raw = self.fixture(profile)
            references = [b"", b"{broken", b" " * 100001,
                          raw[:-1] + b',"version":1}',
                          json.dumps(dict(bound, version=True)).encode(),
                          json.dumps(dict(bound, binding_sha256="0" * 64)).encode()]
            references.extend(self.fixture(other)[4] for other in PROFILES if other != profile)
            for reference in references:
                with self.subTest(profile=profile, reference=reference[:30]):
                    with patch.object(ec, "bind_evaluation_context", side_effect=AssertionError(
                            "Candidate boundary must not run")) as candidate:
                        with patch.object(ec, "_object", wraps=ec._object) as parser:
                            with self.assertRaisesRegex(ValueError, "^Invalid or conflicting evaluation context inspection$"):
                                ec.inspect_evaluation_context(profile, sub, rep, reference, context=ctx)
                            parser.assert_called_once_with(reference)
                    candidate.assert_not_called()
            # Positive control: a valid reference reaches the same patched boundary.
            with patch.object(ec, "bind_evaluation_context", side_effect=RuntimeError("probe")) as candidate:
                with self.assertRaisesRegex(RuntimeError, "probe"):
                    ec.inspect_evaluation_context(profile, sub, rep, raw, context=ctx)
                candidate.assert_called_once()

    def test_candidate_failure_after_partial_parsing_never_returns_a_match(self):
        for profile in PROFILES:
            sub, rep, ctx, bound, raw = self.fixture(profile)
            original_parser = ec._object
            for failing in (sub, rep):
                events = []

                def parse(value):
                    result = original_parser(value)
                    events.append(value)
                    if value is failing:
                        raise ValueError("private-sentinel injected after parsing")
                    return result

                with patch.object(ec, "_object", side_effect=parse):
                    with self.assertRaises(ValueError) as caught:
                        ec.inspect_evaluation_context(profile, sub, rep, raw, context=ctx)
                self.assertEqual(str(caught.exception), "Invalid or conflicting evaluation context inspection")
                self.assertEqual(events, [raw, sub] if failing is sub else [raw, sub, rep])
                self.assertEqual(json.loads(raw), bound)

    def test_changed_bytes_context_and_candidate_identity_preserve_reference(self):
        sub, rep, ctx, bound, raw = self.fixture()
        foreign_sub, foreign_rep, _, _, _ = self.fixture("theo")
        for left, right, context in (
                (sub + b"\n", rep, ctx), (sub, rep + b"\n", ctx),
                (foreign_sub, rep, ctx), (sub, foreign_rep, ctx),
                (b'{"private-sentinel":', rep, ctx), (sub, b"[]", ctx),
                (sub, rep, dict(ctx, assistance="provided"))):
            before = copy.deepcopy(context)
            with self.assertRaises(ValueError) as caught:
                ec.inspect_evaluation_context("orion", left, right, raw, context=context)
            self.assertEqual(str(caught.exception), "Invalid or conflicting evaluation context inspection")
            self.assertEqual(context, before)
            self.assertEqual(json.loads(raw), bound)

    def test_fresh_process_inspection_preserves_files_on_success_and_refusal(self):
        code = '''
import json,pathlib,sys
from lumina_orion.evaluation_context import inspect_evaluation_context
p=pathlib.Path(sys.argv[1])
try:
    result=inspect_evaluation_context(sys.argv[2],(p/'submission').read_bytes(),
        (p/'report').read_bytes(),(p/'reference').read_bytes(),
        context=json.loads((p/'context').read_bytes()))
except ValueError:
    sys.exit(2)
print(json.dumps(result,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                sub, rep, ctx, bound, raw = self.fixture(profile)
                files = dict(submission=sub, report=rep, reference=raw,
                             context=json.dumps(ctx).encode(), original_note=b"invented original")
                for name, content in files.items(): (root / name).write_bytes(content)

                def run(label, success, originals):
                    result = subprocess.run([sys.executable, "-c", code, str(root), label],
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0 if success else 2)
                    self.assertEqual(result.stderr, b"")
                    if success: self.assertEqual(json.loads(result.stdout), bound)
                    else: self.assertEqual(result.stdout, b"")
                    self.assertEqual(set(p.name for p in root.iterdir()), set(originals))
                    for name, content in originals.items():
                        self.assertEqual((root / name).read_bytes(), content)
                    return result.stdout

                self.assertEqual(run(profile, True, files), run(profile, True, files))
                for foreign in PROFILES:
                    if foreign != profile: run(foreign, False, files)
                for name, altered in (("reference", b"{broken"), ("submission", sub + b"\n"),
                                      ("report", rep + b"\n"),
                                      ("context", json.dumps(dict(ctx, assistance="provided")).encode())):
                    (root / name).write_bytes(altered)
                    run(profile, False, dict(files, **{name: altered}))
                    (root / name).write_bytes(files[name])


if __name__ == "__main__":
    unittest.main()

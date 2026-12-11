import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lumina_orion.curriculum import CURRICULUM_ID
from lumina_orion.evaluation_context import (
    SCHEME, bind_evaluation_context, decode_evaluation_context, require_evaluation_context,
)
from lumina_orion.memory import PROFILES


class EvaluationContextDecodeTests(unittest.TestCase):
    def fixture(self, profile="orion", split="evaluation"):
        # Only identity fields: decoder tests do not claim completed grading.
        identity = dict(curriculum_id=CURRICULUM_ID, profile=profile, split=split)
        submission = json.dumps(dict(version=1, **identity)).encode()
        report = json.dumps(dict(rubric_version=1, **identity)).encode()
        context = dict(prompt_version=" prompt:é:1 ", source_versions=[
            dict(locator="fixture:leaf", version="α:1"),
            dict(locator="fixture:frame", version="2")],
            exposure="unknown", assistance="provided")
        return submission, report, context, bind_evaluation_context(
            profile, submission, report, context=context)

    def encode(self, value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()

    def resign(self, value):
        body = {key: item for key, item in value.items() if key != "binding_sha256"}
        encoded = json.dumps(body, sort_keys=True, ensure_ascii=True,
                             separators=(",", ":"), allow_nan=False).encode("ascii")
        return dict(value, binding_sha256=hashlib.sha256(SCHEME.encode() + b"\0" + encoded).hexdigest())

    def test_all_profiles_splits_and_json_formats_return_detached_exact_declarations(self):
        for profile in PROFILES:
            for split in ("practice", "evaluation"):
                sub, rep, ctx, expected = self.fixture(profile, split)
                for raw in (self.encode(expected), json.dumps(expected, indent=2).encode(),
                            self.encode(dict(reversed(list(expected.items()))))):
                    with self.subTest(profile=profile, split=split):
                        before = bytes(raw)
                        decoded = decode_evaluation_context(profile, raw)
                        self.assertEqual(decoded, expected)
                        self.assertEqual(require_evaluation_context(
                            profile, sub, rep, decoded, context=ctx), expected)
                        decoded["context"]["source_versions"][0]["version"] = "changed"
                        self.assertEqual(decode_evaluation_context(profile, raw), expected)
                        self.assertEqual(raw, before)
                for foreign in PROFILES:
                    if foreign != profile:
                        with self.assertRaises(ValueError):
                            decode_evaluation_context(foreign, self.encode(expected))

    def test_duplicate_decoded_keys_nonfinite_encoding_and_nesting_reject_privately(self):
        _, _, _, envelope = self.fixture()
        raw = self.encode(envelope)
        variants = [b"", raw.decode(), bytearray(raw), b"\xff", b"\xef\xbb\xbf" + raw,
                    b"[]", b"null", b"{}", raw + raw, raw + b" private-sentinel",
                    b"[" * 1100 + b"0" + b"]" * 1100,
                    raw.replace(b'"profile":"orion"', b'"profile":"orion","pro\\u0066ile":"orion"'),
                    raw.replace(b'"source_versions":', b'"prompt_\\u0076ersion":"private-sentinel","source_versions":')]
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e400", b"-1e400", b"1" * 5000):
            variants.append(raw[:-1] + b',"private-sentinel":' + number + b"}")
        for value in variants:
            with self.subTest(value=str(value)[:70]):
                with self.assertRaises(ValueError) as caught:
                    decode_evaluation_context("orion", value)
                self.assertEqual(str(caught.exception),
                                 "Invalid, ambiguous or mismatched evaluation context envelope")

    def test_unsupported_shapes_versions_context_and_digest_fields_reject(self):
        _, _, _, expected = self.fixture()
        variants = []
        for field in expected:
            missing = copy.deepcopy(expected); del missing[field]; variants.append(missing)
        variants.append(dict(expected, extra="private-sentinel"))
        for field in ("version", "rubric_version"):
            for value in (True, False, 1.0, "1", None, 0, 2, [], {}):
                variants.append(self.resign(dict(expected, **{field: value})))
        for field, values in {
            "scheme": ["future", None, []], "profile": ["foreign", None, []],
            "curriculum_id": ["future", None, {}], "split": ["future", None, []],
        }.items():
            variants.extend(self.resign(dict(expected, **{field: v})) for v in values)
        ctx = expected["context"]
        for changed in ({}, None, dict(ctx, extra=1), dict(ctx, prompt_version=" "),
                        dict(ctx, prompt_version="x" * 201), dict(ctx, prompt_version="\ud800"),
                        dict(ctx, exposure="independent"), dict(ctx, assistance=False),
                        dict(ctx, source_versions=None), dict(ctx, source_versions=[{}]),
                        dict(ctx, source_versions=[dict(locator="x", version="1", extra=1)]),
                        dict(ctx, source_versions=[dict(locator="x", version="1")] * 65)):
            variants.append(self.resign(dict(expected, context=changed)))
        for field in ("submission_sha256", "report_sha256", "binding_sha256"):
            for value in (None, [], 0, "0" * 63, "0" * 65, "A" * 64, "g" * 64):
                variants.append(dict(expected, **{field: value}))
        for value in variants:
            # Encode before the assertion: encoding failure must not masquerade
            # as decoder rejection. ASCII escaping also exercises lone surrogates.
            raw = json.dumps(value).encode("ascii")
            with self.subTest(value=str(value)[:80]), self.assertRaises(ValueError):
                decode_evaluation_context("orion", raw)
        for profile in (None, True, [], "foreign"):
            with self.assertRaises(ValueError):
                decode_evaluation_context(profile, self.encode(expected))

    def test_raw_and_canonical_byte_limits_and_explicit_unknowns(self):
        sub, rep, ctx, expected = self.fixture()
        raw = self.encode(expected)
        padded = raw + b" " * (100000 - len(raw))
        self.assertEqual(decode_evaluation_context("orion", padded), expected)
        with self.assertRaises(ValueError):
            decode_evaluation_context("orion", padded + b" ")
        large = dict(expected, context=dict(ctx, source_versions=[
            dict(locator="é" * 1000, version="1")] * 20))
        large = self.resign(large)
        self.assertLess(len(self.encode(large)), 100000)
        with self.assertRaises(ValueError):
            decode_evaluation_context("orion", self.encode(large))
        empty = dict(ctx, source_versions=[], exposure="unknown", assistance="unknown")
        bound = bind_evaluation_context("orion", sub, rep, context=empty)
        self.assertEqual(decode_evaluation_context("orion", self.encode(bound))["context"], empty)

    def test_internal_digest_is_not_payload_verification_or_authentication(self):
        sub, rep, ctx, expected = self.fixture()
        changed = dict(expected, context=dict(ctx, assistance="none_declared"))
        with self.assertRaises(ValueError):
            decode_evaluation_context("orion", self.encode(changed))
        # Anyone replacing both the declarations and their digest can pass decoding.
        replacement = self.resign(changed)
        decoded = decode_evaluation_context("orion", self.encode(replacement))
        with self.assertRaises(ValueError):
            require_evaluation_context("orion", sub, rep, decoded, context=ctx)
        decoded = decode_evaluation_context("orion", self.encode(expected))
        for left, right in ((sub + b"\n", rep), (sub, rep + b"\n")):
            with self.assertRaises(ValueError):
                require_evaluation_context("orion", left, right, decoded, context=ctx)

    def test_fresh_process_decode_then_verify_preserves_originals_on_every_result(self):
        code = '''
import json,pathlib,sys
from lumina_orion.evaluation_context import decode_evaluation_context,require_evaluation_context
p=pathlib.Path(sys.argv[1])
try:
    envelope=decode_evaluation_context(sys.argv[2],(p/'envelope').read_bytes())
    result=require_evaluation_context(sys.argv[2],(p/'submission').read_bytes(),
        (p/'report').read_bytes(),envelope,context=json.loads((p/'context').read_bytes()))
except ValueError:
    sys.exit(2)
print(json.dumps(result,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in PROFILES:
                sub, rep, ctx, expected = self.fixture(profile)
                files = dict(submission=sub, report=rep, envelope=self.encode(expected),
                             context=self.encode(ctx), original_note=b"invented original")
                for name, raw in files.items(): (root / name).write_bytes(raw)

                def run(label, success, originals):
                    result = subprocess.run([sys.executable, "-c", code, str(root), label],
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0 if success else 2)
                    self.assertEqual(result.stderr, b"")
                    if success:
                        self.assertEqual(json.loads(result.stdout), expected)
                    else:
                        self.assertEqual(result.stdout, b"")
                    self.assertEqual(set(p.name for p in root.iterdir()), set(originals))
                    for name, raw in originals.items():
                        self.assertEqual((root / name).read_bytes(), raw)
                    return result.stdout

                self.assertEqual(run(profile, True, files), run(profile, True, files))
                for foreign in PROFILES:
                    if foreign != profile: run(foreign, False, files)
                for name, altered in (("submission", sub + b"\n"), ("report", rep + b"\n"),
                                      ("context", self.encode(dict(ctx, assistance="unknown"))),
                                      ("envelope", files["envelope"][:-1] + b',"version":1}')):
                    (root / name).write_bytes(altered)
                    run(profile, False, dict(files, **{name: altered}))
                    (root / name).write_bytes(files[name])


if __name__ == "__main__":
    unittest.main()

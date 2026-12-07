import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion.handoff_receipt import MAX_STAGE_BYTES, SCHEME, validate_handoff_receipt
from lumina_orion.memory import PROFILES
from test_capture_consistency import read_all
from test_note_binding import seed


def receipt(profile="orion", stage=b"abc", status=0):
    return dict(version=1, scheme=SCHEME, profile=profile, capture_id="fixture:capture",
                stage_sha256=hashlib.sha256(stage).hexdigest(), export_status=status)


def validate(stage=b"abc", value=None, profile="orion", identity="fixture:capture"):
    return validate_handoff_receipt(profile, stage, receipt(profile, stage) if value is None else value,
                                    capture_id=identity)


class HandoffReceiptTests(unittest.TestCase):
    def test_exact_bytes_vector_outcomes_and_no_authority(self):
        value = receipt()
        self.assertEqual(value["stage_sha256"],
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        for status in (None, 0, 2, -9, -(2**31), 2**31-1):
            value["export_status"] = status
            report = validate(value=value, profile=" ORION ", identity=" fixture:capture ")
            expected = "unknown" if status is None else "declared_success" if status == 0 else "declared_failure"
            self.assertEqual(report, dict(version=1, scheme=SCHEME, profile="orion",
                capture_id="fixture:capture", status="supplied_stage_bytes_match",
                export_outcome=expected, receipt=value, authenticity="not_assessed",
                durability="not_assessed", authority="not_assessed"))

    def test_missing_malformed_fields_statuses_and_identities_rejected(self):
        bad = [None, [], {}, dict(receipt(), extra="private")]
        for key in receipt():
            value = receipt(); del value[key]; bad.append(value)
        for key, values in {
            "version": [True, 1.0, 2, None], "scheme": [None, "other"],
            "profile": ["ORION", " orion ", None, "other"],
            "capture_id": [None, "", " fixture:capture ", "other", "x"*201, "\ud800"],
            "stage_sha256": [None, "a"*63, "A"*64, "g"*64],
            "export_status": [True, False, "0", "unknown", 0.0, [], 2**31, -(2**31)-1],
        }.items():
            bad.extend(dict(receipt(), **{key: v}) for v in values)
        for value in bad:
            before = copy.deepcopy(value)
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                validate_handoff_receipt("orion", b"abc", value, capture_id="fixture:capture")
            self.assertEqual(value, before)
        for identity in (None, "", "x"*201, "bad\nlabel", "\ud800"):
            with self.assertRaises(ValueError): validate(identity=identity)
        for profile in (None, "", "other"):
            with self.assertRaises(ValueError): validate(profile=profile)

    def test_profile_capture_and_raw_byte_conflicts(self):
        for profile in PROFILES:
            own = receipt(profile)
            self.assertEqual(validate(value=own, profile=profile)["profile"], profile)
            for other in set(PROFILES) - {profile}:
                with self.assertRaises(ValueError): validate(value=own, profile=other)
        for stage in (b"abc\n", b" abc", b"abd"):
            with self.assertRaises(ValueError): validate(stage, receipt())
        with self.assertRaises(ValueError): validate(value=receipt(), identity="fixture:other")

    def test_bounds_detachment_and_no_io(self):
        for size in (0, MAX_STAGE_BYTES-1, MAX_STAGE_BYTES):
            stage = b"x"*size
            self.assertEqual(validate(stage)["status"], "supplied_stage_bytes_match")
        for stage in ("abc", bytearray(b"abc"), memoryview(b"abc"), b"x"*(MAX_STAGE_BYTES+1)):
            with self.assertRaises(ValueError): validate(stage, receipt())
        value = receipt(); before = copy.deepcopy(value)
        with patch("builtins.open", side_effect=AssertionError("file I/O")), \
             patch("sqlite3.connect", side_effect=AssertionError("database I/O")), \
             patch("socket.socket.connect", side_effect=AssertionError("network I/O")):
            report = validate(value=value)
        report["receipt"]["export_status"] = 99
        self.assertEqual(value, before)
        self.assertEqual(validate(value=value)["export_outcome"], "declared_success")

    def test_replacing_claim_or_both_inputs_does_not_authenticate(self):
        value = receipt(status=2)
        self.assertEqual(validate(value=value)["export_outcome"], "declared_failure")
        value["export_status"] = 0
        self.assertEqual(validate(value=value)["export_outcome"], "declared_success")
        forged = receipt(stage=b"different", status=0)
        report = validate(b"different", forged)
        self.assertEqual(report["authenticity"], "not_assessed")
        self.assertEqual(report["authority"], "not_assessed")

    def test_fresh_process_round_trips_preserve_all_originals(self):
        script = '''import json,pathlib,socket,sys
def denied(*a,**k): raise AssertionError("network disabled")
socket.socket.connect=denied;socket.create_connection=denied;sys.modules["openai"]=None
from lumina_orion.handoff_receipt import validate_handoff_receipt
x=json.loads(sys.stdin.read())
print(json.dumps(validate_handoff_receipt(x["profile"],pathlib.Path(x["stage"]).read_bytes(),json.loads(pathlib.Path(x["receipt"]).read_text()),capture_id="fixture:capture")))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for mode in ("DELETE", "WAL"):
                db = root/(mode+".sqlite3"); seed(self, db, mode)
                original = db.read_bytes(); rows = read_all(db)
                for profile in PROFILES:
                    stage = root/(mode+profile+".stage")
                    stage.write_bytes(("invented stage "+profile+"\n").encode())
                    stage_bytes = stage.read_bytes()
                    for status in (None, 0, 2):
                        saved = root/(mode+profile+str(status)+".json")
                        value = receipt(profile, stage_bytes, status)
                        saved.write_text(json.dumps(value)); retained = saved.read_bytes()
                        expected = validate(stage_bytes, value, profile)
                        for _ in range(2):
                            child = subprocess.run([sys.executable, "-c", script],
                                input=json.dumps(dict(profile=profile, stage=str(stage), receipt=str(saved))),
                                text=True, capture_output=True, timeout=5)
                            self.assertEqual(child.returncode, 0, child.stderr)
                            self.assertEqual(child.stderr, "")
                            self.assertEqual(json.loads(child.stdout), expected)
                            self.assertEqual(stage.read_bytes(), stage_bytes)
                            self.assertEqual(saved.read_bytes(), retained)
                            self.assertEqual(read_all(db), rows)
                            self.assertEqual(db.read_bytes(), original)

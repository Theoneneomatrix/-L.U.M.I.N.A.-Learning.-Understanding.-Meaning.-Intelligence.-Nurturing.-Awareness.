import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion.handoff_receipt import MAX_RECEIPT_BYTES, inspect_handoff_receipt
from lumina_orion.memory import PROFILES
from test_handoff_receipt import receipt, validate
from test_capture_consistency import read_all
from test_note_binding import seed

ERROR = 'Invalid, ambiguous or mismatched handoff receipt'


def inspect(payload, profile='orion', stage=b'abc', identity='fixture:capture'):
    return inspect_handoff_receipt(profile, stage, payload, capture_id=identity)


def encoded(profile='orion', stage=b'abc', status=0):
    return json.dumps(receipt(profile, stage, status), separators=(',', ':')).encode()


class HandoffReceiptJsonTests(unittest.TestCase):
    def reject(self, payload, **kwargs):
        with self.assertRaises(ValueError) as caught:
            inspect(payload, **kwargs)
        self.assertEqual(str(caught.exception), ERROR)
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)

    def test_valid_representations_outcomes_and_detached_reports(self):
        for status in (None, 0, 2, -9, -(2**31), 2**31-1):
            value = receipt(status=status)
            raw = encoded(status=status)
            for payload in (raw, b' \n'+raw+b'\t', json.dumps(dict(reversed(list(value.items())))).encode(),
                            raw.replace(b'"profile"', b'"profi\\u006ce"')):
                before = bytes(payload)
                report = inspect(payload, profile=' ORION ', identity=' fixture:capture ')
                self.assertEqual(report, validate(value=value))
                report['receipt']['export_status'] = 99
                self.assertEqual(inspect(payload), validate(value=value))
                self.assertEqual(payload, before)

    def test_duplicate_decoded_members_are_not_last_value_wins(self):
        raw = encoded()
        for key, value in receipt().items():
            duplicate = raw[:-1]+b','+json.dumps(key).encode()+b':'+json.dumps(value).encode()+b'}'
            self.assertEqual(json.loads(duplicate), json.loads(raw))
            self.reject(duplicate)
        for suffix in (b'"export_status":2', b'"export_\\u0073tatus":0'):
            self.reject(raw[:-1]+b','+suffix+b'}')
        earlier_failure = raw.replace(b'"export_status":0', b'"export_status":2,"export_status":0')
        self.assertEqual(json.loads(earlier_failure)['export_status'], 0)
        self.reject(earlier_failure)

    def test_numbers_missing_and_schema_failures_are_unresolved(self):
        raw = encoded()
        for number in (b'NaN', b'Infinity', b'-Infinity', b'1e400', b'-1e400',
                       b'0.0', b'0e0', b'1.5', b'true', b'false', b'2147483648'):
            self.reject(raw.replace(b'"export_status":0', b'"export_status":'+number))
        for key in receipt():
            value = receipt(); del value[key]
            self.reject(json.dumps(value).encode())
        for value in (None, [], 0, 'private-source', dict(receipt(), extra='private-source'),
                      dict(receipt(), version=True), dict(receipt(), version=1.0)):
            self.reject(json.dumps(value).encode())
        self.assertEqual(inspect(encoded(status=None))['export_outcome'], 'unknown')
        self.assertEqual(inspect(encoded(status=2))['export_outcome'], 'declared_failure')

    def test_bytes_unicode_limits_and_generic_diagnostics(self):
        raw = encoded()
        self.assertEqual(inspect(raw+b' '*(MAX_RECEIPT_BYTES-len(raw)))['export_outcome'], 'declared_success')
        invalid = [raw+b' '*(MAX_RECEIPT_BYTES-len(raw)+1), raw.decode(), bytearray(raw),
                   memoryview(raw), b'', b'\xff', b'\xef\xbb\xbf'+raw, raw+b' {}',
                   raw[:-1], b'{"private-source":', b'['*2000+b'0'+b']'*2000,
                   raw.replace(b'fixture:capture', b'\\ud800'),
                   raw.replace(b'"profile"', b'"\\ud800"'),
                   raw.replace(b'fixture:capture', b'private-source\x00')]
        for payload in invalid:
            with self.subTest(payload=repr(payload)[:60]): self.reject(payload)
        for key, value in dict(profile='other', stage=b'abd', identity='different').items():
            self.reject(raw, **{key:value})

    def test_all_profile_pairs_no_io_and_no_authentication(self):
        for profile in PROFILES:
            raw = encoded(profile)
            self.assertEqual(inspect(raw, profile=profile)['profile'], profile)
            for other in set(PROFILES)-{profile}: self.reject(raw, profile=other)
        with patch('builtins.open', side_effect=AssertionError('file I/O')), \
             patch('sqlite3.connect', side_effect=AssertionError('database I/O')), \
             patch('socket.socket.connect', side_effect=AssertionError('network I/O')):
            report = inspect(encoded())
        self.assertEqual(report['authenticity'], 'not_assessed')
        self.assertEqual(report['authority'], 'not_assessed')
        self.assertEqual(report['durability'], 'not_assessed')
        self.assertEqual(inspect(encoded(status=2))['export_outcome'], 'declared_failure')
        self.assertEqual(inspect(encoded(status=0))['export_outcome'], 'declared_success')
        self.assertEqual(inspect(encoded(stage=b'other'), stage=b'other')['authenticity'], 'not_assessed')

    def test_fresh_process_valid_and_rejected_receipts_preserve_originals(self):
        script = '''import json,pathlib,socket,sys
def denied(*a,**k):raise AssertionError("network disabled")
socket.socket.connect=denied;socket.create_connection=denied;sys.modules["openai"]=None
from lumina_orion.handoff_receipt import inspect_handoff_receipt
x=json.loads(sys.stdin.read())
try:
 r=inspect_handoff_receipt(x["profile"],pathlib.Path(x["stage"]).read_bytes(),pathlib.Path(x["receipt"]).read_bytes(),capture_id="fixture:capture")
except ValueError as e:r={"error":str(e)}
print(json.dumps(r))
'''
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for mode in ('DELETE','WAL'):
                db=root/(mode+'.db'); seed(self,db,mode)
                original=db.read_bytes(); rows=read_all(db)
                for profile in PROFILES:
                    stage=root/(mode+profile+'.stage'); stage.write_bytes(('invented '+profile).encode())
                    before=stage.read_bytes()
                    raw=encoded(profile,before)
                    cases=[(encoded(profile,before,status),validate(before,receipt(profile,before,status),profile)) for status in (None,0,2)]
                    for malformed in (raw[:-1]+b',"export_status":0}',raw.replace(b'"export_status":0',b'"export_status":1e400')):
                        cases.append((malformed,{'error':ERROR}))
                    for index,(payload,expected) in enumerate(cases):
                        saved=root/(mode+profile+str(index)+'.json');saved.write_bytes(payload)
                        for _ in range(2):
                            c=subprocess.run([sys.executable,'-c',script],input=json.dumps(dict(profile=profile,stage=str(stage),receipt=str(saved))),text=True,capture_output=True,timeout=5)
                            self.assertEqual(c.returncode,0,c.stderr);self.assertEqual(c.stderr,'')
                            self.assertEqual(json.loads(c.stdout),expected)
                            self.assertEqual(stage.read_bytes(),before);self.assertEqual(saved.read_bytes(),payload)
                            self.assertEqual(read_all(db),rows);self.assertEqual(db.read_bytes(),original)

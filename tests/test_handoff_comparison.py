"""Supplied-only comparison: synthetic claims confer no action authority."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lumina_orion.handoff_receipt import compare_handoff_receipts, MAX_SUPPLIED_RECEIPTS
from lumina_orion.memory import PROFILES
from test_handoff_receipt_json import encoded
from test_capture_consistency import read_all
from test_note_binding import seed

ERROR = 'Invalid supplied handoff receipt comparison'


def compare(payloads, profile='orion', stage=b'abc', capture_id='fixture:capture'):
    return compare_handoff_receipts(profile, stage, payloads, capture_id=capture_id)


class HandoffComparisonTests(unittest.TestCase):
    def reject(self, payloads, **kwargs):
        with self.assertRaises(ValueError) as caught:
            compare(payloads, **kwargs)
        self.assertEqual(str(caught.exception), ERROR)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertIsNone(caught.exception.__cause__)

    def test_agreement_is_exact_claim_not_success_or_independence(self):
        for status in (None, 0, 2, -9):
            payload = encoded(status=status)
            report = compare([payload]*MAX_SUPPLIED_RECEIPTS)
            self.assertEqual(report['status'], 'supplied_claims_agree')
            self.assertEqual(len(report['receipts']), MAX_SUPPLIED_RECEIPTS)
            self.assertEqual(report['coverage'], 'supplied_only')
            for key in ('authenticity','completeness','durability','authority'):
                self.assertEqual(report[key], 'not_assessed')
            report['receipts'][0]['receipt']['export_status'] = 999
            self.assertEqual(report['receipts'][1]['receipt']['export_status'], status)
            self.assertEqual(compare([payload])['receipts'][0]['receipt']['export_status'], status)
        a=encoded();b=json.dumps(json.loads(a),indent=2).encode()
        self.assertEqual(compare([a,b])['status'],'supplied_claims_agree')

    def test_conflict_preserves_order_and_validates_late_inputs(self):
        for first,second in ((0,2),(2,0),(None,0),(2,3)):
            claims=[encoded(status=first),encoded(status=second)]
            report=compare(claims)
            self.assertEqual(report['status'],'supplied_claims_conflict')
            self.assertEqual([r['receipt']['export_status'] for r in report['receipts']], [first,second])
            self.reject(claims+[b'{"private-source":'])
            self.reject(claims+[encoded('theo')])
            self.assertEqual(claims,[encoded(status=first),encoded(status=second)])

    def test_bounds_bad_evidence_and_all_profile_pairs(self):
        for claims in ([],None,(),iter([encoded()]),encoded(),[encoded()] * 17):
            self.reject(claims)
        for payload in (b'',b'\xff',encoded()[:-1]+b',"export_status":0}',
                        encoded().replace(b'"export_status":0',b'"export_status":true'),
                        encoded()+b' {}',encoded().decode(),bytearray(encoded())):
            self.reject([encoded(),payload])
        for profile in PROFILES:
            own=encoded(profile)
            self.assertEqual(compare([own],profile=profile)['profile'], profile)
            for other in set(PROFILES)-{profile}:
                self.reject([own,encoded(other)],profile=profile)
        for kwargs in ({'stage':b'abd'}, {'stage':bytearray(b'abc')},
                       {'capture_id':'other'}, {'profile':'unknown'}):
            self.reject([encoded()],**kwargs)

    def test_pure_no_io(self):
        claims=[encoded(),encoded(status=2)]
        with patch('builtins.open',side_effect=AssertionError('file I/O')), \
             patch('sqlite3.connect',side_effect=AssertionError('database I/O')), \
             patch('socket.socket.connect',side_effect=AssertionError('network I/O')):
            self.assertEqual(compare(claims)['status'],'supplied_claims_conflict')

    def test_fresh_process_repetition_preserves_original_files_and_all_rows(self):
        script='''import json,pathlib,socket,sys
sys.modules['openai']=None
def denied(*a,**k):raise AssertionError('network disabled')
socket.socket.connect=denied;socket.create_connection=denied
from lumina_orion.handoff_receipt import compare_handoff_receipts
x=json.loads(sys.stdin.read())
try:
 r=compare_handoff_receipts(x['profile'],pathlib.Path(x['stage']).read_bytes(),[pathlib.Path(p).read_bytes() for p in x['claims']],capture_id='fixture:capture')
except ValueError as e:r={'error':str(e)}
print(json.dumps(r,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for mode in ('DELETE','WAL'):
                db=root/(mode+'.db');seed(self,db,mode)
                for profile in PROFILES:
                    folder=root/(mode+profile);folder.mkdir()
                    stage=folder/'export.stage';stage.write_bytes(('invented '+profile).encode())
                    raw=stage.read_bytes()
                    a,b,c=[folder/(str(i)+'.receipt') for i in range(3)]
                    a.write_bytes(encoded(profile,raw,0));b.write_bytes(encoded(profile,raw,2))
                    foreign=next(p for p in PROFILES if p!=profile)
                    c.write_bytes(encoded(foreign,raw))
                    cases=[([a,a],'supplied_claims_agree'),([a,b],'supplied_claims_conflict'),
                           ([b,a],'supplied_claims_conflict'),([a,b,c],None)]
                    rows=read_all(db);database=db.read_bytes()
                    original={p:p.read_bytes() for p in folder.iterdir()}
                    for paths,status in cases:
                        outputs=[]
                        for _ in range(2):
                            child=subprocess.run([sys.executable,'-c',script],input=json.dumps(dict(profile=profile,stage=str(stage),claims=list(map(str,paths)))),text=True,capture_output=True,timeout=5)
                            self.assertEqual(child.returncode,0,child.stderr);self.assertEqual(child.stderr,'')
                            result=json.loads(child.stdout)
                            if status is None:self.assertEqual(result,{'error':ERROR})
                            else:
                                self.assertEqual(result['status'],status)
                                self.assertEqual(result['authority'],'not_assessed')
                            outputs.append(child.stdout)
                            self.assertEqual(read_all(db),rows)
                            self.assertEqual(db.read_bytes(),database)
                            self.assertEqual({p:p.read_bytes() for p in folder.iterdir()},original)
                        self.assertEqual(*outputs)

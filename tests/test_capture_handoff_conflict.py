"""Conflicting supplied claims stop a test-only caller; no recovery policy."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from lumina_orion.capture import capture_journal
from lumina_orion.handoff_receipt import inspect_handoff_receipt
from lumina_orion.memory import MemoryBank, PROFILES
from test_capture_consistency import read_all
from test_capture_export import EXPORT_SCRIPT
from test_capture_handoff import PROMOTE, child
from test_capture_inspect import files
from test_capture_verification import verify
from test_handoff_receipt import receipt
from test_note_binding import seed


PAIR_GATE = '''if status=="receipt-pair":
    from lumina_orion.handoff_receipt import inspect_handoff_receipt, MAX_RECEIPT_BYTES, MAX_STAGE_BYTES
    first,second=sys.argv[5:7]
    args=sys.argv[7:]
    try:
        profile=args[args.index("--profile")+1]
        identity=args[args.index("--capture-id")+1]
        with open(stage,"rb") as stream: staged=stream.read(MAX_STAGE_BYTES+1)
        reports=[]
        for path in (first,second):
            with open(path,"rb") as stream: payload=stream.read(MAX_RECEIPT_BYTES+1)
            reports.append(inspect_handoff_receipt(profile,staged,payload,capture_id=identity))
        if reports[0]["receipt"]!=reports[1]["receipt"]:
            raise ValueError("Conflicting supplied claims")
    except (OSError,ValueError,IndexError):
        print("Capture handoff stopped: receipt pair unavailable or conflicting.",file=sys.stderr)
        raise SystemExit(2)
    del sys.argv[6]
    status="receipt"
'''
PAIR_PROMOTE = PROMOTE.replace('if status=="receipt":', PAIR_GATE+'if status=="receipt":', 1)
GUARDED = PAIR_PROMOTE.replace('from lumina_orion.capture_inspect import main',
    'from lumina_orion.capture_inspect import main\nfrom unittest.mock import Mock\n'
    'main=Mock(side_effect=AssertionError("inspection tripwire"))', 1)
ERROR = b'Capture handoff stopped: receipt pair unavailable or conflicting.\n'


class CaptureHandoffConflictTests(unittest.TestCase):
    def test_conflicting_receipts_after_interruption_preserve_both_orders(self):
        self.assertNotEqual(PAIR_PROMOTE, PROMOTE)
        self.assertNotEqual(GUARDED, PAIR_PROMOTE)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for mode in ('DELETE','WAL'):
                db=root/(mode+'.db');seed(self,db,mode)
                for profile in PROFILES:
                    folder=root/(mode+profile);folder.mkdir()
                    earlier=json.dumps(capture_journal(db,profile)).encode()+b'\n'
                    MemoryBank(db).add(profile,'source_note','Invented later observation','fixture:conflicting-claims')
                    data=capture_journal(db,profile)
                    paths,args,expected=files(folder,data,profile=profile)
                    archive=folder/'earlier.json';archive.write_bytes(earlier)
                    destination=folder/'current.json';destination.write_bytes(earlier)
                    fd,name=tempfile.mkstemp(dir=folder,suffix='.stage');stage=Path(name)
                    with os.fdopen(fd,'wb') as stream:
                        exported=child(EXPORT_SCRIPT,['--db',db,'--profile',profile],stdout=stream)
                    self.assertEqual(exported.returncode,0,exported.stderr)
                    self.assertEqual(exported.stderr,b'')
                    staged=stage.read_bytes();self.assertEqual(json.loads(staged),data)
                    self.assertNotEqual(staged,earlier)
                    claims=[]
                    for label,status in (('success',0),('failure',2),('reference',0)):
                        path=folder/(label+'.receipt')
                        path.write_text(json.dumps(receipt(profile,staged,status)),encoding='utf-8')
                        claims.append(path)
                    success,failure,reference=claims
                    # Both claims are individually well-formed for these exact
                    # bytes/identity; neither authenticates an exporter outcome.
                    for path,outcome in ((success,'declared_success'),(failure,'declared_failure')):
                        report=inspect_handoff_receipt(profile,staged,path.read_bytes(),capture_id='fixture:capture')
                        self.assertEqual(report['export_outcome'],outcome)
                        self.assertEqual(report['authority'],'not_assessed')
                    args[args.index('--capture')+1]=str(stage)
                    original={p:p.read_bytes() for p in folder.iterdir()}
                    entries=set(folder.iterdir());rows=read_all(db);database=db.read_bytes()
                    def preserve():
                        self.assertEqual(set(folder.iterdir()),entries)
                        self.assertEqual({p:p.read_bytes() for p in entries},original)
                        self.assertEqual(read_all(db),rows)
                        self.assertEqual(db.read_bytes(),database)
                    stopped=child(PROMOTE,[stage,destination,'receipt','stop',success,*args],stdout=subprocess.PIPE)
                    self.assertEqual(stopped.returncode,73,stopped.stderr)
                    self.assertEqual(stopped.stderr,b'')
                    self.assertEqual(json.loads(stopped.stdout),verify(data,expected,profile=profile));preserve()
                    for order in ((success,failure),(failure,success)):
                        for script in (PAIR_PROMOTE,GUARDED):
                            outputs=[]
                            for attempt in range(2):
                                with self.subTest(mode=mode,profile=profile,first=order[0].name,attempt=attempt):
                                    rejected=child(script,[stage,destination,'receipt-pair','go',*order,*args],stdout=subprocess.PIPE)
                                    self.assertEqual(rejected.returncode,2,rejected.stderr)
                                    self.assertEqual(rejected.stdout,b'');self.assertEqual(rejected.stderr,ERROR)
                                    outputs.append((rejected.returncode,rejected.stdout,rejected.stderr));preserve()
                            self.assertEqual(outputs[0],outputs[1])
                    # A separate agreeing-input control proves the tripwire is
                    # live. It does not resolve or discard the retained conflict.
                    call=[stage,destination,'receipt-pair','stop',success,reference,*args]
                    probe=child(GUARDED,call,stdout=subprocess.PIPE)
                    self.assertEqual(probe.returncode,1);self.assertEqual(probe.stdout,b'')
                    self.assertIn(b'AssertionError: inspection tripwire',probe.stderr);preserve()
                    checked=child(PAIR_PROMOTE,call,stdout=subprocess.PIPE)
                    self.assertEqual(checked.returncode,73,checked.stderr)
                    self.assertEqual(checked.stderr,b'');self.assertEqual(checked.stdout,stopped.stdout);preserve()
                    for row in data['memory_export']['records']:
                        self.assertEqual(row['profile'],profile)

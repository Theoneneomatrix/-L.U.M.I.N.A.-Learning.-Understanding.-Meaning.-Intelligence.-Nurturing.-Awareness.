"""Conflicting supplied claims stop a test-only caller; no recovery policy."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from lumina_orion.capture import capture_journal
from lumina_orion.capture_inspect import ERROR as INSPECT_ERROR
from lumina_orion.handoff_receipt import compare_handoff_receipts, inspect_handoff_receipt
from lumina_orion.memory import MemoryBank, PROFILES
from test_capture_consistency import read_all
from test_capture_export import EXPORT_SCRIPT
from test_capture_handoff import PROMOTE, child
from test_capture_inspect import files
from test_capture_verification import verify
from test_handoff_receipt import receipt
from test_note_binding import seed


SET_GATE = '''if status=="receipt-set":
    from lumina_orion.handoff_receipt import compare_handoff_receipts, MAX_SUPPLIED_RECEIPTS, MAX_RECEIPT_BYTES, MAX_STAGE_BYTES
    try:
        count=int(sys.argv[5])
        if not 1<=count<=MAX_SUPPLIED_RECEIPTS: raise ValueError("Invalid count")
        paths=sys.argv[6:6+count]
        args=sys.argv[6+count:]
        if len(paths)!=count: raise ValueError("Missing receipts")
        profile=args[args.index("--profile")+1]
        identity=args[args.index("--capture-id")+1]
        with open(stage,"rb") as stream: staged=stream.read(MAX_STAGE_BYTES+1)
        payloads=[]
        for path in paths:
            with open(path,"rb") as stream: payloads.append(stream.read(MAX_RECEIPT_BYTES+1))
        comparison=compare_handoff_receipts(profile,staged,payloads,capture_id=identity)
    except (OSError,ValueError,IndexError):
        print("Capture handoff stopped: supplied receipt evidence invalid.",file=sys.stderr)
        raise SystemExit(2)
    if comparison["status"]!="supplied_claims_agree":
        print("Capture handoff stopped: supplied receipt claims conflict.",file=sys.stderr)
        raise SystemExit(2)
    # Retain the existing single-receipt success gate and fresh inspection.
    # Agreement alone does not grant permission for either action.
    sys.argv[5:6+count]=[paths[0]]
    status="receipt"
'''
SET_PROMOTE = PROMOTE.replace('if status=="receipt":', SET_GATE+'if status=="receipt":', 1)
GUARDED = SET_PROMOTE.replace('from lumina_orion.capture_inspect import main',
    'from lumina_orion.capture_inspect import main\nfrom unittest.mock import Mock\n'
    'main=Mock(side_effect=AssertionError("inspection tripwire"))', 1)
ERROR = b'Capture handoff stopped: supplied receipt claims conflict.\n'
INVALID = b'Capture handoff stopped: supplied receipt evidence invalid.\n'
NO_SUCCESS = b'Capture handoff stopped: receipt evidence unavailable.\n'


class CaptureHandoffConflictTests(unittest.TestCase):
    def test_replaced_expectations_agree_but_originals_still_refuse(self):
        # Negative control: matching replacements are deliberately derived from
        # the altered candidate, one content section at a time. They are not
        # independent expected evidence; untouched envelopes must remain equal.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for mode, component in ((mode, component) for mode in ('DELETE', 'WAL')
                                    for component in ('notes', 'requests', 'results',
                                                      'omitted_requests', 'omitted_results')):
                affected = component.removeprefix('omitted_')
                db = root/(mode + component + '.db'); seed(self, db, mode)
                for profile in PROFILES:
                    folder = root/(mode + component + profile); folder.mkdir()
                    original_dir = folder/'original'; original_dir.mkdir()
                    replacement_dir = folder/'replacement'; replacement_dir.mkdir()
                    data = capture_journal(db, profile)
                    paths, original_args, expected = files(original_dir, data, profile=profile)
                    changed = json.loads(json.dumps(data))
                    if component.startswith('omitted_'):
                        rows = (changed['saved_intents'] if affected == 'requests'
                                else changed['memory_export']['results'])
                        self.assertEqual(len(rows), 1)
                        rows.pop()
                        self.assertEqual(rows, [])
                    elif component == 'requests':
                        changed['saved_intents'][0]['target_key'] += ' altered candidate'
                    elif component == 'results':
                        changed['memory_export']['results'][0]['result_text'] += ' altered candidate'
                    else:
                        changed['memory_export']['records'][0]['text'] += ' altered candidate'
                    replacements, replacement_args, replacement_expected = files(
                        replacement_dir, changed, profile=profile)
                    for name in ('notes', 'requests', 'results'):
                        assertion = self.assertNotEqual if name == affected else self.assertEqual
                        assertion(expected['expected_' + name],
                                  replacement_expected['expected_' + name])
                    self.assertEqual(json.loads(paths['capture'].read_bytes()), data)
                    stage = folder/'current.stage'
                    stage.write_bytes(replacements['capture'].read_bytes())
                    destination = folder/'destination.json'
                    destination.write_bytes(paths['capture'].read_bytes())
                    archive = folder/'archive.json'
                    archive.write_bytes(paths['capture'].read_bytes())
                    claims = []
                    for label in ('first', 'second'):
                        path = folder/(label + '.receipt')
                        path.write_text(json.dumps(receipt(profile, stage.read_bytes(), 0)),
                                        encoding='utf-8')
                        claims.append(path)
                    report = compare_handoff_receipts(profile, stage.read_bytes(),
                        [p.read_bytes() for p in claims], capture_id='fixture:capture')
                    self.assertEqual(report['status'], 'supplied_claims_agree')
                    self.assertEqual(report['authority'], 'not_assessed')
                    for args in (original_args, replacement_args):
                        args[args.index('--capture') + 1] = str(stage)
                    retained = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
                    entries = set(folder.rglob('*')); rows = read_all(db)
                    database = db.read_bytes()
                    def preserve():
                        self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                        self.assertEqual(set(folder.rglob('*')), entries)
                        self.assertEqual(read_all(db), rows)
                        self.assertEqual(db.read_bytes(), database)
                    outputs = []
                    for attempt in range(2):
                        observed = []
                        for args, agrees in ((original_args, False), (replacement_args, True)):
                            checked = child(SET_PROMOTE, [stage, destination, 'receipt-set',
                                'stop', len(claims), *claims, *args], stdout=subprocess.PIPE)
                            self.assertEqual(checked.returncode, 73 if agrees else 3,
                                             checked.stderr)
                            if agrees:
                                self.assertEqual(checked.stderr, b'')
                                partial = json.loads(checked.stdout)
                                self.assertEqual(partial, verify(changed, replacement_expected,
                                                               profile=profile))
                                self.assertEqual(partial['profile'], profile)
                                for key in ('authenticity', 'freshness', 'authority'):
                                    self.assertEqual(partial[key], 'not_assessed')
                                self.assertEqual(partial['coverage'], 'partial')
                                counts = dict(notes=len(data['memory_export']['records']),
                                              requests=len(data['saved_intents']),
                                              results=len(data['memory_export']['results']))
                                if component.startswith('omitted_'):
                                    counts[affected] -= 1
                                    self.assertEqual(counts[affected], 0)
                                self.assertEqual(partial['counts'], counts)
                                self.assertEqual(partial['common_snapshot'], 'not_proven')
                            else:
                                self.assertEqual(checked.stdout, b'')
                                self.assertEqual(checked.stderr, (INSPECT_ERROR + '\n').encode())
                            observed.append((checked.returncode, checked.stdout, checked.stderr))
                            preserve()
                        foreign = replacement_args.copy()
                        foreign[1] = next(p for p in PROFILES if p != profile)
                        refused = child(SET_PROMOTE, [stage, destination, 'receipt-set',
                            'stop', len(claims), *claims, *foreign], stdout=subprocess.PIPE)
                        self.assertEqual(refused.returncode, 2)
                        self.assertEqual(refused.stdout, b'')
                        self.assertEqual(refused.stderr, INVALID)
                        observed.append((refused.returncode, refused.stdout, refused.stderr))
                        preserve()
                        outputs.append(observed)
                    self.assertEqual(outputs[0], outputs[1])

    def test_receipt_set_replay_and_matching_receipts_require_content_inspection(self):
        self.assertNotEqual(SET_PROMOTE, PROMOTE)
        self.assertNotEqual(GUARDED, SET_PROMOTE)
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
                    # Retain the exported bytes independently before interruption.
                    retained_stage=folder/'exported-stage.reference'
                    retained_stage.write_bytes(staged)
                    changed=json.loads(staged)
                    changed['memory_export']['records'][0]['text']+=' altered after interruption'
                    altered=json.dumps(changed).encode()+b'\n'
                    self.assertNotEqual(json.loads(altered),data)
                    altered_stage=folder/'altered-stage.reference'
                    altered_stage.write_bytes(altered)
                    claims=[]
                    for label,status in (('success',0),('failure',2),('reference',0)):
                        path=folder/(label+'.receipt')
                        path.write_text(json.dumps(receipt(profile,staged,status)),encoding='utf-8')
                        claims.append(path)
                    success,failure,reference=claims
                    # Additional supplied claims match the altered bytes, not
                    # the independently retained original expected envelopes.
                    altered_claims=[]
                    for label in ('altered-success','altered-reference'):
                        path=folder/(label+'.receipt')
                        path.write_text(json.dumps(receipt(profile,altered,0)),encoding='utf-8')
                        altered_claims.append(path)
                    # Both claims are individually well-formed for these exact
                    # bytes/identity; neither authenticates an exporter outcome.
                    for path,outcome in ((success,'declared_success'),(failure,'declared_failure')):
                        report=inspect_handoff_receipt(profile,staged,path.read_bytes(),capture_id='fixture:capture')
                        self.assertEqual(report['export_outcome'],outcome)
                        self.assertEqual(report['authority'],'not_assessed')
                    malformed=folder/'malformed.receipt';malformed.write_bytes(b'{"private-source":')
                    foreign=folder/'foreign.receipt'
                    other=next(p for p in PROFILES if p!=profile)
                    foreign.write_text(json.dumps(receipt(other,staged,0)),encoding='utf-8')
                    unknown=folder/'unknown.receipt'
                    unknown.write_text(json.dumps(receipt(profile,staged,None)),encoding='utf-8')
                    args[args.index('--capture')+1]=str(stage)
                    original={p:p.read_bytes() for p in folder.iterdir()}
                    entries=set(folder.iterdir());rows=read_all(db);database=db.read_bytes()
                    def preserve(expected_stage=staged):
                        self.assertEqual(set(folder.iterdir()),entries)
                        self.assertEqual({p:p.read_bytes() for p in entries},
                                         original | {stage:expected_stage})
                        self.assertEqual(read_all(db),rows)
                        self.assertEqual(db.read_bytes(),database)
                    stopped=child(PROMOTE,[stage,destination,'receipt','stop',success,*args],stdout=subprocess.PIPE)
                    self.assertEqual(stopped.returncode,73,stopped.stderr)
                    self.assertEqual(stopped.stderr,b'')
                    self.assertEqual(json.loads(stopped.stdout),verify(data,expected,profile=profile));preserve()
                    for order,error in (((success,failure),ERROR),((failure,success),ERROR),
                                        ((success,failure,malformed),INVALID),
                                        ((failure,success,foreign),INVALID)):
                        for script in (SET_PROMOTE,GUARDED):
                            outputs=[]
                            for attempt in range(2):
                                with self.subTest(mode=mode,profile=profile,first=order[0].name,attempt=attempt):
                                    rejected=child(script,[stage,destination,'receipt-set','go',len(order),*order,*args],stdout=subprocess.PIPE)
                                    self.assertEqual(rejected.returncode,2,rejected.stderr)
                                    self.assertEqual(rejected.stdout,b'');self.assertEqual(rejected.stderr,error)
                                    outputs.append((rejected.returncode,rejected.stdout,rejected.stderr));preserve()
                            self.assertEqual(outputs[0],outputs[1])
                    # Agreement about failure/unknown remains insufficient for
                    # inspection. Invalid set sizes stop before any receipt read.
                    for count,selected,error in ((2,[unknown,unknown],NO_SUCCESS),
                                                 (2,[failure,failure],NO_SUCCESS),
                                                 (0,[],INVALID),(17,[success]*17,INVALID)):
                        for script in (SET_PROMOTE,GUARDED):
                            rejected=child(script,[stage,destination,'receipt-set','stop',count,*selected,*args],stdout=subprocess.PIPE)
                            self.assertEqual(rejected.returncode,2,rejected.stderr)
                            self.assertEqual(rejected.stdout,b'');self.assertEqual(rejected.stderr,error);preserve()
                    # A separate agreeing-input control proves the tripwire is
                    # live. It does not resolve or discard the retained conflict.
                    call=[stage,destination,'receipt-set','stop',2,success,reference,*args]
                    probe=child(GUARDED,call,stdout=subprocess.PIPE)
                    self.assertEqual(probe.returncode,1);self.assertEqual(probe.stdout,b'')
                    self.assertIn(b'AssertionError: inspection tripwire',probe.stderr);preserve()
                    checked=child(SET_PROMOTE,call,stdout=subprocess.PIPE)
                    self.assertEqual(checked.returncode,73,checked.stderr)
                    self.assertEqual(checked.stderr,b'');self.assertEqual(checked.stdout,stopped.stdout);preserve()
                    # Replay the unchanged agreeing claims after an interrupted
                    # inspection, now against substantively changed stage bytes.
                    # The old success report cannot authorize the new candidate.
                    stage.write_bytes(altered_stage.read_bytes());preserve(altered)
                    for order in ((success,reference),(reference,success)):
                        for script in (SET_PROMOTE,GUARDED):
                            outputs=[]
                            for attempt in range(2):
                                with self.subTest(mode=mode,profile=profile,
                                                  replay=order[0].name,attempt=attempt):
                                    rejected=child(script,[stage,destination,'receipt-set','go',
                                                          len(order),*order,*args],stdout=subprocess.PIPE)
                                    self.assertEqual(rejected.returncode,2,rejected.stderr)
                                    self.assertEqual(rejected.stdout,b'')
                                    self.assertEqual(rejected.stderr,INVALID)
                                    outputs.append((rejected.returncode,rejected.stdout,rejected.stderr))
                                    preserve(altered)
                            self.assertEqual(outputs[0],outputs[1])
                    # Byte agreement and declared success must still reach the
                    # independent content checks and fail against old envelopes.
                    for order in (altered_claims,list(reversed(altered_claims))):
                        report=compare_handoff_receipts(profile,stage.read_bytes(),
                            [p.read_bytes() for p in order],capture_id='fixture:capture')
                        self.assertEqual(report['status'],'supplied_claims_agree')
                        self.assertEqual(report['authority'],'not_assessed')
                        self.assertTrue(all(r['export_outcome']=='declared_success'
                                            for r in report['receipts']))
                        for script in (SET_PROMOTE,GUARDED):
                            outputs=[]
                            for attempt in range(2):
                                with self.subTest(mode=mode,profile=profile,
                                                  matching=order[0].name,attempt=attempt):
                                    rejected=child(script,[stage,destination,'receipt-set','stop',
                                                          len(order),*order,*args],stdout=subprocess.PIPE)
                                    self.assertEqual(rejected.stdout,b'')
                                    if script==GUARDED:
                                        self.assertEqual(rejected.returncode,1)
                                        self.assertIn(b'AssertionError: inspection tripwire',rejected.stderr)
                                    else:
                                        self.assertEqual(rejected.returncode,3,rejected.stderr)
                                        self.assertEqual(rejected.stderr,(INSPECT_ERROR+'\n').encode())
                                    outputs.append((rejected.returncode,rejected.stdout,rejected.stderr))
                                    preserve(altered)
                            self.assertEqual(outputs[0],outputs[1])
                    # Restore only the independently retained fixture bytes.
                    # Keep the altered candidate and every original receipt.
                    stage.write_bytes(retained_stage.read_bytes());preserve()
                    probe=child(GUARDED,call,stdout=subprocess.PIPE)
                    self.assertEqual(probe.returncode,1);self.assertEqual(probe.stdout,b'')
                    self.assertIn(b'AssertionError: inspection tripwire',probe.stderr);preserve()
                    restarted=child(SET_PROMOTE,call,stdout=subprocess.PIPE)
                    self.assertEqual(restarted.returncode,73,restarted.stderr)
                    self.assertEqual(restarted.stderr,b'')
                    self.assertEqual(restarted.stdout,stopped.stdout);preserve()
                    for row in data['memory_export']['records']:
                        self.assertEqual(row['profile'],profile)

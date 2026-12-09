"""Receipt-gated interruption tests use invented files in trusted directories."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from lumina_orion.capture import capture_journal
from lumina_orion.memory import MemoryBank, PROFILES
from test_capture_consistency import read_all
from test_capture_export import EXPORT_SCRIPT
from test_capture_handoff import PROMOTE, child
from test_capture_inspect import files
from test_capture_verification import verify
from test_handoff_receipt import receipt
from test_note_binding import seed

ERROR = b'Capture handoff stopped: receipt evidence unavailable.\n'
GUARDED = PROMOTE.replace('from lumina_orion.capture_inspect import main',
    'from lumina_orion.capture_inspect import main\nfrom unittest.mock import Mock\n'
    'main=Mock(side_effect=AssertionError("inspection tripwire"))')


class CaptureHandoffReceiptTests(unittest.TestCase):
    def test_receipt_refusals_precede_inspection_and_valid_restart_reinspects(self):
        self.assertNotEqual(GUARDED, PROMOTE)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for mode in ('DELETE','WAL'):
                db=root/(mode+'.db');seed(self,db,mode)
                for profile in PROFILES:
                    earlier=json.dumps(capture_journal(db,profile)).encode()+b'\n'
                    MemoryBank(db).add(profile,'source_note','Invented new observation','fixture:receipt-gate')
                    data=capture_journal(db,profile)
                    rows=read_all(db);original=db.read_bytes()
                    for case in ('missing','duplicate','unknown','nonzero','foreign'):
                        for attempt in range(2):
                            with self.subTest(mode=mode,profile=profile,case=case,attempt=attempt):
                                folder=root/(mode+profile+case+str(attempt));folder.mkdir()
                                paths,args,expected=files(folder,data,profile=profile)
                                retained={p:p.read_bytes() for p in paths.values()}
                                archive=folder/'earlier.json';archive.write_bytes(earlier)
                                destination=folder/'current.json';destination.write_bytes(earlier)
                                fd,name=tempfile.mkstemp(dir=folder,suffix='.stage');stage=Path(name)
                                with os.fdopen(fd,'wb') as stream:
                                    exported=child(EXPORT_SCRIPT,['--db',db,'--profile',profile],stdout=stream)
                                self.assertEqual(exported.returncode,0,exported.stderr)
                                self.assertEqual(exported.stderr,b'')
                                staged=stage.read_bytes();self.assertEqual(json.loads(staged),data)
                                self.assertNotEqual(staged,earlier)
                                # Created only by this test from its known exporter
                                # outcome; not a production persistence protocol.
                                known=receipt(profile,staged,exported.returncode)
                                raw=json.dumps(known,separators=(',',':')).encode()
                                saved=folder/'receipt.json';saved.write_bytes(raw)
                                reference=folder/'receipt.retained';reference.write_bytes(raw)
                                args[args.index('--capture')+1]=str(stage)
                                call=[stage,destination,'receipt','stop',saved,*args]
                                stopped=child(PROMOTE,call,stdout=subprocess.PIPE)
                                self.assertEqual(stopped.returncode,73,stopped.stderr)
                                self.assertEqual(stopped.stderr,b'')
                                self.assertEqual(json.loads(stopped.stdout),verify(data,expected,profile=profile))
                                self.assertEqual(stage.read_bytes(),staged)
                                self.assertEqual(destination.read_bytes(),earlier)
                                call[3]='go'
                                if case=='missing':saved.unlink()
                                elif case=='duplicate':saved.write_bytes(raw[:-1]+b',"export_status":0}')
                                else:
                                    changed=dict(known)
                                    if case=='unknown':changed['export_status']=None
                                    elif case=='nonzero':changed['export_status']=2
                                    else:changed['profile']=PROFILES[(PROFILES.index(profile)+1)%len(PROFILES)]
                                    saved.write_text(json.dumps(changed),encoding='utf-8')
                                faulty=saved.read_bytes() if saved.exists() else None
                                entries=set(folder.iterdir())
                                def preserve():
                                    self.assertEqual(stage.read_bytes(),staged)
                                    self.assertEqual(destination.read_bytes(),earlier)
                                    self.assertEqual(archive.read_bytes(),earlier)
                                    self.assertEqual(reference.read_bytes(),raw)
                                    self.assertEqual({p:p.read_bytes() for p in retained},retained)
                                    self.assertEqual(read_all(db),rows);self.assertEqual(db.read_bytes(),original)
                                try:
                                    for script in (PROMOTE,GUARDED):
                                        rejected=child(script,call,stdout=subprocess.PIPE)
                                        self.assertEqual(rejected.returncode,2,rejected.stderr)
                                        self.assertEqual(rejected.stdout,b'');self.assertEqual(rejected.stderr,ERROR)
                                        self.assertEqual(set(folder.iterdir()),entries)
                                        self.assertEqual(saved.read_bytes() if saved.exists() else None,faulty)
                                        preserve()
                                finally:
                                    # Restore only independently retained fixture
                                    # bytes; never rebuild from the leftover stage.
                                    saved.write_bytes(reference.read_bytes())
                                # A live tripwire must now fail, proving a valid
                                # receipt reaches fresh inspection before replacement.
                                probe=child(GUARDED,call,stdout=subprocess.PIPE)
                                self.assertEqual(probe.returncode,1)
                                self.assertEqual(probe.stdout,b'')
                                self.assertIn(b'AssertionError: inspection tripwire',probe.stderr)
                                preserve();self.assertEqual(saved.read_bytes(),raw)
                                restarted=child(PROMOTE,call,stdout=subprocess.PIPE)
                                self.assertEqual(restarted.returncode,0,restarted.stderr)
                                self.assertEqual(restarted.stderr,b'');self.assertEqual(restarted.stdout,stopped.stdout)
                                self.assertFalse(stage.exists());self.assertEqual(destination.read_bytes(),staged)
                                self.assertEqual(saved.read_bytes(),raw);self.assertEqual(reference.read_bytes(),raw)
                                self.assertEqual(archive.read_bytes(),earlier)
                                self.assertEqual({p:p.read_bytes() for p in retained},retained)
                                self.assertEqual(read_all(db),rows);self.assertEqual(db.read_bytes(),original)
                                for row in data['memory_export']['records']:
                                    self.assertEqual(row['profile'],profile)

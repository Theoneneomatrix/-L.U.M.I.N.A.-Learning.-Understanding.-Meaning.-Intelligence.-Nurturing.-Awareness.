"""Synthetic single-writer caller protocol, not an installed handoff command."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lumina_orion.capture import capture_journal
from lumina_orion.capture_export import OUTPUT_ERROR
from lumina_orion.memory import MemoryBank, PROFILES
from test_capture_consistency import read_all
from test_capture_export import EXPORT_SCRIPT
from test_capture_inspect import ERROR as INSPECT_ERROR, files
from test_capture_verification import verify
from test_note_binding import seed


DENY = '''import socket,sys
def denied(*a,**k): raise AssertionError("network disabled")
socket.socket.connect=denied
socket.create_connection=denied
sys.modules["openai"]=None
'''

FAULT_EXPORT = DENY + '''from types import SimpleNamespace
from lumina_orion.capture_export import main
mode=sys.argv.pop(1)
real=sys.stdout
class Fault:
    def write(self,data):
        if mode=="prefix":
            real.buffer.write(data[:17]); real.buffer.flush()
            raise OSError("invented delivery fault")
        return real.buffer.write(data)
    def flush(self):
        real.buffer.flush()
        raise OSError("invented flush fault after complete bytes")
sys.stdout=SimpleNamespace(buffer=Fault())
try: status=main(sys.argv[1:])
finally: sys.stdout=real
raise SystemExit(status)
'''

# The supplied export status is fixture knowledge, not a persistent receipt.
# Re-run inspection on every invocation, including after a controlled exit.
PROMOTE = DENY + '''import os
from lumina_orion.capture_inspect import main
stage,destination,status,checkpoint=sys.argv[1:5]
if status=="receipt":
    from lumina_orion.handoff_receipt import inspect_handoff_receipt, MAX_RECEIPT_BYTES, MAX_STAGE_BYTES
    receipt=sys.argv.pop(5)
    args=sys.argv[5:]
    try:
        profile=args[args.index("--profile")+1]
        identity=args[args.index("--capture-id")+1]
        with open(receipt,"rb") as stream: payload=stream.read(MAX_RECEIPT_BYTES+1)
        with open(stage,"rb") as stream: staged=stream.read(MAX_STAGE_BYTES+1)
        report=inspect_handoff_receipt(profile,staged,payload,capture_id=identity)
        if report["export_outcome"]!="declared_success": raise ValueError("No supplied success claim")
    except (OSError,ValueError,IndexError):
        print("Capture handoff stopped: receipt evidence unavailable.",file=sys.stderr)
        raise SystemExit(2)
    # Trusted test fixture policy only; the supplied claim is not authenticated.
    status="0"
if status=="unknown":
    print("Capture handoff stopped: export status unavailable.",file=sys.stderr)
    raise SystemExit(2)
if int(status)!=0: raise SystemExit(2)
status=main(sys.argv[5:])
if status: raise SystemExit(3)
sys.stdout.flush()
if checkpoint=="stop": os._exit(73)
try:
    os.replace(stage,destination)
except OSError:
    print("Capture handoff failed: replacement did not complete.",file=sys.stderr)
    raise SystemExit(4)
'''


def child(script, args, **kwargs):
    return subprocess.run([sys.executable, "-c", script, *map(str, args)],
                          stderr=subprocess.PIPE, timeout=15,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), **kwargs)


class CaptureHandoffTests(unittest.TestCase):
    def exercise(self, cases):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for mode in ("DELETE", "WAL"):
                db = root/(mode + ".sqlite3"); seed(self, db, mode)
                for profile in PROFILES:
                    folder = root/(mode + profile); folder.mkdir()
                    earlier = json.dumps(capture_journal(db, profile)).encode() + b"\n"
                    # New data differs from the retained capture; a no-op cannot
                    # masquerade as a successful promotion.
                    MemoryBank(db).add(profile, "source_note", "Invented new observation", "fixture:handoff")
                    data = capture_journal(db, profile)
                    paths, args, expected = files(folder, data, profile=profile)
                    retained = {p: p.read_bytes() for p in paths.values()}
                    archive = folder/"earlier.json"; archive.write_bytes(earlier)
                    destination = folder/"current.json"
                    original = db.read_bytes(); rows = read_all(db)
                    for case in cases:
                        for attempt in range(2):
                            with self.subTest(mode=mode, profile=profile, case=case, attempt=attempt):
                                destination.write_bytes(earlier)
                                fd, name = tempfile.mkstemp(dir=folder, suffix=".stage")
                                stage = Path(name)
                                with os.fdopen(fd, "wb") as stream:
                                    fault = case in ("prefix", "flush")
                                    exported = child(FAULT_EXPORT if fault else EXPORT_SCRIPT,
                                                     ([case] if fault else []) +
                                                     ["--db", db, "--profile", profile], stdout=stream)
                                self.assertEqual(exported.returncode, 2 if fault else 0)
                                self.assertEqual(exported.stderr, (OUTPUT_ERROR+"\n").encode() if fault else b"")
                                if case == "prefix":
                                    self.assertEqual(stage.stat().st_size, 17)
                                else:
                                    self.assertEqual(json.loads(stage.read_bytes()), data)
                                if case == "mismatch":
                                    changed = json.loads(stage.read_bytes())
                                    changed["memory_export"]["records"][0]["text"] += " altered"
                                    stage.write_text(json.dumps(changed), encoding="utf-8")
                                inspect_args = args.copy()
                                inspect_args[inspect_args.index("--capture")+1] = str(stage)
                                staged = stage.read_bytes()
                                target = destination
                                if case == "replace_error":
                                    target = folder/"blocked"
                                    target.mkdir(exist_ok=True)
                                    (target/"retained.json").write_bytes(earlier)
                                interrupted = case.startswith("interrupted")
                                promote_args = [stage, target, exported.returncode,
                                                "stop" if interrupted else "go", *inspect_args]
                                promoted = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                if case == "replace_error":
                                    # The real filesystem rejects replacing a nonempty
                                    # directory with a file; inspection still succeeded.
                                    self.assertEqual(promoted.returncode, 4)
                                    self.assertEqual(promoted.stderr, b"Capture handoff failed: replacement did not complete.\n")
                                    self.assertEqual(json.loads(promoted.stdout), verify(data, expected, profile=profile))
                                    self.assertEqual(stage.read_bytes(), staged)
                                    self.assertEqual(destination.read_bytes(), earlier)
                                    self.assertEqual((target/"retained.json").read_bytes(), earlier)
                                    self.assertEqual(list(target.iterdir()), [target/"retained.json"])
                                    # Correct only the disposable target; revalidate in
                                    # a new caller rather than trusting the old report.
                                    promote_args[1] = destination
                                    restarted = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                    self.assertEqual(restarted.returncode, 0, restarted.stderr)
                                    self.assertEqual(restarted.stderr, b"")
                                    self.assertEqual(restarted.stdout, promoted.stdout)
                                    self.assertEqual(destination.read_bytes(), staged)
                                    self.assertFalse(stage.exists())
                                    self.assertEqual((target/"retained.json").read_bytes(), earlier)
                                elif fault or case == "mismatch":
                                    self.assertEqual(promoted.returncode, 2 if fault else 3)
                                    self.assertEqual(promoted.stdout, b"")
                                    self.assertEqual(promoted.stderr, b"" if fault else (INSPECT_ERROR+"\n").encode())
                                    self.assertEqual(destination.read_bytes(), earlier)
                                    self.assertEqual(stage.read_bytes(), staged)
                                else:
                                    if interrupted:
                                        self.assertEqual(promoted.returncode, 73)
                                        self.assertEqual(promoted.stderr, b"")
                                        self.assertEqual(json.loads(promoted.stdout), verify(data, expected, profile=profile))
                                        self.assertEqual(destination.read_bytes(), earlier)
                                        self.assertEqual(stage.read_bytes(), staged)
                                        promote_args[3] = "go"
                                        if case == "interrupted_unknown_status":
                                            # The test withholds its known status. Valid
                                            # bytes and the old report cannot replace it.
                                            promote_args[2] = "unknown"
                                            guarded = PROMOTE.replace(
                                                "status=main(sys.argv[5:])",
                                                'raise AssertionError("inspection must not run")')
                                            self.assertNotEqual(guarded, PROMOTE)
                                            entries = set(folder.iterdir())
                                            try:
                                                for caller in (PROMOTE, guarded):
                                                    rejected = child(caller, promote_args, stdout=subprocess.PIPE)
                                                    self.assertEqual(rejected.returncode, 2)
                                                    self.assertEqual(rejected.stdout, b"")
                                                    self.assertEqual(rejected.stderr,
                                                        b"Capture handoff stopped: export status unavailable.\n")
                                                    self.assertEqual(stage.read_bytes(), staged)
                                                    self.assertEqual(destination.read_bytes(), earlier)
                                                    self.assertEqual(archive.read_bytes(), earlier)
                                                    self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                                                    self.assertEqual(read_all(db), rows)
                                                    self.assertEqual(db.read_bytes(), original)
                                                    self.assertEqual(set(folder.iterdir()), entries)
                                            finally:
                                                # Fixture knowledge restored for a new
                                                # positive control, not inferred from disk.
                                                promote_args[2] = exported.returncode
                                        elif case == "interrupted_changed":
                                            # Change only the stage after a successful
                                            # report. Keep the original envelopes fixed.
                                            changed = json.loads(staged)
                                            changed["memory_export"]["records"][0]["text"] += " altered after stop"
                                            stage.write_text(json.dumps(changed), encoding="utf-8")
                                            altered = stage.read_bytes()
                                            self.assertNotEqual(altered, staged)
                                            rejected = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                            self.assertEqual(rejected.returncode, 3)
                                            self.assertEqual(rejected.stdout, b"")
                                            self.assertEqual(rejected.stderr, (INSPECT_ERROR+"\n").encode())
                                            self.assertEqual(stage.read_bytes(), altered)
                                            self.assertEqual(destination.read_bytes(), earlier)
                                            self.assertEqual(archive.read_bytes(), earlier)
                                            self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                                            self.assertEqual(read_all(db), rows)
                                            self.assertEqual(db.read_bytes(), original)
                                            # Positive control: restore the original
                                            # exported bytes, not regenerated bindings.
                                            stage.write_bytes(staged)
                                        elif case == "interrupted_missing":
                                            # Retain the exact file elsewhere, making
                                            # only the originally inspected path absent.
                                            parked = folder/(stage.name + ".retained")
                                            self.assertFalse(parked.exists())
                                            stage.rename(parked)
                                            entries = set(folder.iterdir())
                                            rejected = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                            self.assertEqual(rejected.returncode, 3)
                                            self.assertEqual(rejected.stdout, b"")
                                            self.assertEqual(rejected.stderr, (INSPECT_ERROR+"\n").encode())
                                            self.assertFalse(stage.exists())
                                            self.assertEqual(set(folder.iterdir()), entries)
                                            self.assertEqual(parked.read_bytes(), staged)
                                            self.assertEqual(destination.read_bytes(), earlier)
                                            self.assertEqual(archive.read_bytes(), earlier)
                                            self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                                            self.assertEqual(read_all(db), rows)
                                            self.assertEqual(db.read_bytes(), original)
                                            # Positive control: put back the retained
                                            # file; do not regenerate it or its bindings.
                                            parked.rename(stage)
                                        elif case.startswith("interrupted_missing_"):
                                            # Keep the exported candidate fixed. Losing a
                                            # reference cannot authorize rebuilding it.
                                            missing = paths[case.removeprefix("interrupted_missing_")]
                                            parked = missing.with_suffix(".retained")
                                            self.assertFalse(parked.exists())
                                            missing.rename(parked)
                                            try:
                                                entries = set(folder.iterdir())
                                                rejected = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                                self.assertEqual(rejected.returncode, 3)
                                                self.assertEqual(rejected.stdout, b"")
                                                self.assertEqual(rejected.stderr, (INSPECT_ERROR+"\n").encode())
                                                self.assertFalse(missing.exists())
                                                self.assertEqual(set(folder.iterdir()), entries)
                                                self.assertEqual(parked.read_bytes(), retained[missing])
                                                self.assertEqual(stage.read_bytes(), staged)
                                                self.assertEqual(destination.read_bytes(), earlier)
                                                self.assertEqual(archive.read_bytes(), earlier)
                                                self.assertEqual({p: p.read_bytes() for p in retained if p != missing},
                                                                 {p: b for p, b in retained.items() if p != missing})
                                                self.assertEqual(read_all(db), rows)
                                                self.assertEqual(db.read_bytes(), original)
                                            finally:
                                                # Restore only the exact reference, even
                                                # if a regression fails this subcase.
                                                parked.rename(missing)
                                        elif case.startswith("interrupted_malformed_"):
                                            reference = paths[case.rsplit("_", 1)[1]]
                                            raw = retained[reference]
                                            self.assertTrue(raw.startswith(b"{"))
                                            malformed = (b"{" if "_truncated_" in case else
                                                         b'{"version":999,' + raw[1:])
                                            if "_duplicate_" in case:
                                                # Default decoding discards the first
                                                # version; strict inspection must not.
                                                self.assertEqual(json.loads(malformed), json.loads(raw))
                                            parked = reference.with_suffix(".retained")
                                            self.assertFalse(parked.exists())
                                            reference.rename(parked)
                                            try:
                                                reference.write_bytes(malformed)
                                                entries = set(folder.iterdir())
                                                rejected = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                                self.assertEqual(rejected.returncode, 3)
                                                self.assertEqual(rejected.stdout, b"")
                                                self.assertEqual(rejected.stderr, (INSPECT_ERROR+"\n").encode())
                                                self.assertEqual(set(folder.iterdir()), entries)
                                                self.assertEqual(reference.read_bytes(), malformed)
                                                self.assertEqual(parked.read_bytes(), raw)
                                                self.assertEqual(stage.read_bytes(), staged)
                                                self.assertEqual(destination.read_bytes(), earlier)
                                                self.assertEqual(archive.read_bytes(), earlier)
                                                self.assertEqual({p: p.read_bytes() for p in retained if p != reference},
                                                                 {p: b for p, b in retained.items() if p != reference})
                                                self.assertEqual(read_all(db), rows)
                                                self.assertEqual(db.read_bytes(), original)
                                            finally:
                                                # Restore only the exact retained input,
                                                # including when a regression is detected.
                                                parked.replace(reference)
                                        # Another fresh caller must revalidate.
                                        restarted = child(PROMOTE, promote_args, stdout=subprocess.PIPE)
                                        self.assertEqual(restarted.stdout, promoted.stdout)
                                        promoted = restarted
                                    self.assertEqual(promoted.returncode, 0, promoted.stderr)
                                    self.assertEqual(promoted.stderr, b"")
                                    self.assertEqual(json.loads(promoted.stdout), verify(data, expected, profile=profile))
                                    self.assertEqual(destination.read_bytes(), staged)
                                    self.assertFalse(stage.exists())
                                    for row in (data["memory_export"]["records"] +
                                                data["memory_export"]["results"] + data["saved_intents"]):
                                        self.assertEqual(row["profile"], profile)
                                self.assertEqual(archive.read_bytes(), earlier)
                                self.assertEqual({p: p.read_bytes() for p in retained}, retained)
                                self.assertEqual(read_all(db), rows)
                                self.assertEqual(db.read_bytes(), original)

    def test_failed_delivery_and_mismatched_bindings_never_replace_earlier(self):
        self.exercise(("prefix", "flush", "mismatch"))

    def test_validated_promotion_and_fresh_caller_after_interruption(self):
        self.exercise(("success", "interrupted"))

    def test_validated_stage_replacement_failure_and_fresh_caller_recovery(self):
        self.exercise(("replace_error",))

    def test_changed_stage_after_interruption_is_rejected_before_replacement(self):
        self.exercise(("interrupted_changed",))

    def test_unknown_export_status_after_interruption_stops_before_inspection(self):
        self.exercise(("interrupted_unknown_status",))

    def test_missing_stage_after_interruption_is_not_recreated_or_promoted(self):
        self.exercise(("interrupted_missing",))

    def test_missing_comparison_envelopes_after_interruption_are_not_regenerated(self):
        self.exercise(("interrupted_missing_notes", "interrupted_missing_requests",
                       "interrupted_missing_results"))

    def test_malformed_comparison_envelopes_after_interruption_are_not_promoted(self):
        self.exercise(tuple("interrupted_malformed_" + kind + "_" + name
                            for name in ("notes", "requests", "results")
                            for kind in ("truncated", "duplicate")))

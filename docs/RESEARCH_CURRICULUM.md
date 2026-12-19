# Offline research curriculum

This is a deterministic starter exercise set, not an AI worker or model training
system. It uses only Python's standard library, never calls a model or network,
and does not read or write a memory database. Use invented answers and keep any
saved submissions or reports private. No credentials are needed.

## Exercises and rubric

The versioned `research-foundations-v1` catalog contains eight invented cases:
four practice cases and four evaluation cases, each split containing nine
structured decisions. They cover claim/evidence/inference roles, copied source
origins, corrections, and missing evidence. Source observations are evidence for
the limited fictional observation described; they do not certify broader truth.

Each correct decision earns one point. A wrong or omitted answer earns zero,
with the denominator fixed at all nine decisions in that split. Unknown case or
question IDs, choices outside the supplied list, mismatched profile/split/version,
and malformed submissions are errors rather than silently ignored answers.
The report includes correct/total, score, missing count, and per-question feedback.
These scores measure choices in this catalog, not prose quality, source authenticity,
research competence, wellbeing, general intelligence, or improvement of a model.

Practice and evaluation IDs are disjoint. **Both cases and reference answers are
public in the code.** The evaluation split is not a secret or guaranteed unseen
holdout. Copying the reference answers can earn full credit. The test suite
validates the grader with explicit fixtures; no model has been evaluated or shown
to improve by those tests. Later comparisons need independent fresh tasks,
recorded model/prompt/source versions, and a controlled evaluation protocol.

## Running from a checkout

Set `PYTHONPATH` to `src` as described in [local setup](LOCAL_MEMORY.md).

```text
python -m lumina_orion.curriculum show --split practice
python -m lumina_orion.curriculum show --split evaluation
python -m lumina_orion.curriculum grade orion --split practice --answers submission.json
```

Create a local UTF-8 JSON submission with this shape (the omitted answers below
are deliberately scored zero):

```json
{
  "version": 1,
  "curriculum_id": "research-foundations-v1",
  "profile": "orion",
  "split": "practice",
  "answers": {
    "p-origins": {"origins": "one", "independent": "no"}
  }
}
```

Use the exact case/question IDs and choice strings printed by `show`. Profiles
are `orion`, `aurora`, `theo`, `elysia`, and `selene`; a submission must match the
explicitly requested profile. They label a score, not separate agents or OS-level
access controls. All use the same starter exercises; track-specific extensions
are future work. `grade` reads at most 100000 bytes, rejects duplicate JSON keys,
and prints JSON only after successful validation. Errors exit with status 2 and
no report on stdout. A successful grade, including a zero score, exits with 0.
The grader executes no submission content and creates no files. Repeating it in
a fresh process on the same submission yields the same report.

Python callers can use `exercises(split)` and
`grade(submission, profile="orion", split="practice")`. These return independent
data structures without modifying the submission or stored catalog.

## Recording a reproducible baseline

Before grading, save the exact submission and its authorship context separately
from the exercise catalog. Record the repository commit, curriculum/split/rubric
versions, task prompt, available sources, prior exposure to public answers or
reference tests, and any hints or assistance. If the model revision is unavailable,
say so. An exposed attempt must not be reported as an unseen holdout.

Keep the initial submission unchanged after feedback. Retain the raw grader
report, wrong and missing decisions (or an explicit empty list), runtime version,
input/report hashes, and a reproduction recipe. Use a fresh process to check that
the same input produces the same report and leaves the input unchanged. Keep a
profile-mismatch rejection check separate from the score; profile labels are not
access controls or separate learners.

A later attempt needs its own submission, report and assistance record. Report
the measured score change only for a comparable protocol; without a prior
comparable baseline, improvement is not measured. Identical reruns establish
reproducibility, not learning. Preserve failed cases before considering exercise
or rubric changes, and version any such changes rather than replacing the
baseline. Submissions, reports and individual feedback remain private.

## Offline evaluation context bindings

`lumina_orion.evaluation_context` adds two pure Python functions:
`bind_evaluation_context(profile, submission_raw, report_raw, context=context)`
and `require_evaluation_context(profile, submission_raw, report_raw, expected,
context=context)`. They perform no file, database, network or model operations.
The caller retains the original byte inputs and returned envelope separately;
the helper does not save them or overwrite an earlier attempt.

Supply exact UTF-8 JSON `bytes`, each 1..100000 bytes. Duplicate keys, non-finite
numbers, invalid encoding, and mismatched current curriculum/profile/split/version
identity fields are rejected. The helper does **not** validate answers or regrade
the report: compatible identity fields do not establish that grading completed or
that the reported score is correct. Other payload fields remain opaque JSON.

Context requires exactly these four fields:

```json
{
  "prompt_version": "fixture-prompt:1",
  "source_versions": [{"locator": "fixture:catalog", "version": "public-v1"}],
  "exposure": "disclosed",
  "assistance": "none_declared"
}
```

`exposure` is `disclosed`, `none_declared`, or `unknown`; `assistance` is
`provided`, `none_declared`, or `unknown`. These are declarations, not verified
conditions. Retain the actual exposure/assistance details with the private attempt
record. An explicit empty source list is allowed; omission is rejected. Source
order and exact identifier text matter. There are at most 64 source declarations;
prompt/source versions are at most 200 UTF-8 bytes and locators at most 2000.
The complete canonical envelope is limited to 100000 ASCII bytes.

The v1 scheme binds SHA-256 digests of the exact submission/report bytes and the
detached context to the supported curriculum identity. Its own domain-separated
digest uses ASCII JSON with sorted keys, compact separators, ASCII escaping and
non-finite output disabled. This is a local scheme, not a general JSON
canonicalization standard. Even a whitespace-only input edit conflicts with a
retained envelope. A prompt/source version or assistance-label change requires a
separate envelope; the existing reference must not be regenerated from a candidate
merely to make verification succeed.

Matching proves only agreement with the supplied reference. Replacing both the
candidate and reference bypasses the comparison. Source locators are never
opened; version declarations do not authenticate their content. Profile matching
is not access control. No authorship, independent understanding, learning gain,
permission, inspection completion, retention policy or durable storage is
established. Metadata and hashes can remain linkable; keep real evaluation
records private. The grader, exercise catalog and scoring rubric are unchanged.

## Decoding a retained evaluation envelope

Use `decode_evaluation_context(profile, envelope_raw)` before passing a saved
reference to `require_evaluation_context`. The new function takes exact UTF-8
JSON `bytes` (1..100000 bytes), returns detached data, and performs no file,
database, model or network operations. Retain the original bytes separately;
this decoder does not rewrite, save or replace them.

It rejects duplicate decoded keys at any level, non-finite numbers (including
float overflow), invalid UTF-8, unsupported shapes, unknown fields, and versions
other than exact integer 1. Both envelope and rubric versions reject booleans,
floats and strings. Current scheme, curriculum, requested profile and supported
split must match. Context follows the existing exact four-field contract, with
no defaults for missing exposure or assistance. Digests must be 64 lowercase
hexadecimal characters. The existing canonical ASCII size limit also applies;
Unicode escaping can make this larger than the raw UTF-8 input.

Key order, JSON whitespace and equivalent Unicode escaping in the envelope may
vary; exact decoded identifier text and source order remain significant. Its
internal digest is recomputed under the unchanged v1 scheme. This checks
self-consistency only: someone replacing declarations and the digest can pass.
It does not compare submission/report bytes, authenticate an envelope, regrade
scores, observe completed work or establish understanding. Still compare the
candidate using `require_evaluation_context` and an independently retained
reference. Foreign-profile refusal checks labels, not access control.

There is no installed CLI, file adapter, durable-storage guarantee or journal
integration for these helpers. Real evaluation records remain private.

## Inspecting candidate bytes against a retained envelope

`inspect_evaluation_context(profile, submission_raw, report_raw, expected_raw,
context=context)` composes the decoder and verifier. It finishes decoding and
validating the retained reference before candidate JSON parsing begins. A malformed
or foreign-profile reference refuses before that candidate boundary is entered.
It never regenerates the reference to make a conflict disappear.

The function performs no I/O and returns a detached matching envelope only after
both stages return normally. Invalid input or a comparison conflict raises
`ValueError` with a fixed message that omits private input and parser diagnostics.
Other unexpected exceptions propagate; they must not be interpreted as matches.
An entered call, a partial parse, cleanup, or a caller's process exit code is not
evidence of a returned comparison result. Refusal does not establish any wider
task outcome, export failure, or change to stored files.

All existing byte limits, exact-context rules and interpretation limits apply.
Matching is not score validation, source authenticity, independent understanding
or permission. Profile checks remain label consistency, not access control.
The caller must retain the reference independently and preserve its original
bytes. No CLI, file adapter, database integration or external access is added.

## Real grader report integration coverage

The restart integration test retains a report from the unchanged real grader
with two wrong and two missing decisions: 5/9 correct, two missing. Across all
five profile labels, fresh processes return identical inspection results and
retain every decision and original fixture byte. Foreign labels and an altered
score against the original reference refuse. Replacing both the report and its
reference passes byte comparison, while separate regrading still returns 5/9.
This control demonstrates that inspection does not validate scores. Fixture
answers are authored and exposed; this is software coverage, not a learning
evaluation, authenticity check or durable-storage guarantee.

## Checking agreement with the current grader

`check_evaluation_report(profile, submission_raw, report_raw, split=split)`
separately regrades a supplied submission using the unchanged grader and compares
the complete report. It performs no I/O or storage and neither reads nor rebuilds
a retained context reference. Keep the original bytes with the caller.

Both inputs follow the existing strict 1..100000-byte UTF-8 JSON-object decoder.
Invalid JSON, invalid submissions and mismatched profile/curriculum/split/rubric
identities raise a fixed `ValueError` without private diagnostics. Unexpected
exceptions propagate. A valid-identity report with conflicting values, missing or
extra content returns an explicit Boolean `report_consistent=False`. Normal
return with False differs from an unavailable check that raises.

Comparison ignores object key order, whitespace and equivalent JSON escapes.
Array order and exact decoded Boolean/integer/float distinctions remain
significant (including the JSON representation of signed zero). The detached
result declares scope `agreement_with_current_grader_only`; a nonempty result
dictionary is truthy even when its `report_consistent` field is False.

A report can agree at 1/9 correct with seven missing decisions. Replacing a
forged report and byte reference may pass context inspection while this separate
check returns False. Agreement is not authenticity, independent understanding,
learning gain, access control or permission. No installed CLI or combined
inspection gate is added; the grader, rubric and exercises are unchanged.

## Combined restart observation coverage

A test-only caller runs retained byte/context inspection before the separate
report-consistency check. Seventy fresh processes cover all five profile labels:
twenty consistent 5/9 reports (including recovery runs), ten altered reports
rejected against the original reference, ten forged reports matching a replaced
reference but returning `report_consistent=False`, ten injected grader failures,
and twenty foreign-label refusals. Refused inspection never calls the report
checker. Failure leaves report assessment unavailable, not False; a later normal
restart still agrees with the original low-scoring report.

Paired observations match. Every run preserves all fixture bytes and directory
entries, including wrong/missing decisions, both reports, the independently
retained reference and an earlier destination. Expected wrong/missing decisions
and aggregate scores are explicitly asserted against the public scenarios.
These are authored software fixtures, not an unseen learning assessment or proof
of user understanding. No combined production gate, storage adapter or CLI is
added. Ordinary process restarts do not establish power-loss durability, access
control or freedom from errors shared with the unchanged grader.

## Comparing saved attempts offline

### Read-only command

From a checkout with `PYTHONPATH=src`, run:

```text
python -m lumina_orion.evaluation_comparison orion --split evaluation --before-submission before.json --before-report before-report.json --before-context before-context.json --after-submission after.json --after-report after-report.json --after-context after-context.json
```

All six paths and the requested profile/split are required. Context files contain
the four-field context declaration shown above, not retained binding envelopes.
Each explicit file is opened in binary read mode and read at most 100001 bytes;
only 1..100000 bytes are accepted. Context uses the same strict duplicate-key,
finite-number JSON-object decoder as submissions/reports. Missing fields have no
defaults. The existing helper validates identity and report consistency before
comparison; the command never changes the grader or exercises.

Success exits 0 and prints one complete JSON comparison. Expected input/file
errors exit 2, print a fixed diagnostic on stderr and leave stdout empty.
Unexpected failures propagate without a success result. Help/argument errors use
argparse diagnostics. There is no destination option, journal/database write,
network/model call or automatic correction of declarations. Keep input records
private and preserve original context separately from corrections or later
reconstructions. Caller-controlled shell redirection can overwrite files; do not
redirect output onto an input or an existing retained record.

The command compares current-rubric scores and declared context only. It does not
authenticate sources, verify an independently retained reference, establish
learning, decide whether assistance was appropriate, or confer access control.
Fresh-process tests cover both splits and all profiles using invented fixtures;
restart agreement is not power-loss durability. Other context/inspection helpers
remain Python-only APIs.

`evaluation_comparison.compare_evaluation_attempts(profile,
before_submission_raw, before_report_raw, after_submission_raw, after_report_raw,
split=split, before_context=before_context, after_context=after_context)` is a
pure Python helper. Supply exact saved bytes and the existing context declaration
shape (prompt/source versions, exposure and assistance). It validates each report
with `check_evaluation_report` before comparing. Both attempts must belong to the
requested profile, current curriculum, split and rubric version; inconsistent or
invalid inputs raise a fixed `ValueError`. Unexpected checker failures propagate.
No partial comparison or zero delta is returned on refusal or failure.

The detached result contains before/after correct and missing counts, total,
`correct_delta` (points), `score_delta` (fraction), and changed decisions with their
answers and correctness flags. A zero delta may still contain changed decisions,
including gains offset by losses. Missing answers remain explicit null values.
Separate identity fields report exact submission/report byte equality, equality
of validated declared context, and each newly computed context binding digest.
Different serialization can change byte identity without changing any decision.
Changed assistance or exposure is reported, not silently treated as equivalent.

These computed digests are not independently retained reference checks. Context
is supplied by the caller and is not authenticated. Comparison uses the current
grader for both attempts and refuses historical incompatible identities; it does
not replay old rubric implementations or establish that the grader is correct.
Keep original submissions, reports, context and any independent references.
The helper performs no file I/O, storage, model calls or network access; the
separate read-only command above handles files. Neither provides a permission
gate or automatic learning judgment. A positive delta is only
a change on this fixed synthetic rubric, not evidence of understanding or learning.

## Next validation step

Collect a separately authored synthetic answer attempt, retain it unchanged, and
grade it with this fixed rubric. Diagnose errors before changing the exercises.
Do not use this starter score to grant permissions or declare an autonomous worker
ready for real archives. The memory reconciliation work remains unfinished.

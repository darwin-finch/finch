# Execution evidence

A requested lane is policy, a resolved model is configuration, and the runtime model is an observation. None establishes the others. Record delegation attempts so model routing and review compute are inspectable without reconstructing a conversation. Evidence is advisory, separate from `work-claim:v1`, and grants no readiness, ownership, or integration authority.

## Before dispatch

At coordinator startup, inspect the active [harness](../harnesses) and its lane configuration with [lane_audit.py](../scripts/lane_audit.py). Record unavailable lanes and any explicit fallback. Inspect once per session and refresh if configuration changes; a configured lane is not runtime proof.

For every actual delegated task, including contract authoring, contract review, implementation, review, finding verification, repair, sibling work, and resumed work, emit an **intent** before calling the native mechanism. Use the existing packet's lane and [resolution rules](task-packet.md#model-lane). Generate a globally unique attempt ID, and keep the task ID stable across resumed attempts. A resumed invocation uses a new attempt ID and `resumes_attempt` naming the previous invocation; do not count it as another ticket. A coordinator doing work itself can record an invocation with lane `not_applicable` if it lacks a delegated lane objective.

Keep one private JSONL journal per coordinator session at `<git-common-dir>/software-factory/execution-evidence-v1/<session-id>.jsonl`, shared across this clone's worktrees but outside commits. Generate a unique session ID and use restrictive permissions; do not have workers race to append to one shared file. The `journal-path` command locates it without writing; `--local` reports or exports all of this clone's journals. Keep the intent even if scheduling fails. Record one immutable terminal event when that invocation returns, errors, fails to schedule, or is cancelled. `scheduling_failed` means no observed worker execution: it cannot include a worker-model observation or positive worker counters. If execution is established but the task failed to return evidence, use `failed`. An elapsed scheduling-attempt duration is permitted on a scheduling failure, with a counter-definition ID identifying scheduler overhead. A crash may leave the intent outstanding. A terminal with no supplied intent is a missing-census diagnostic, not an observed complete attempt.

The emitter writes validated events to stdout and never posts, modifies a tracker, or launches a worker. The coordinator owns storing the output and checking it succeeded. Report recording failures explicitly; absent or failed evidence collection must not silently become success or block otherwise-authorized delivery.

## Model observation

Use the closed [execution evidence v1 schema](../schemas/execution-evidence.v1.schema.json). A launch resolution is `explicit`, `inherited`, or `unavailable`; the last cannot name a resolved model. An inherited parent/default model remains a fallback even when its native runtime ID matches. Record a model identity as `concrete` only if its name identifies a specific comparable model; an unpinned alias is `alias`, and no model name is `unknown`. Use the same canonical ID namespace on both sides when comparing.

A terminal model observation has one source:

- `native`: supplied native metadata explicitly identifies the actual model for this attempt. Name the event/record type and non-secret locator in provenance.
- `reported`: the agent or operator reported a model; this is not native runtime evidence.
- `not_observed`: no usable actual-model observation; model ID and provenance are null.

Configuration, requested model, role, and a known parent model are **not** native actual-model observations. Never relabel an alias, a configuration file, or a worker's own assertion as a concrete native execution. The reporter checks evidence shape and comparisons, not the authenticity of supplied provenance. Use optional `agent_role`, `inherited_history`, and `reasoning_effort` on intent to describe launch configuration, not as proof of runtime settings. Where applicable include the candidate commit (`--candidate FULL_SHA`), contract revision/locator, round ID, perspective(s), and finding ID so later analysis can attribute costs to the exact work. Never multiply the attempt's counters by the number of grouped perspectives.

## Resource observations

Include only counters available for that invocation. Use an exclusive-attempt delta, not a cumulative session total, inclusive parent+children total, or a resumed worker's lifetime total. If the native counter cannot isolate the invocation or be safely differenced, omit it. Keep native versus reported counter provenance explicit. Use a versioned `definition` ID naming the collector and counter semantics (for example `runtime-counters-v1`), and change it whenever semantics change. Counter units are fixed by field name (tokens, invocation counts, elapsed milliseconds); only group matching source, definition, model and unit. A zero means observed none; an omitted counter means unknown. Never add input, cached-input, output, and reasoning counters into a synthetic total: subcounters can overlap. Wall-clock counters use elapsed milliseconds; summing parallel attempts measures attempt-time, not elapsed delivery time. Keep the source-of-truth finding dispositions, rounds, product repairs and post-merge rework where [queue](queue.md#measure-or-the-stopping-rule-is-a-feeling) already requires them. A completed finding verifier can also record a terminal `--finding-disposition confirmed_product|confirmed_test_only|disproved|plausible` if its intent named the exact candidate and stable finding ID. The report counts identical observations of a finding once per item/candidate/finding ID, lists disagreement separately, and reports attempts lacking dispositions as unobserved. These observations are not a verdict or a complete finding census. Execution attempts are not defects or independently valuable outcomes.

Do not record prompts, transcripts, raw event payloads, credentials, billing details, or personal data. Store or link a redacted aggregate or record set alongside terminal issue/PR evidence only when existing authority permits. Use a durable locator when handoffs must survive a machine loss; the private local journal alone is not remotely recoverable.

## Emit and report

The script depends on Python and `jsonschema` (install in the Python environment if absent). The inputs below use generic sample identifiers, not kernel model choices.

```sh
# Once per coordinator session, before redirecting any events.
journal=$(.agents/scripts/execution_evidence.py journal-path --session UNIQUE_SESSION_ID)
umask 077
mkdir -p "$(dirname "$journal")"

# Before dispatch; use a fresh attempt ID and the resolved configuration.
.agents/scripts/execution_evidence.py intent \
  --attempt-id attempt-1 --task-id task-1 --item owner/repo#7 \
  --stage review --harness codex --requested-lane strong \
  --resolution explicit --resolved-model model-one --model-identity concrete \
  --no-inherited-history >> "$journal"

# After return; include a concrete model only when supplied by the named source.
.agents/scripts/execution_evidence.py terminal \
  --attempt-id attempt-1 --outcome completed \
  --model-source native --model-id model-one --model-identity concrete \
  --model-provenance native-event:123 >> "$journal"

# Scheduling failed; no runtime metadata available.
.agents/scripts/execution_evidence.py terminal \
  --attempt-id attempt-2 --outcome scheduling_failed >> "$journal"
```

When counters are available, add `--metrics-json` to the terminal command with an object such as:

```json
{
  "source": "native",
  "provenance": "native-event:123",
  "definition": "runtime-counters-v1",
  "scope": "exclusive_attempt",
  "counters": {
    "elapsed_ms": 8200,
    "input_tokens": 100,
    "output_tokens": 35
  }
}
```

```sh
.agents/scripts/execution_evidence.py validate "$journal"
.agents/scripts/execution_evidence.py report "$journal" other-session.jsonl
.agents/scripts/execution_evidence.py report --local
.agents/scripts/execution_evidence.py export --local > /tmp/execution-evidence-export.json
```

The commands accept JSON objects, arrays and JSONL. Identical repeated events are deduplicated; contradictory records for the same attempt/event or inconsistent resume lineage fail loudly rather than choosing the latest timestamp. A canonical Codex turn locator (`codex-rollout:thread=THREAD:turn=TURN:token_usage_record`) identifies exclusive attempt-scoped native evidence: its attribution to more than one attempt ID is rejected, even across cohorts or orphan terminals. Generic provenance locators may name shared sources and are not treated as exclusive attempt identities. Timestamp reversals are reported as clock-disagreement warnings, never used to choose or reject immutable events. Reports retain full per-attempt model observation and provenance, supplied metrics and their provenance, timing, context and disposition for round-level analysis. They also group the supplied intent census by harness, stage and lane; they list outstanding attempts, orphan terminals, missing resume predecessors, matched/mismatched **concrete native** model comparisons, uncomparable aliases, reported models and unobserved models separately. Fallback counts and outcome counts are independent of comparison status.

The supplied intent census is the denominator; the script cannot detect dispatches that were never recorded. Count all attempts, not only successful or observed ones. Counter totals include only matching harness, stage, lane, metric source and definition, counter unit, and observed concrete runtime model; unknown, reported, and alias-model attempts stay isolated. Missing counters are excluded from that metric's observed-attempt count. Use these cohorts to look for expensive repeated stages, review overhead and lane drift; do not compare token units across models/harnesses or infer subscription spending from token counts.

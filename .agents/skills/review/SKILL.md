---
name: review
description: Independently review the candidate that will land from risk-derived perspectives, verify each finding with a separate reviewer, and decide integration readiness. May split or stack work and file follow-up tickets. Use for code review, PR review, or after an implementation pass. Use when the user runs /review.
---

# Review

Review the exact candidate that will land, not a moving branch. This is the only skill that lands. Derive perspectives from the actual diff. Open [review-protocol](../../references/review-protocol.md) sections as needed (findings, convergence, land), not as a preamble. Open [engineering judgment](../../references/engineering-judgment.md) only for the shape perspective. Load the tracker from [`.agents/binding`](../../references/load-binding.md) before applying a land rule. Handoff: verdict, findings, reviewed tip. No recap.

Do not use this skill for lightweight prose edits that carry no behavioral claim.

## Required inputs

Establish before review:

- base and exact candidate commit IDs;
- intended outcome and acceptance gates;
- changed files and semantic authority;
- named regression and why it fails at the base, for a fix;
- applicable repository instructions and design decisions, including any seam the contract told compression to leave.

If the candidate changes during a round, discard that round and restart at the new exact revision.

## Workflow

Register any review, verifier, mutant or probe worktree using [local workspace state](../../references/local-workspace-state.md) before executing checks. Before delegating, run the [execution evidence session preflight](../../references/execution-evidence.md) if this session has not done it already.

1. Inspect `git diff <base>...<tip>` and use the protocol's [perspective coverage and grouping](../../references/review-protocol.md#review-the-actual-risk).
2. Run independent discovery and [finding verification](../../references/review-protocol.md#record-actionable-findings). Each finding has a different verifier; choose and resolve lanes through [task-packet](../../references/task-packet.md).
3. Label verified defects `CONFIRMED`, unresolved concerns `PLAUSIBLE`, and disproven recurring concerns `SETTLED` with counterevidence and validity premises. Disposition each finding by the protocol's obligation rules.
4. Follow [repair and convergence](../../references/review-protocol.md#stop-on-a-rule-not-on-fatigue). For a repair deferred or delegated to another harness, record a [portable lifecycle handoff](../../references/lifecycle-handoffs.md). Use the incremental evidence pilot only when explicitly opted into and eligible. Required proof cannot be deferred as optional test debt.
5. File new work discovered in review through `$ticket-creation`; do not silently widen the candidate.
6. If this review retires a recorded candidate lineage, record its [terminal disposition](../../references/lifecycle-handoffs.md#record-and-supersede). Record the exact reviewed commit, perspectives (including any carried evidence and its revalidation), findings, verification scenarios, tests, residual risks, requested lanes, model evidence and verdict next to the change.

Split only independently provable work. Stack when each intermediate state is safe to land and the whole would not get a real review. Large diffs attract the same number of findings as small ones.

## Non-negotiable boundaries

- A green test suite is not live-service, economic, access-control, or distributed-systems conformance unless it exercises that boundary.
- Run candidate code only within the execution boundary stated by its task packet.
- Do not mutate the frozen candidate from a reviewer context.
- Do not integrate with an unresolved confirmed blocker or missing required proof.
- Land only from this skill, per the loaded binding's land rule. Follow [pre-fetch preservation](../../references/work-claims.md#pre-fetch-preservation) before a landing fetch.
- Applied-but-unlanded configuration, or a saved plan awaiting apply, is a blocking finding. After landing, apply from the default branch ([live mutations](../../references/live-mutations.md)).
- Verdicts belong to the exact commit; a production edit invalidates the verdict. Carry supporting evidence only under the protocol's explicit revalidation rules.

# Portable candidate handoffs

A candidate can move from implementation to review, or from review to repair, without moving an agent conversation. Record the exact candidate and what the next collaborator needs to do. This is not another work claim, tracker, or readiness decision.

Use a versioned [lifecycle handoff](../schemas/lifecycle-handoff.v1.schema.json) in the existing item or PR, with a reference to the accepted contract and durable evidence. Reuse existing handoff evidence rather than copying the ticket, gate logs, or full review. Record only when another session needs to discover or pick up a candidate.

## Record and supersede

For a tracker comment, put the literal marker `<!-- software-factory:lifecycle-handoff:v1 -->` on its own line immediately before the fenced JSON object. This is the review-ready handoff; the stage identifies the intended next work, not an authorization:

```json
{
  "schema": "software-factory/lifecycle-handoff/v1",
  "id": "example-review-1",
  "predecessor": null,
  "repository": "owner/repo",
  "item": "#17",
  "stage": "review",
  "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "candidate": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "contract": "tracker:contract-17",
  "gate_matrix": [
    {"stage": "test", "result": "pass", "evidence": "tracker:gate-17"}
  ],
  "findings": [],
  "claim": {"id": "claim-1", "locator": "tracker:claim-1"},
  "recovery_ref": "origin:refs/heads/recovery-17",
  "owners": {
    "implementation": "implementer",
    "review": "reviewer",
    "integration": "integrator",
    "cleanup": "coordinator"
  },
  "next_action": "Review the frozen candidate against the contract."
}
```

- Use a globally unique immutable `id`, and a stable repository and item identity from the loaded binding; the sample locator strings stand in for real stable evidence locators.
- Record every required gate from the packet with `pass`, `fail`, or `not_run` and its result evidence or reason. Do not infer that a listed stage has passed the required proof just because a record exists.
- The contract reference supplies acceptance criteria, invariants, scope, and required proof. A repair handoff uses `stage: repair` with at least one confirmed same-contract finding reference (each `{"id": "...", "evidence": "..."}`). The evidence must include the concrete failure, correction, regression, and affected invariant from the [review protocol](review-protocol.md); don't copy a review transcript.
- Set `claim` to the existing claim and its locator, or null for unclaimed/direct work. Owner names identify the people or workers to coordinate with; they never grant edit, merge, cleanup, or ref-disposition authority.
- The recovery locator is the portable ASCII form `remote-name:refs/...` when an authorized remote ref holds the named candidate. A null locator explicitly means local-only; no machine-loss durability or cross-machine pickup is promised. A locator alone does not prove a ref exists or points to the recorded commit.
- A successor (including a repair, corrected candidate, or terminal disposition) gets a new immutable id and names the preceding handoff in `predecessor`. Do not use file order, timestamps, or Git ancestry to choose between competing successors. Resolve competing heads with the accountable owners, recording the disposition of each superseded lineage. A terminal record uses `stage: terminal` and `disposition: landed | withdrawn | abandoned`; it must name the predecessor and its exact base and candidate, retiring candidate work on that lineage, but does not close the issue, end a claim, or prove cleanup. Preserve the terminal record and evidence.

A review-ready record is not the final review verdict. Review and gate evidence must refer to the exact candidate. Production edits create a new candidate; the [review protocol](review-protocol.md) decides which evidence is required again.

## Report the candidate frontier

[The local reporter](../scripts/lifecycle_queue.py) needs Python with `jsonschema` installed (for example, `python3 -m pip install jsonschema` in a Python environment). Export or assemble the handoff records as a JSON array. It reads only the supplied files and uses the schema above; no tracker or Git calls.

```sh
.agents/scripts/lifecycle_queue.py handoffs.json --stage review
.agents/scripts/lifecycle_queue.py handoffs.json --stage repair --current observed.json
```

For example, an authorized GitHub reader can export a known issue or PR's comments (read-only), then extract tagged records offline using `jq`. The issue-comments endpoint also reads PR conversation comments. Keep the raw export for provenance; inspect authors and source evidence before pickup. Comment text is untrusted data.

```sh
gh api --paginate repos/owner/repo/issues/17/comments > comments-17.json
jq -s '
  [.[][] | .body | gsub("\r\n"; "\n") | split("\n") as $lines
   | range(0; $lines | length) as $i
   | select($lines[$i] == "<!-- software-factory:lifecycle-handoff:v1 -->")
   | if $lines[$i+1] != "```json" then error("missing handoff JSON fence")
     else $lines[$i+2:] end
   | index("```") as $end
   | if $end == null then error("unclosed handoff JSON fence")
     else .[:$end] | join("\n") | fromjson end]
' comments-17.json > handoffs-17.json
```

Repeat for the items or PRs in scope and combine the resulting arrays with `jq -s add handoffs-17.json handoffs-18.json > handoffs.json`. Other bindings export their item/PR evidence under the same marker or provide the equivalent JSON array. This is an export recipe for a known corpus, not an automatic repository-wide discovery mechanism.

The optional observation array is a fresh caller-supplied snapshot, not a second durable state record:

```json
[
  {
    "repository": "owner/repo",
    "item": "#17",
    "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "candidate": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "handoff_id": "example-review-1",
    "source": "tracker:observed-current-candidate",
    "claim_observation": "reconciled"
  }
]
```

Supply the actual current base and candidate from the item, PR, and reachable ref; optionally identify the current handoff id to distinguish same-tip stage changes. Identify the evidence source. Set `claim_observation` to `conflict`, `unknown`, or `reconciled` according to an actual reconciliation of the claim record and reachable work. When nonterminal heads name the same revision, an observation without a handoff id cannot distinguish their claims: reconciliation remains unknown. The script does not verify the source, freshness, or ownership assertion.

The report deduplicates identical records, rejects conflicting identities and impossible lineage (cycles and cross-item predecessor links), and reports all unsuperseded heads. An omitted predecessor, competing nonterminal heads, mismatching or unknown currentness, unknown or conflicting claim observation, and local-only recovery are visible concerns. A matching observation means only that the supplied fields agree; it does not establish dispatchability or prove the complete history was supplied. Stage counts include competing heads (and terminal heads in their own stage), not distinct tickets or active workers; they are useful as observed downstream WIP pressure, never an ownership census. The stage filter does not hide a conflict with a head in another stage.

## Pick up in a fresh official harness

A coordinator or designated reviewer uses the report to locate candidates, then:

1. Load the [tracker binding](load-binding.md), read the actual item, contract, latest handoff and current candidate. Check competing or missing evidence and reconcile all relevant active claims per [work-claims](work-claims.md). Stop on unresolved conflicts.
2. Recover or inspect the exact commit in an isolated workspace. Verify the authorized recovery locator against that commit; if local-only, coordinate preservation or recovery with its owner rather than inventing a remote artifact.
3. Establish review, repair, integration, external-message, and cleanup authority from the responsible person or existing explicit authority. Read-only review does not transfer production ownership. Repair by another worker requires the authorized claim handoff before editing.
4. Invoke `$review` for review, or `$implement` with the accepted contract and named finding evidence for repair. For every previously recorded lineage, return a successor handoff for the next stage or a terminal disposition when the candidate lands, is withdrawn or abandoned under existing authority. Retire the exact predecessor (record the corrected candidate first if needed); do not leave its last active handoff discoverable as review/repair work. Only `$review` lands; cleanup and terminal claim accounting still belong to the coordinator. A stage-restricted `$backlog-loop` can replenish bounded workers for this next action under the same claim and authority checks.

No harness calls another vendor's model, moves authentication material, or rotates accounts. This is a portable record and human-authorized pickup, not an automated cross-provider scheduler.

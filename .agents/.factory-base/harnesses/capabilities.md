# Harness capability inventory and smoke checks

This table distinguishes documented mechanisms from runtime observations. It is not a guarantee of support in every client, plan, or version. Local configuration, entitlement, permissions, and the actual tool interface take precedence over recipes.

| Capability | Codex | Claude Code | Grok Build | Antigravity |
|---|---|---|---|---|
| Named lane model pin | Documented custom TOML agents | Documented Markdown agents | Documented model pin/agent definition | Unverified |
| Fresh worker | Documented separate thread; request no parent transcript if available | Documented non-fork subagent | Documented independent child session | Unverified |
| Resume | Documented thread follow-up; check same identity | Documented agent-ID resume | Documented `resume_from` | Unverified |
| Native model observation | Native selected-rollout adapter (local format verified) | Documented running `/tasks` row | Unverified per-attempt actual model | Unverified |
| Exclusive per-attempt usage | Native per-response counters, reconciled for attested complete turn | Unverified | Unverified | Unverified |
| Nested delegation | Check active client/tool limits | Documented configurable depth | Documented route-dependent depth | Unverified |
| Structured path telemetry | Partial hook adapter | Partial hook adapter | Partial hook adapter | Unverified |

## Static preflight

At coordinator startup, run once from the consuming repository root:

```sh
.agents/scripts/lane_audit.py --harness codex
```

Replace the harness with `claude-code`, `grok-build`, or `antigravity` as appropriate. The report inventories exact named `cheap`, `default`, and `strong` agent files at the documented project and personal paths and recognizes supported simple static defaults. `--repo-root` and `--home` allow a different checkout or fixture home. Without `--home`, the appropriate harness home-directory override is respected if set.

The inventory is intentionally narrow: it does not discover arbitrary-name or nested files, parse arbitrary YAML, merge session/managed/plugin configuration, consult model catalogs or infer account entitlements. Markdown inventory accepts one-line top-level scalar fields, plain string identifiers or literal quoted strings, and no nested YAML, implicit nonstring model/name/description values, multiline scalars, or ambiguous syntax. It never calls a provider or reads credential stores. Conflicting, malformed, and unsupported settings are `unknown`; missing named definitions are visible even where a configured fallback exists. `inherit` means the audited inputs specify no concrete model, not that inheritance definitely happened. All reported models are **configured**, and actual model observation is always null. Refer to the active native UI or tool interface to resolve uncertain entries before dispatch. If lane selection is unavailable, follow and report the task packet fallback, never claim that it matched.

For each actual dispatch or resume, record [execution evidence](../references/execution-evidence.md), including failed starts. Static configuration is insufficient to fill the observed-model field. A native UI or runtime event must identify the specific attempt and its effective model; an agent's own guess is not native observation.

## Harmless native smoke scenario

When maintaining a harness binding, a maintainer can exercise these checks using disposable read-only fixtures, with separate authorization for the native model calls:

1. Record the installed version, client/route, and preflight output. Select two consuming-repo lanes with intentionally different model configuration.
2. Dispatch each a short read-only task (e.g. return the line count of a fixture) with fresh context; record intent and native observation when available. Verify the output independently. Check the native task/agent identity, not merely the worker's reply.
3. Try a lane without a named definition in a disposable configuration; report the actual fallback or unavailable selection. Do not modify a user's live configuration for the probe.
4. Resume a completed harmless worker if supported; verify its stable native identity and record a new attempt, not a second copy of cumulative token totals.
5. Exercise a failed spawn or unavailable capability with a fixture; ensure the attempt remains visible. Never manufacture a model observation.
6. Record the supported/unsupported/unverified outcomes and only the minimal native evidence, not prompts, full transcripts, credential files, or unrelated personal configuration. A successful scope fixture does not establish subscription usage observability.

No native provider calls are made by the static auditor or repository tests. The matrix is based on the linked harness documentation, not a claim that these smoke tests have already run.

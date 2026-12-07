# Harness: Codex

Loaded by a dispatcher when the active harness is OpenAI's Codex CLI/app, to resolve a packet's `model lane` to an actual model before dispatch. This file names *where* that choice lives and *how* to invoke it — it does not choose a model itself; that stays with whoever installs the kernel into a consuming repo.

## Lane definition

A lane is a named custom-agent TOML file:

- Personal: `~/.codex/agents/<lane>.toml`
- Project: `.codex/agents/<lane>.toml`

Required fields: `name` (the lane, e.g. `strong`), `description`, `developer_instructions`. Optional: `model` and `model_reasoning_effort`. The current Codex documentation describes parent-inherited permissions, not a separately enforced sandbox set by the agent definition. A consuming repo creates `strong.toml`, `default.toml`, `cheap.toml` here with the `model` value it chooses.

A global fallback lives in `config.toml`'s `[agents]` section:

```toml
[agents]
enabled = true
default_subagent_model = "..."
```

## Dispatch

Spawn a subagent thread naming the configured lane if the active native interface exposes that role. If it instead supports explicit model selection, use the consuming-repo mapping with fresh context. Agent-file model pins take precedence over spawn/default settings in the documented CLI configuration. If no concrete lane is available, use the documented fallback. See [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents).

## Fallback

If neither `.codex/agents/<lane>.toml` nor `~/.codex/agents/<lane>.toml` nor an authorized explicit lane mapping is available, do not invent a role or guess a model. Inherit the current session's model (or the `[agents]` default, if set) and report `requested <lane>, ran inherited` in the handoff, per [task-packet.md](../references/task-packet.md). Never silently substitute a different named lane.

## Preflight and execution evidence

Use the [capability inventory and smoke checks](capabilities.md) before the first dispatch. For any fresh spawn or thread follow-up, use the [execution evidence contract](../references/execution-evidence.md). The model name in TOML, prompt, or spawn arguments is configured, not observed. The documented CLI `/subagents` interface allows inspection of the active thread. The optional rollout adapter below can extract native metadata for a selected completed attempt; otherwise report unknown or self-report provenance.

### Optional native rollout observation

The locally observed Codex rollout format contains `session_meta.payload.id`, `event_msg` records of subtype `task_started` / `task_complete` with the turn ID, and top-level `token_usage_record` events with thread, turn, response, model and usage fields. This format was exercised on an installed Codex session; it is not a promise for every version or client.

Use [codex_execution_observation.py](../scripts/codex_execution_observation.py) with the exact selected rollout path, thread ID and turn ID. It does not enumerate user sessions, print prompts or emit raw payloads. It requires both matching boundaries, distinct noncontradictory response IDs, a single native model name, and cumulative turn usage that reconciles with each per-response delta. Other threads/turns and cumulative thread totals are not counted. The coordinator must confirm the selected turn covers the entire execution attempt before setting `--complete-attempt`; the adapter cannot prove all provider-side requests were logged. A missing boundary, mixed model or counter mismatch yields no native observation. Malformed or contradictory evidence fails without printing the supplied data.

For an attempt whose model namespace is known comparable and whose native turn is complete:

```sh
observation=$(.agents/scripts/codex_execution_observation.py "$rollout" \
  --thread-id "$thread" --turn-id "$turn" --complete-attempt --model-identity concrete) &&
printf '%s\n' "$observation" | python3 -c '
import json, subprocess, sys
obs = json.load(sys.stdin)
m = obs["model"]
args = [".agents/scripts/execution_evidence.py", "terminal", "--attempt-id", sys.argv[1], "--outcome", sys.argv[2]]
if m["source"] == "native":
    args += ["--model-source", "native", "--model-id", m["id"], "--model-identity", m["identity"],
             "--model-provenance", m["provenance"], "--metrics-json", json.dumps(obs["metrics"])]
subprocess.run(args, check=True)
' "$attempt" "$outcome" >> "$journal"
```

An alias is the default model identity; only request concrete when the namespace is known comparable. The coordinator still records the outcome independently. If extraction fails, record a terminal without native observation rather than losing the attempt from the census. Keep the original rollout private; only the narrow observation belongs in execution evidence. The counters measure logged exclusive responses, not subscription quota or provider billing.

## Optional boundary-load capture

Codex `PostToolUse` hooks expose structured arguments for shell, patch, MCP, and most local function tools, but the documented hook path is not a complete enforcement boundary and shell arguments are not normalized inspected paths. See the official [Codex hooks documentation](https://learn.chatgpt.com/docs/hooks).

`.agents/scripts/boundary_path_hook.py` can be configured as a `PostToolUse` command hook for path-bearing MCP or local navigation tools. Set `SOFTWARE_FACTORY_BOUNDARY_TRACE` to an ignored local trace path. The adapter appends recognized structured path arguments. Record its result as `partial` with collector `structured-post-tool-use`, version `1`, harness `codex`. Shell commands and unrecognized tool inputs are deliberately not guessed; this adapter alone can never supply the complete inspected-path denominator. `codex_boundary_hook.py` remains as a compatibility entry point.

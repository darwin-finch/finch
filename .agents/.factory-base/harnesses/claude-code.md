# Harness: Claude Code

Loaded by a dispatcher when the active harness is Claude Code, to resolve a packet's `model lane` to an actual model before dispatch. This file names *where* that choice lives and *how* to invoke it — it does not choose a model itself; that stays with whoever installs the kernel into a consuming repo.

## Lane definition

A lane is a named subagent-type definition:

- Personal: `~/.claude/agents/<lane>.md`
- Project: `.claude/agents/<lane>.md`

Required frontmatter: `name` (the lane, e.g. `strong`), `description`. Optional: `model` (pins the subagent to a model ID, alias or inheritance). A consuming repo creates `strong.md`, `default.md`, `cheap.md` here with the `model:` value it chooses.

## Dispatch

Invoke the Agent tool with `subagent_type` set to the packet's lane name if present. A supported explicit `model` override on the general-purpose call can select an authorized mapping when the named agent does not exist; the invocation parameter accepts a model alias. Avoid invoking an undefined name. Project definitions precede personal definitions, but managed/session agents, force-model settings, allowlists and service fallbacks can change the actual model. See [Claude Code subagents](https://code.claude.com/docs/en/sub-agents).

```text
Agent({ subagent_type: "strong", prompt: <packet> })
Agent({ subagent_type: "default", prompt: <packet> })
Agent({ subagent_type: "cheap", prompt: <packet> })
```

## Fallback

If no project or personal definition or authorized explicit mapping is available, do not fail the dispatch and do not guess a model. Inherit the current session's model and report `requested <lane>, ran inherited` in the handoff, per [task-packet.md](../references/task-packet.md). Never silently substitute a different named lane.

## Preflight and execution evidence

Use the [capability inventory and smoke checks](capabilities.md). Fresh Agent calls (not forks) create independent subagent contexts. The documented agent-ID resume preserves history; use a new attempt ID for that run. In Claude Code v2.1.242 or later, the native [`/tasks` model display](https://code.claude.com/docs/en/sub-agents#check-a-subagents-model) identifies the running subagent's model and optional effort. While it is available, the operator can record the displayed model and associated native task identity as the source of [execution evidence](../references/execution-evidence.md). A row showing an alias is not proof of its resolved version; a snapshot does not establish every later request used that model. If the runtime row is absent, do not substitute the agent-file model. No parser of private transcripts or automatic exclusive per-attempt usage collector is supplied.

## Optional boundary-load capture

Claude Code `PostToolUse` command hooks receive JSON on stdin with `hook_event_name`, `cwd`, `tool_name`, and `tool_input`. Configure `.agents/scripts/boundary_path_hook.py` in `.claude/settings.json` with a narrow matcher such as `Read`, and set `SOFTWARE_FACTORY_BOUNDARY_TRACE` to an ignored local trace path. See Anthropic's [Claude Code hooks reference](https://code.claude.com/docs/en/hooks).

The adapter records structured path fields only. Record its trace as `partial` with collector `structured-post-tool-use`, version `1`, harness `claude-code`. Bash commands and unrecognized tool inputs remain unobserved, so this adapter never supplies a complete inspected-path denominator.

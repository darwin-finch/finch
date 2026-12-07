# Harness: Grok Build

Loaded by a dispatcher when the active harness is xAI's Grok Build, to resolve a packet's `model lane` to an actual model before dispatch. This file names *where* that choice lives and *how* to invoke it — it does not choose a model itself; that stays with whoever installs the kernel into a consuming repo.

## Lane definition

A lane is a named subagent-type definition in `.grok/agents/<lane>.md` (project) or `~/.grok/agents/<lane>.md` (personal; honor `GROK_HOME`).

Use a model field in the named agent definition, or `[subagents.models]` in the **user** configuration (`$GROK_HOME/config.toml`). The installed Grok Build 1.0.104 user guide identifies per-agent model overrides and says project `.grok/config.toml` contributes only MCP, plugin, permission and environment-related settings; a model pin there is not a reliable route. Custom roles, managed policy, environment settings and available native spawn arguments may affect the final choice. See the installed user's `docs/user-guide/16-subagents.md` and `26-config-reference.md`, or [Grok Build documentation](https://docs.x.ai/build).

## Dispatch

Use `spawn_subagent` with an available named `subagent_type` and bounded packet. The documented native interface exposes registered custom names, not arbitrary lane names. If the active call offers a model argument, an authorized explicit mapping is also possible. Native policy can hide that argument.

Nesting capacity varies by route and configuration: the current local guide describes daemon depth default five and shell depth default one, with configurable ceilings. When a worker cannot delegate, its coordinator schedules the independent check. Do not collapse review and verification into the same agent.

## Fallback

If no named definition or authorized explicit mapping is available, dispatch using the current session model where supported and record the fallback explicitly, per [task-packet.md](../references/task-packet.md). Never silently substitute a different named lane.

## Preflight and execution evidence

Use the [capability inventory and smoke checks](capabilities.md). `resume_from` preserves source transcript/tool context/model and requires a completed compatible agent in the same session. Count each resume as a distinct attempt in [execution evidence](../references/execution-evidence.md). The installed guide documents subagent launch/completion telemetry, but a concrete actual-model field and exclusive usage attributed to a specific attempt have not been verified here. Report unavailable observations honestly; a user config pin does not prove the effective model.

## Optional boundary-load capture

Grok Build project hooks live in `.grok/hooks/*.json`; it also reads `.claude/settings.json`. Native `PostToolUse` events send camelCase `hookEventName`, `cwd`/`workspaceRoot`, `toolName`, and `toolInput`. Configure `.agents/scripts/boundary_path_hook.py` with a narrow matcher such as `Read`, set `SOFTWARE_FACTORY_BOUNDARY_TRACE` to an ignored local trace path, and trust the project hook through Grok's normal hook-trust flow. See xAI's [Grok Build hooks reference](https://docs.x.ai/build/features/hooks).

The adapter accepts native camelCase and Claude-compatible snake_case inputs but records structured path fields only. Record its trace as `partial` with collector `structured-post-tool-use`, version `1`, harness `grok-build`. Bash commands and unrecognized tool inputs remain unobserved, so this adapter never supplies a complete inspected-path denominator.

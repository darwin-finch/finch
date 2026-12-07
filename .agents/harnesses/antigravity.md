# Harness: Antigravity

No native lane mapping, fresh-worker invocation, resume mechanism, or per-worker model/usage collector is verified in this kernel. Selecting a model in the official application configures that session; it does not establish which model ran every delegated task.

Run the static [harness preflight](capabilities.md) for explicit unknown coverage. If this installation exposes a documented native delegation mechanism, confirm it against the installed version and record its actual capabilities before using it. Do not copy Codex, Claude, or Grok spawn syntax.

Until lane selection is confirmed, use a manually selected session in the official harness with the requested lane's consuming-repo configuration. Record the request, configured model (if known), and [execution evidence](../references/execution-evidence.md); use `not_observed` if the native session does not expose the worker's actual model. Unavailable delegated capabilities are a limitation, not permission to silently treat inherited work as a successful lane match.

For transfer to another harness, use the portable [lifecycle handoff](../references/lifecycle-handoffs.md) and reconcile ownership through the active tracker binding and [claims](../references/work-claims.md). A new session reads the exact candidate, contract, evidence, and authorized next action rather than importing another vendor's credentials or conversation state.

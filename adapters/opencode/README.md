# OrchLedger OpenCode adapter

The OpenCode V1 adapter provides the orchestration instructions, planner and
executor definitions, a local MCP server, and pre- and post-tool checks. The
tool checks call the same Python policy as the other hosts.

Install the bundle with `python3 scripts/install.py install --host opencode --all --dest "/path/to/OrchLedger bundle"`.
Merge the generated `opencode.json` entries into your OpenCode configuration,
or point `OPENCODE_CONFIG` at that file for the current shell. Restart OpenCode
after changing the configuration. Set `ORCH_SUITE_PYTHON` to an absolute Python
path when the default `python3` or Windows `python` is unavailable.

The adapter delegates successful checks to OpenCode's permission settings.
It can reject a recognized write before execution and report a scope change
afterward. Use `orchctl close` for delivery. The OpenCode adapter currently
implements tool hooks for V1, including the named server entrypoint supported
by OpenCode 1.19.6.

MCP exposes route, status, locked-test audit, dependency analysis, and the
shared board. Lifecycle commands such as scope, verify and close use the
installed CLI. See [OpenCode plugin migration documentation](https://opencode.ai/docs/build/plugins/migrate-v1).

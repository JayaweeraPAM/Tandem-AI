"""Local Coding Engine: execution backends for Tandem's Local Agent.

  base.py                 ExecutionBackend interface, TaskSpec, task states
  builtin_backend.py      Tandem's own Planner + Coder with its read/write tools (the default, unchanged)
  claude_code_backend.py  Claude Code CLI, headless, through Tandem's fixed proxy
  coordinator.py          picks the backend for a task; the UI only talks to this
  cli.py                  find/verify the CLI, build argv + environment
  process.py              child process lifecycle, cancellation, orphan recovery
  stream_parser.py        incremental stream-json parsing
  monitor_bridge.py       CLI + proxy events -> the Model Monitor
  policy.py               workspace confinement and Tandem permission rules for CLI tool calls
  validation.py           what really changed, the project's tests, lint, the quality report
  proxy_manager.py        start / reuse / stop the proxy on 127.0.0.1:8082
  config.py               upstream validation and the proxy's upstream file
"""

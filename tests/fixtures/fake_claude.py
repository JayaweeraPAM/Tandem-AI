"""A stand-in `claude` executable for the crash test (run through fake_claude.cmd).

--version / --help answer like the real CLI. A task run prints a session init event, half of an assistant
event, and then dies with exit code 3, the way a crashed CLI looks from the outside."""
import json
import sys

FLAGS = ["-p, --print", "--output-format", "--input-format", "--verbose", "--permission-prompt-tool",
         "--permission-mode", "--setting-sources", "--strict-mcp-config", "--model", "--session-id", "--resume",
         "--tools", "--disallowedTools", "--include-partial-messages", "--append-system-prompt-file"]

if "--version" in sys.argv:
    print("2.1.331 (Claude Code)")
    sys.exit(0)
if "--help" in sys.argv:
    print("Usage: claude [options]\n" + "\n".join("  " + f for f in FLAGS))
    sys.exit(0)
sid = sys.argv[sys.argv.index("--session-id") + 1] if "--session-id" in sys.argv else "x"
sys.stdin.readline()                                      # initialize
sys.stdin.readline()                                      # the user message
print(json.dumps({"type": "system", "subtype": "init", "session_id": sid, "model": "mock-coder", "tools": []}),
      flush=True)
sys.stdout.write('{"type": "assistant", "message": {"content": [{"type": "te')
sys.stdout.flush()
sys.stderr.write("fatal: simulated crash\n")
sys.exit(3)

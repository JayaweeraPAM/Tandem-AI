# Tandem AI

**A local-first AI engineering agent for Windows.** Describe what you want built or changed; a team of
three AI roles plans it, writes it, and reviews it in your project folder, with your models running on your
own hardware. Cloud providers are optional.

> **Beta.** Windows only. Tested mainly with llama.cpp. Expect rough edges and please report them.

![Tandem AI building a full-stack app: agents, live code, coder status, files and the OpenRouter account](docs/screenshots/main-screen.webp)

## What it does

- **Planner / Coder / Reviewer.** Three roles, each assignable to a different model. For example, a
  cloud or large model plans and reviews while a local coder model writes the code.
- **Bring any model.** llama.cpp, Ollama, LM Studio, any OpenAI-compatible server, plus OpenRouter, OrcaRouter, Freepi, NVIDIA
  NIM, Gemini, Anthropic, OpenAI and Groq. Switch providers on or off in Settings > Providers.
- **Claude Code CLI on a local model.** Tandem can drive the real `claude` CLI while a built-in proxy sends
  its requests to your local server instead of the cloud (see below).
- **Visual QA.** Builds the page, opens it in a real browser, and checks the result visually.
- **One window for the whole loop.** Agent, Diff, Visual QA, Monitor, Editor and Terminal tabs, a plan
  panel, a project file list and live CPU / GPU / VRAM / RAM gauges.
- **Safety controls.** Write / ask modes, auto-run or review, tool permissions, file access confined to the
  workspace, and secrets redacted before they reach the screen or logs.
- **Private by default.** API keys live in Windows Credential Manager, never in settings files or logs.
  Memory and settings stay on your PC.

## Quick start

1. Run **`install_requirements.bat`**. It installs Python libraries, Chromium, Node.js and the Claude Code CLI.
2. Start your model server, for example `llama-server -m model.gguf --port 9931 --jinja`.
3. Start the app:

   ```powershell
   python agent.py
   ```

4. In **Settings > Providers** enable your server. In **Settings > Coding Engine** choose the engine.
5. Type a request in the prompt bar, pick a mode, and send.

Setting it up on another PC, and the full troubleshooting table: **[README_SETUP.md](README_SETUP.md)**.

## Requirements

- Windows 10/11 with Microsoft Edge WebView2 (included in current Windows)
- Python 3.10+, Node.js LTS (the installer handles both through `winget`)
- A model server reachable from the PC. For tool calling on llama.cpp, start it with `--jinja`.

## Data locations

- Settings: `%APPDATA%\TandemAI` (migrated from `%APPDATA%\AIAgentMJ`)
- Memory: `~\.tandem_ai` (migrated from `~\.ai_agent_mj`)
- Keys and the proxy token: Windows Credential Manager, service `TandemAI`

## Known limits (beta)

- Windows only.
- The Claude Code engine is verified against llama.cpp. Other upstreams are less tested.
- Local models without tool-calling support cannot run the Claude Code engine.
- Thinking blocks are not forwarded through the proxy; token counts there are estimates.


## Full-stack apps (React + Express + MongoDB)

Pick the **Full-stack app** mode, or name a backend in the request ("MERN", "Express API", "MongoDB"). With the Claude
Code engine, Tandem then:

- plans one project with one `package.json`: Vite frontend in `src/`, Express + Mongoose in `server/`, one service that
  serves both in production;
- writes `.gitignore`, `.env.example`, `.env` (random `JWT_SECRET`, empty `MONGODB_URI`), a `Dockerfile` and the file your
  host needs: `render.yaml` by default, or Vercel, Railway or Heroku when the request names it. Files that exist are kept;
- keeps `.env` away from the models: the coder's file tools and commands that would print it are refused, and a connection
  string pasted into the request is moved to `.env` before the request is sent;
- builds the app, starts it with `npm start`, checks `/api/health`, API errors, page addresses and security headers, opens
  every page in a browser, and sends what fails back to the coder;
- lets the Reviewer model read the finished code once (can be turned off in Settings > Local Coding Engine);
- shows each Claude Code subagent on its own card, with its current action, files and tokens (cloud coders only).

You supply the MongoDB connection string (a free Atlas database works) and the hosting account. Tandem does not deploy.
Next.js, NestJS, Django and other server stacks are built without these rules.

## Local Coding Engine (Claude Code CLI)

Settings > Coding Engine picks who runs a coding task:

- **Built-in Agent** (default): Tandem's Planner + Coder with its own read/write tools, unchanged.
- **Claude Code CLI**: the installed `claude` CLI runs headless in the workspace. It talks to your model
  through Tandem's proxy on the fixed endpoint `http://127.0.0.1:8082/v1`, which Tandem starts and stops
  itself. The proxy forwards to the upstream you set there (provider, host, port, model). llama.cpp
  defaults to port 9931. Its activity streams into the Model Monitor (CLI / Proxy / Upstream). Tool
  permissions follow Tandem's rules (Settings > Permissions), and file access is confined to the workspace.
  After the CLI finishes, Tandem runs the project's tests itself before it reports the task complete.

Code: `proxy/` (the proxy, see proxy/README.md) and `coding_engine/` (backends, coordinator, CLI process
management). Tests: `tests/test_proxy.py`, `tests/test_claude_code_unit.py`,
`tests/test_claude_code_integration.py`. Acceptance test against a real llama.cpp server:
`python tests/e2e_claude_code_llamacpp.py --host <host> --port 9931 --model <id> --approve`.

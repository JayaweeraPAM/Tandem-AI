# Tandem AI - setting up on another PC

Tandem AI can run coding tasks through the **Claude Code CLI** while the model is **your own local server**
(llama.cpp, Ollama, LM Studio, any OpenAI-compatible endpoint). A small built-in proxy translates Claude
Code's Anthropic API calls into OpenAI-style calls, so nothing goes to the cloud and no Anthropic account
or API key is needed.

```
Claude Code CLI --> Tandem proxy (127.0.0.1:8082) --> your local model server (e.g. llama.cpp :9931)
```

## Requirements

- Windows 10/11 (the app uses Windows Credential Manager and a WebView2 window)
- Internet for the one-time install (Python packages, Chromium, Node.js, Claude Code CLI)
- A local model server reachable from this PC (same PC, or another machine on your network)
- About 1 GB free disk for Chromium + Node + libraries (models are separate)

## 1. Copy the project

Copy the whole `local ai agent` folder to the new PC (USB, zip, or git). You do not need to copy
`__pycache__`. The folders `proxy/` and `coding_engine/` are required.
Do **not** copy `claude-code-proxy/` unless you want it: it is a reference project the app does not run.

## 2. Run the installer

Double-click **`install_requirements.bat`** (or run it in a terminal from the project folder).
It will:

1. Check for Python 3.10+ (it tells you the `winget` command if it is missing)
2. `pip install` everything in `requirements.txt` and `proxy/requirements.txt`
3. Install Chromium for Playwright (page checks / visual QA)
4. Install Node.js LTS with `winget` if `npm` is missing
5. Install the Claude Code CLI: `npm install -g @anthropic-ai/claude-code`
6. Check that the proxy modules import

If Node.js was just installed and the script says it cannot see it, close the window, open a new one,
and run the installer again.

## 3. Start your local model

Example with llama.cpp (tool calling needs `--jinja`):

```powershell
llama-server -m C:\models\your-model.gguf --port 9931 --host 0.0.0.0 --jinja -c 32768
```

Use `--host 0.0.0.0` only if Tandem runs on a different PC; otherwise leave it at the default.
Open the port 9931 in Windows Firewall on the model PC if you connect across the network.

## 4. Point Tandem at it

```powershell
python agent.py
```

Then **Settings > Coding Engine**:

1. Engine: **Claude Code CLI**
2. Upstream provider: llama.cpp (or Ollama / OpenAI-compatible)
3. Host: `127.0.0.1` if the model runs on this PC, otherwise the model PC's IP (for example `192.168.1.50`)
4. Port: `9931` for llama.cpp
5. Model: the model id your server reports
6. Use the test button in that panel to confirm the proxy reaches the model

Tandem starts and stops the proxy itself. You never launch it by hand, and the Claude Code CLI is pointed
at it automatically (fixed address `http://127.0.0.1:8082`). Port 8082 must be free; if it is not, the proxy
exits and names the program using it.

## Optional: manual checks

```powershell
claude --version
python proxy/start_proxy.py
```

With the proxy running, `http://127.0.0.1:8082/health` should answer. Stop it with Ctrl+C.

Acceptance test against a real llama.cpp server:

```powershell
python tests/e2e_claude_code_llamacpp.py --host 127.0.0.1 --port 9931 --model <id> --approve
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `python` not found | `winget install -e --id Python.Python.3.12`, tick Add to PATH, reopen the terminal |
| `claude` not found after install | Add `%APPDATA%\npm` to PATH, or open a new terminal |
| Port 8082 in use | Close the program the proxy names, then retry |
| "does not support tool calling" | Start llama-server with `--jinja` |
| Context too long errors | Raise `-c` on the model server (32768 or more suits coding tasks) |
| Cannot reach the model PC | Check IP, `--host 0.0.0.0`, and the firewall rule for the port |
| Playwright/Chromium errors | `python -m playwright install chromium` |
| pip fails on a package | Update pip: `python -m pip install --upgrade pip`, then rerun the installer |

## Where things are stored on the new PC

- Settings: `%APPDATA%\TandemAI`
- Proxy upstream file and log: `%APPDATA%\TandemAI\proxy\`
- Memory: `~\.tandem_ai`
- API keys and the proxy token: Windows Credential Manager (service `TandemAI`). They are not copied with
  the project, so re-enter any cloud API keys on the new PC.

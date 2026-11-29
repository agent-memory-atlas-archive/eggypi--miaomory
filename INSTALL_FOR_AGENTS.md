# Installing Miaomory (for AI agents)

You are an agent helping a user install **Miaomory**, a local long-term memory plugin for **Claude Code** and **Codex**. Both apps on this computer share one memory folder (`~/.miaomory`, or `%USERPROFILE%\.miaomory` on Windows). Conversations are recorded and tidied locally; the background tidying uses the model account each app is already signed in to.

The user's request tells you the operating system (Mac or Windows) and the target:
- **both** — Claude Code and Codex (the default if the user did not say)
- **claude** — Claude Code only
- **codex** — Codex only

## What the installer does and does not do
- It builds the plugin from source on this computer, then runs only each app's own plugin commands (`claude plugin …`, `codex plugin …`). It does not hand-edit any app's config files.
- It does not log in to anything, read keys or tokens, or upload memory anywhere. Background tidying sends conversation excerpts only to the model the user's own app is configured to use.
- Uninstalling leaves the memory folder in place.

## Step 1 — Ask which model should tidy memory (only when needed)
Check, **by setting names only, never printing values**:
- **Claude Code** (targets both/claude): does the user's Claude Code use its own model gateway, a third-party or open-source model, or an API key instead of a normal Claude sign-in? Look for `apiKeyHelper`, or env keys such as `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX` in `~/.claude/settings.json` (its `env` block) or the shell environment. If unsure, ask the user.
- **Codex** (targets both/codex): does `~/.codex/config.toml` (Windows: `%USERPROFILE%\.codex\config.toml`) set a `model_provider` other than `openai`?

If either is true, **ask the user which model the background memory tidying should use** before installing. Explain that tidying runs in the background a few times a day, uses that model's quota, and works best with a fast, inexpensive model. Recommend a **Flash-class model**, for example **GLM-5.3-Flash** (the model used for Miaomory's full 500-question LongMemEval run, 93.4%) or **DeepSeek-V4.1-Flash**. The name must be exactly what their gateway or provider accepts. Pass it with the options below.

If the user signs in normally (Claude subscription / ChatGPT account), skip this: the defaults are Claude **haiku** and Codex's newest **Luna**, both at low reasoning effort.

## Step 2 — Run the installer
**Show the user the command you are about to run and get their OK** (it downloads and runs an install script). Replace `both` with `claude` or `codex` as requested, and add the model options only if Step 1 applied.

**Mac** (Terminal):
```bash
curl -fsSL https://github.com/eggypi/miaomory/releases/latest/download/install.sh | bash -s -- both
```
Model options: `--claude-model GLM-5.3-Flash` (a non-Claude name makes the tidier use the user's Claude Code gateway), `--claude-gateway` (use the gateway but keep the default model name), `--codex-model <name>`.
If the user already has the source folder, run `./install.sh both` from it instead.

**Windows** (PowerShell):
```powershell
$d = Join-Path $env:LOCALAPPDATA 'Miaomory\src'; New-Item -ItemType Directory -Force $d | Out-Null
Invoke-WebRequest https://github.com/eggypi/miaomory/releases/latest/download/miaomory-src.zip -OutFile "$d\miaomory-src.zip"
Expand-Archive -Force "$d\miaomory-src.zip" $d
& "$d\miaomory\install.ps1" -Target both
```
Model options: `-ClaudeModel GLM-5.3-Flash`, `-ClaudeGateway`, `-CodexModel <name>`. If PowerShell refuses to run the script because of the execution policy, ask the user before running it as `powershell -ExecutionPolicy Bypass -File "$d\miaomory\install.ps1" -Target both`.

The installer needs Python 3.9 or later and the CLI for each selected app (`claude`, `codex`, or both). On Mac it uses `python3`. On Windows it uses `py.exe -3` if the launcher is available and otherwise uses `python.exe` on PATH.

## Step 3 — Checklist to report back to the user
- Mac: the installer's last line says how many apps were installed (`完成 N/M 个客户端`). Report any app it skipped and why. Windows: the script ends without an error.
- **Claude Code:** `claude plugin list` shows `miaomory`. Tell the user to start a new session (or run `/reload-plugins`) and to allow the memory tools when first asked. `/miaomory:status` shows the memory status and the tidying model.
- **Codex:** tell the user to open `/hooks` in Codex and trust Miaomory's three hooks, then start a new chat.
- If you set a tidying model in Step 1, tell the user which one, and that they can change it later just by saying so in chat (for example "把记忆模型换成 GLM-5.3-Flash").

## Do not
- Do not log in to any account for the user, and do not read, print or paste any key, token or password.
- If a step fails, show the user the error as-is. Do not hand-edit app configuration files to force the install.

## Uninstall
- Mac: `./install.sh both --uninstall` from the source folder (`~/Library/Application Support/Miaomory/src/miaomory` if it was installed with the command above).
- Windows: `& "$env:LOCALAPPDATA\Miaomory\src\miaomory\install.ps1" -Target both -Uninstall`.
- The memory folder stays; delete it only if the user asks.

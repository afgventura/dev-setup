# dev-setup

A lightweight terminal workspace for running many AI coding agents
(Claude Code, Codex, OpenCode) side by side on a Mac without eating all the RAM.

```
┌──────────────────┬────────────────────────────────────────┐
│ TABS             │                                        │
│   ~              │   tmux session "main"                  │
│ • ✳ Fix CI       │   (your shells / agents, persistent)   │
│ ▶ ✳ Add sidebar  │                                        │
└──────────────────┴────────────────────────────────────────┘
   Ghostty window — the only terminal process; ⌘Q it any time
```

**What you get**

- **Ghostty** as the window (native, ~100 MB for everything) with **tmux** owning
  the sessions — close Ghostty, reopen it, every agent is still running.
- A **left sidebar** listing tabs, clickable, **grouped by project folder**
  (`haloai-1`, `govisa`, …); names follow the agent's own terminal title
  (Claude Code sets one per task, so tabs relabel themselves).
  `▶` = active, `•` = new output since you last looked. Only the `main`
  session is listed — orchestrator worker sessions stay out of sight.
- **⌘ shortcuts** that feel like a normal Mac app — no tmux prefix to learn.
- **Native macOS notifications** when an agent finishes or needs input;
  clicking one jumps to that tab.
- Shift+Enter inserts a newline in Claude Code / Codex (through both tmux layers).
- Truecolor + extended keys wired through, so agents render as they do natively.

## Install

```sh
git clone git@github.com:afgventura/dev-setup.git ~/Workspace/dev-setup
~/Workspace/dev-setup/install.sh          # or: install.sh terminal | claude | opencode
```

Then open Ghostty. First notification will ask to allow **Agent Notifier** — click Allow.

`install.sh` is idempotent: it symlinks the tmux files, generates
`~/.config/ghostty/config` (pointing at this repo), builds the notifier app,
merges the Claude Code hooks and defaults into `~/.claude/settings.json`
(`./install.sh claude` does only that part, on macOS or Linux), appends the
Codex snippet, and the OpenCode config. Re-run after `git pull`.

## Shortcuts

| Key | Action |
|---|---|
| ⌘T / ⌘W | new tab / close tab |
| ⌘1–9 | jump to tab |
| ⌘⇧[ / ⌘⇧] | previous / next tab (in sidebar order) |
| ⌘S | full-screen tab picker (Esc closes) |
| ⌘R | rename tab (sticks until closed) |
| ⌘D / ⌘⇧D | split right / down |
| ⌘⌥ arrows | move between splits |
| ⌘⇧K | clear scrollback |
| Shift+Enter | newline in an agent prompt |
| ⌘⇧U | pick & open a URL from the current tab |
| ⇧⌘-click | open a link under the mouse (tmux owns plain clicks, so Ghostty needs ⇧) |
| mouse | click a sidebar row to switch; scroll; drag to select + copy (also inside Codex); drag split borders |

## How it works

Two tmux servers. `main` (default socket) holds your real tabs. `ui`
(`-L ui`, config `tmux/ui.conf`) is throwaway chrome: a `@sidebar_width`-column
pane (40 by default) running `sidebar.sh` (fzf as a pure display) next to a pane
that just attaches `main`.
It has no prefix, so every `C-b …` sequence Ghostty's ⌘ keybinds emit passes
straight through to `main`. When the last Ghostty client detaches, `ui` kills
itself; `main` lives on.

`sidebar-list.sh` produces the rows (target + display) and is the single
source of truth for the sidebar, its click handler and its cursor position.
Sidebar updates are event-driven: hooks in `tmux.conf` call
`sidebar-refresh.sh`, which POSTs a `reload-sync` to fzf over a unix socket.
Hooks fire in bursts (every agent's title spinner), so the refresh is
coalesced (lock + dirty flag; throttled only during a burst), skipped when the
rows didn't change, sends the cursor position in the same request as the
reload, and every
hook is wrapped in `>/dev/null 2>&1 || true` — tmux would otherwise pop a
failing hook's output over the active pane.
Clicks are handled by tmux (`MouseDown1Pane` → `sidebar-click.sh`), never by
fzf, so keyboard focus can't land in the sidebar. The sidebar is identified by
geometry — it is the pane at column 0 — in every mouse binding and focus hook;
`@sidebar`/`@content` (recorded by `ghostty-ui.sh` / `sidebar-ids.sh`) are only
for scripts and humans. A window resize, focus-in or (re)attach runs
`sidebar-redraw.sh`: it re-records those ids, restores the sidebar to
`@sidebar_width` and then does a full client redraw + fzf re-render, because fzf
sometimes came back with a blank list after the resize/resize-back pair.

`agent-notify.sh` is the Claude Code `Stop`/`Notification` hook and Codex's
`notify` hook. It drops a JSON request into `~/.local/state/agent-notifier/queue`;
`Agent Notifier.app` (tiny Swift app, `agent-notifier/`) posts the banner and,
on click, runs `tmux select-window` + brings Ghostty forward. Suppressed when
Ghostty is frontmost and that tab is already active, and for agents running in
sessions other than `main` (orchestrator workers — their orchestrator sweeps
them; you'd have no tab to jump to).

## Layout

```
ghostty/config            font, theme, ⌘ keybinds (→ tmux prefix sequences)
tmux/tmux.conf            main server: bindings, title→tab-name rule, hooks
tmux/ui.conf              outer chrome: sidebar pane, mouse, focus rules
tmux/ghostty-ui.sh        Ghostty's `command`: builds the layout, attaches
tmux/sidebar*.sh          the sidebar: list (grouping), refresh, click, cursor helpers
tmux/copy-release.sh      drag-release: include the cursor cell tmux would otherwise drop
tmux/agent-notify.sh      notification hook (Claude Code + Codex)
tmux/selftest.sh          acceptance test (quits/relaunches Ghostty, ~25 s)
tmux/clicktest.py         injects real mouse bytes to test sidebar clicks
agent-notifier/           Swift source + build script for the notifier app
claude/hooks.json         hook entries merged into ~/.claude/settings.json (notifier,
                          search guards, ledger)
claude/settings.defaults.json  defaults merged in (existing values win): Ember subagents
                          via the split proxy, Opus main, medium effort, Concise,
                          no auto-memory
claude/split-proxy.py     local proxy on 127.0.0.1:8799: Claude models go to Anthropic
                          with the subscription login, muse-ember-1.1 goes to OpenCode
                          Go with the token from the OpenCode credential store
claude/claude-split-proxy.service  systemd user unit for the split proxy (Linux)
claude/guard-all.py       cloud machine only: one hook that runs every command guard below
claude/guard-branch-ci.py    owner rule: blocks a start of CI on a feature branch
claude/guard-test-server.py  cloud machine only: blocks web test servers and full web builds
systemd/                  cloud machine only: memory and process limits of cmx sessions
claude/guard-wide-search.py     Bash/Grep hook: blocks searches over >20k tracked files
claude/guard-search-cost.py     PostToolUse: flags searches that ran long or flooded output
claude/ripgreprc          rg defaults (--threads=2) via RIPGREP_CONFIG_PATH
codex/config.snippet.toml notify hook + shared Chrome MCP over HTTP (port from
                          CHROME_MCP_PORT / ~/.config/dev-setup/chrome-mcp-port)
ssh/config.snippet        ControlMaster for github.com (fetch 3.2 s → 1.2 s)
launchd/                  LaunchAgent: vite-watchdog (kills agent-started Vite dev
                          servers every 5 s)
opencode/plugins/         OpenCode plugins: loop (timers), goal (session goals), compaction-clean, model-failover
.agents/skills/           agent skills (.claude/skills/* are symlinks to them, for Claude Code);
                          ledger is also linked to ~/.agents/skills and ~/.local/bin/ledger
```

## Tuning

- launchd jobs run their script directly, never `/bin/bash <script>`: macOS names
  a login item after the executable it launches, so the wrapper form showed up in
  System Settings → General → Login Items ("Allow in the Background") as `bash`,
  with no way to tell the two jobs apart. As a side effect the log's first column
  is the script, not the interpreter.

- Sidebar width: `@sidebar_width` in `tmux/ui.conf` (40) — the one place;
  `ghostty-ui.sh` (initial split), `sidebar-redraw.sh` (resize on attach/resize,
  clamped to leave ~40 columns) and `sidebar-list.sh` (row padding/truncation)
  all read it. `SIDEBAR_WIDTH=<n>` in the environment overrides it for the list
  (used by tests).
- Active-row colour: `bg+:#0969da` in `sidebar.sh`.

## Guards

### Cloud machine limits

On 2027-01-01 two scripts of one session started each other without end. About 1,480 `gcloud`
processes used 46 GB, and no session could work. On a machine with `/opt/cmx`, `install.sh claude` now sets:

- each cmx session: 24 GB of memory (slowed from 18 GB), 2 GB of swap and 3,000 processes
- all cmx sessions together: 84 GB of memory

Linux also gets `guard-all.py`. It blocks web test servers, full web builds, local Go checks, type checks
and heavy searches. A server that a script starts is not seen by a hook, so the limits above hold it.
Test after a change: `python3 claude/guard-test-server.test.py` and `python3 claude/guard-all.test.py`.


Subagents: every subagent runs on Muse Ember 1.1 through OpenCode Go.
`CLAUDE_CODE_SUBAGENT_MODEL=muse-ember-1.1` with
`CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` forces that model onto every subagent the
plain env var alone would not override. Claude Code talks to the local split
proxy (`ANTHROPIC_BASE_URL=http://127.0.0.1:8799`, see `claude/split-proxy.py`):
Claude model requests pass through to Anthropic with the subscription login,
and Ember requests go to the Go Anthropic endpoint with the OpenCode token.
Extra Go API keys go in `~/.config/opencode-go/keys` (mode 600, one per line,
never committed). The proxy reads each credential's usage every 60 s and moves
to the next one at 90% of any window (rolling, weekly, monthly); a 401, 402 or
429 also retries the request on the next one.
The main model stays on the subscription. Start fresh Claude sessions after
install; a running session keeps the base URL it loaded at start. A `fork`
still inherits the main model.

Wide searches: `guard-wide-search.py` blocks `rg`/`fd`/`ag`/Grep over a folder
with more than 20,000 tracked files (`CLAUDE_SEARCH_MAX_TRACKED_FILES`) and
says to search the owning folder instead; `guard-search-cost.py` then warns
when a search took over 5 s or returned over 300 lines / 40 KB. `ripgreprc`
caps rg at 2 threads so one search can't saturate a shared machine.

`claude/guard-search.sh` is the PreToolUse hook for Claude Code and Codex. Besides the slow-search
rules it refuses local dev servers: any `vite`/`vite dev`/`--host`/`--port`,
`pnpm dev`, or a command that sets `HALOAI_ALLOW_VITE_DEV` (the escape hatch
`apps/web/vite.config.ts` names in its own error, which agents read and use).
`scripts/generate-routes.sh` and `apps/wifi-e2e/scripts/dev-server.sh` stay
allowed by name. A hook only sees command text, so `tmux/vite-watchdog.sh`
(launchd `com.gery.vite-watchdog`, every 5 s) kills any Vite dev server whose
ancestry isn't one of those two scripts — `vite build`/`preview` are left
alone. Kills are logged to `~/.local/state/vite-watchdog.log`.

## OpenCode

`install.sh opencode` links four plugins into `~/.config/opencode/plugins/` and lists
them under `plugins` in `~/.config/opencode/opencode.json`. The `loop` and `goal` plugins
have a server entry (`index.ts`), a shared RPC definition (`rpc.ts`) and a TUI entry
(`tui.tsx`). OpenCode loads the TypeScript directly, so there is no build step. The same
block sets `experimental.todo` to `true`, which gives models the `todowrite` tool and
shows the task list in the session and the sidebar.

- `loop` ports pi's `/loop`: `/loop [5m] <prompt>`, `/loop status`, `/loop stop`, and
  the `schedule_wakeup`, `loop_start`, `loop_stop` tools. One interval loop or one
  wake-up exists per session. The timer lives in the background service, so it
  survives a TUI restart and is lost on a service restart.
- `goal` ports pi's `/goal`: `/goal [<objective>|edit|pause|resume|clear]`, and the
  `create_goal`, `update_goal`, `get_goal` tools. One goal belongs to the session that
  created it. The goal block goes into every model call through the `context` hook, so
  it never stacks in the transcript. pi drives one more turn when a run settles;
  OpenCode has no settle hook, so the plugin asks for the continuation from the
  `session.execution.succeeded` event, capped by `OPENCODE_GOAL_MAX_CONTINUATIONS`
  (or `PI_GOAL_MAX_CONTINUATIONS`; `0` is unlimited, default 50).
  OpenCode loads one instance per location and keeps an earlier instance alive after
  some reloads. Every instance subscribes to the same event stream. The plugin
  therefore keeps its goal state in one process-wide registry, and it handles each
  settle event once by event id. Without those two, a second instance held a stale
  active goal, so a blocked goal kept looping.
- `compaction-clean` removes the `<template>` wrapper that OpenCode's summary
  compaction leaves behind. The compaction prompt tells the model not to include the
  tags, and OpenCode checks only that a required `##` heading is present. When the
  model keeps the tags, they are stored in the summary and shown in the timeline. No
  hook exposes the finished summary, so this plugin rewrites the compaction HTTP
  response. It parses the SSE deltas, joins their text, strips the two tags, and puts
  the result into the first content delta. A tag split across chunks still matches. Any
  line it cannot parse passes through unchanged, so a provider change degrades to "no
  fix", never to a broken compaction.
- `model-failover` adds one `auto/deepseek-v4.1-flash` model, named "DeepSeek V4.1 Flash"
  on the provider "Auto". It starts on the route it lists first, and it repeats a rejected request on
  each later route in turn. `install.sh opencode` writes this order into `options.routes`:
  `opencode/deepseek-v4.1-flash-free`, then `opencode-go/deepseek-v4.1-flash`, then
  `byteplus/deepseek-v4-1-flash-261017`. A request that fails with 401, 402, 403, 408,
  429, 500, 502, 503 or 504 moves to the next route. It does not switch the session, and
  it never repeats a partial response. The credential for each later route comes from
  `providers.<id>.settings.apiKey` in `~/.config/opencode/opencode.json`, so
  `byteplus` needs `ARK_API_KEY` (or a literal `apiKey`) or the plugin skips that route.
  `opencode-go` falls back to the key in `~/.pi/agent/auth.json`. Each decision goes to
  `~/.local/state/opencode-model-failover.log`. `install.sh opencode` sets this model as
  the default `model` in `~/.config/opencode/opencode.json`, so start the plugin block
  below only after the plugin resolves.

The TUI runs in a separate process from the server, so the `loop` and `goal` server
plugins each register an RPC (`gery.loop`, `gery.goal`) and the TUI reads state there.
Both show a footer status (the running loop or wake-up, and the active goal) and the
goal also shows a sidebar widget with its objective and status.

## Skills

`.agents/skills/ledger/` is the shared task ledger: a manager session records a
project's tasks, hands them to subagents, and records evidence, questions and
follow-ups in one SQLite file (`~/.local/share/agent-ledger/ledger.db`). The
`/ledger watch` session sweeps all projects and nudges managers that went quiet;
`ledger serve` runs the dashboard on 127.0.0.1:7788. `install.sh claude` links
the skill to `~/.agents/skills/ledger` and the CLI to `~/.local/bin/ledger`, and
adds its hooks (session state and timers). `.claude/skills` is a symlink to
`.agents/skills` so Claude Code sees the same skills.

## Search guard

Agents sometimes reach for recursive `grep` or `find`, which walk
`node_modules` and every worktree (millions of files here) while `rg`/`fd`
honour `.gitignore` and finish in under a second. `claude/guard-search.sh` is
a PreToolUse hook for the shell tool that rejects recursive grep and
directory-walking `find` (`-maxdepth 0-2` allowed) with a hint to use rg/fd.
The same protocol serves Claude Code (`claude/hooks.json`) and Codex
(`codex/hooks.json`, trusted once in the TUI). Piped `grep`, `git grep`, and text inside quotes or heredocs
are untouched.

## Testing after a change

```sh
~/.config/tmux/selftest.sh        # 25 checks; closes only empty tabs
~/.config/tmux/clicktest.py 1 3   # click sidebar rows 1 and 3
```

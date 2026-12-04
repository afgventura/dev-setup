# dev-setup

A lightweight terminal workspace for running many AI coding agents
(Claude Code, Codex, pi) side by side on a Mac without eating all the RAM.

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
~/Workspace/dev-setup/install.sh          # or: install.sh terminal | install.sh pi
```

Then open Ghostty. First notification will ask to allow **Agent Notifier** — click Allow.

`install.sh` is idempotent: it symlinks the tmux files, generates
`~/.config/ghostty/config` (pointing at this repo), builds the notifier app,
merges the Claude Code hooks and defaults into `~/.claude/settings.json`
(`./install.sh claude` does only that part, on macOS or Linux), appends the
Codex snippet, and copies the pi config. Re-run after `git pull`.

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
| ⌥Enter | pi: queue the message until the current turn ends (Enter while busy = steer it in mid-turn); ⌥↑ pulls a queued message back |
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
                          search guards, Haiku subagents, ledger)
claude/settings.defaults.json  defaults merged in (existing values win): Haiku 5.5
                          subagents, Opus main, medium effort, Concise, no auto-memory
claude/force-haiku-subagent.sh  Agent hook: every subagent runs on Haiku; blocks forks
claude/guard-wide-search.py     Bash/Grep hook: blocks searches over >20k tracked files
claude/guard-search-cost.py     PostToolUse: flags searches that ran long or flooded output
claude/ripgreprc          rg defaults (--threads=2) via RIPGREP_CONFIG_PATH
codex/config.snippet.toml notify hook + shared Chrome MCP over HTTP (port from
                          CHROME_MCP_PORT / ~/.config/dev-setup/chrome-mcp-port)
ssh/config.snippet        ControlMaster for github.com (fetch 3.2 s → 1.2 s)
launchd/                  LaunchAgents: vite-watchdog (kills agent-started Vite dev
                          servers every 5 s) and pi-package-update (extensions)
pi/pi-package-update.sh   keeps pi's extension packages current so the update banner stops
pi/                       pi coding agent: settings, models (context window), MCP servers, extensions
pi/build-fork.sh          builds afgventura/pi and installs it as the global pi
opencode/plugins/         OpenCode plugins: loop (timers), goal (session goals), compaction-clean, model-failover
infra/remote-pi-relay/    Terraform: our Remote Pi relay on Cloud Run (Jakarta)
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
- MCP tokens for pi are read from env vars named in `pi/mcp.json`
  (`bearerTokenEnv`) — keep secrets in the Keychain and export them from your
  shell rc, e.g. `export X="$(security find-generic-password -a "$USER" -s "haloai-shell:X" -w)"`.

## Guards (this machine only, not the repo)

Subagents: `CLAUDE_CODE_SUBAGENT_MODEL` alone does not override a model set in
the Agent call, and a `fork` subagent inherits the main model (Oct 2026: 981 of
1241 subagent transcripts ran on Sonnet and used up the weekly limit). So
`force-haiku-subagent.sh` rewrites every Agent call to `model: haiku` and
blocks forks.

Wide searches: `guard-wide-search.py` blocks `rg`/`fd`/`ag`/Grep over a folder
with more than 20,000 tracked files (`CLAUDE_SEARCH_MAX_TRACKED_FILES`) and
says to search the owning folder instead; `guard-search-cost.py` then warns
when a search took over 5 s or returned over 300 lines / 40 KB. `ripgreprc`
caps rg at 2 threads so one search can't saturate a shared machine.

`claude/guard-search.sh` is the PreToolUse hook for Claude Code and Codex, and
`pi/extensions/guard-search.ts` the same rules for pi. Besides the slow-search
rules it refuses local dev servers: any `vite`/`vite dev`/`--host`/`--port`,
`pnpm dev`, or a command that sets `HALOAI_ALLOW_VITE_DEV` (the escape hatch
`apps/web/vite.config.ts` names in its own error, which agents read and use).
`scripts/generate-routes.sh` and `apps/wifi-e2e/scripts/dev-server.sh` stay
allowed by name. A hook only sees command text, so `tmux/vite-watchdog.sh`
(launchd `com.gery.vite-watchdog`, every 5 s) kills any Vite dev server whose
ancestry isn't one of those two scripts — `vite build`/`preview` are left
alone. Kills are logged to `~/.local/state/vite-watchdog.log`.

## pi

Subagents run as **child pi processes**, not in-process SDK sessions
(`pi/extensions/pi-subagents-local.ts`). `@tintinweb/pi-subagents` is no longer in the
package list: its agents were sessions inside the parent, so every agent's bookkeeping,
parsing, assembly and rendering shared the session's one event loop, and anything an agent
leaked stayed in the parent for the life of the session (a 7h session was found holding
1,768 leaked socketpairs, burning ~25% of a core with no I/O).

The replacement speaks the same `subagents:rpc` v2 protocol that cc-my-pi's `pi-tasks`
expects — `ping` returns `{version: 2}`, `spawn` returns an id and later emits
`subagents:completed`/`:failed`, `stop` SIGTERMs the child — so cc-my-pi's task layer keeps
working unchanged. Each agent is launched as:

```
<command> <commandArgs> --mode rpc --session-dir <tmp>/pi-subagents-local/<id>
```

**Children are full sessions** (since 2026-10-05): they load extensions (so MCP),
skills and prompt templates, with no `--tools` allowlist. The first version of this
engine started children with `--no-extensions --no-skills --no-prompt-templates --tools
read,grep,find,ls,bash,edit,write`, which left subagents with no MCP tools and no skills —
`--tools` is an allowlist over built-in, extension *and* MCP tools, so `extensions: true`
alone would not have brought MCP back. Every flag is still available per config key below.

Because a child now loads this engine too, three guards come with it:

- **Depth cap.** Each child gets `PI_SUBAGENTS_LOCAL_DEPTH=<parent depth + 1>`; a session at
  `maxDepth` (default 2: main → child → grandchild) refuses to spawn, with a message that
  tells the agent to do the work itself. Each child has its own `maxConcurrent` pool.
- **Dialogs are cancelled.** A headless child's `select`/`confirm`/`input`/`editor`
  extension UI request is answered with `cancelled: true` at once; unanswered, the child
  would wait forever (there is no default `timeoutMs`).
- **No tab renames.** `tab-status` and `tmux-window-name` do nothing in a process that
  carries `PI_SUBAGENTS_LOCAL_DEPTH`.

Verified 2026-10-05: a child lists 9 MCP tools (including `mcp__halo_platform`) and the repo
skills; a `TaskExecute` subagent called the `halo_platform` MCP end to end; a session at
depth 2 refused `TaskExecute` with the depth-cap message.

It drives the child over pi's documented `--mode rpc` JSONL protocol (`docs/rpc.md`) rather
than through any host module, so it does not break when pi's internal API moves.

**Portable, not pinned to one machine.** There is no hardcoded path, user, checkout or
install layout anywhere in it:

- the child command is auto-detected and overridable — unset, children are the *same* build
  as the parent (a JS entry from `process.argv[1]` run with node, which covers a source
  checkout, an npm install, or the global `pi` shim), falling back to `process.execPath`,
  which is how a compiled/standalone pi re-invokes itself. Override with the config's
  `command`/`commandArgs`, or `PI_SUBAGENTS_LOCAL_COMMAND` / `PI_SUBAGENTS_LOCAL_CLI`;
- the config file is found at `$PI_SUBAGENTS_LOCAL_CONFIG`, else
  `$PI_CODING_AGENT_DIR/subagents-local.json`, else `~/.pi/agent/subagents-local.json`;
- child session files go under the OS temp dir;
- every flag a child gets is configurable, so a host whose pi differs adjusts config instead
  of editing the extension.

With `extensions: false` children are ~35 MB RSS; full children cost more (the MCP
servers are HTTP with `lifecycle: lazy`, so no server process starts per child). They use real cores for
their own JS work, and their leaks die with the process. Verified on the fork: 17 agents
against a cap of 16 held **exactly 16 concurrent children** (largest 140 MB) and finished in
15.1 s where serial would be ≥85 s; 4 agents doing `sleep 3` finished in 6.7 s; `stop` leaves
no orphan and frees its slot; a live session's `TaskExecute` ran a child end to end.
`pi/subagents-local.json` (merged into the agent dir by `install.sh`) sets:

**No wall-clock limit by default.** An agent runs until its task is done, however long it
takes — the engine imposes nothing. A limit exists only when one is asked for: a positive
`timeoutMs` in `pi/subagents-local.json`, or a positive `timeoutMs` in a spawn's `options`
(the orchestrator specifying one for that run). `0`, a negative value, or an omitted key
all mean unlimited. Losing the timer did not lose the safety net it used to provide: the
child's exit is watched directly, so a crash, an OOM kill, or an external `kill` still
fails the run promptly instead of leaving it waiting on an `agent_end` that will never come.

**You can see them, and they tell you when they are done.** `pi/extensions/pi-subagents-ui.ts`
draws what is running above the editor, a status line, `/agents`, and the completion
notification box. The widget opens with its own ruled title (`── agents ──`)
so it cannot read as a continuation of the task list drawn just above it by cc-my-pi, and
each row is labelled with **the task's subject** (pi-tasks passes it as the spawn
description; the agent's prompt is the fallback) plus elapsed time, tool count and last
tool — four rows all reading "general-purpose" told you nothing. The session name appears
in the header, capped so a generated sentence-length name cannot take the line. It is event-driven: it repaints when an agent starts, reports tool
activity, or finishes, and the only timer is a 1s tick that exists *while* agents run (for
the elapsed column) and is cleared the moment none are. The old engine repainted a full
frame every 80ms regardless — 12.5 layout passes a second on the session's only thread.

Completion notifications come from the engine, not the UI, so they work even headless: a
finished agent produces a `[subagent-notification]` message that **starts a turn** when the
session is idle (or queues as a follow-up when it is busy), so the orchestrator learns the
result without polling — verified in a live session, where the model read the box and
reported the parallelism evidence itself. A burst is collapsed into one message, so 16
agents cost one turn rather than 16. `notify`: `always` (default) | `errors` only | `off`.

Lifecycle: children are spawned in their own process group, so stopping an agent stops the
work it started too (a build, a test run) — verified by PID. A clean parent exit stops every
child; and if the parent is `SIGKILL`ed (no handler can run), the child sees its stdin
close and exits on its own, taking its tool processes with it.

**`/reload` kills in-flight agents, by design of the host.** The extension loader runs
with `moduleCache: false` and `reload()` calls `clearExtensionCache()`, so a reload
re-imports this module — the old instance drops the pipes its children were reading,
they see stdin EOF, and exit. Nothing in-process can survive that, so instead of leaving
tasks stuck "in flight", the engine mirrors its running set to a state file keyed by the
session's process id, and the next instance to load reports each one as
`subagents:failed` with `status: "interrupted"` (and signals the group, in case a child is
still winding down). Reload between batches, not during one. A clean parent exit stops every
child; and if the parent is `SIGKILL`ed (no handler can run), the child sees its stdin close
and exits on its own, taking its tool processes with it.

| key | default | meaning |
| --- | --- | --- |
| `tools` | unset | optional `--tools` allowlist (it hides any tool not listed, MCP included) |
| `maxConcurrent` | 16 (repo config: 32) | fan-out cap per session; extras queue |
| `timeoutMs` | none | optional per-agent wall-clock limit; unset or `0` = run until done |
| `model` / `provider` | unset (repo config: `opencode-go/deepseek-v4.1-flash`) | child model; unset = host default |
| `extensions` | true | false = `--no-extensions` (no MCP in children; `byteplus-pricing.ts` still loads) |
| `skills` | true | false = `--no-skills` |
| `promptTemplates` | true | false = `--no-prompt-templates` |
| `maxDepth` | 2 | sessions at this depth refuse to spawn |
| `sessionDir` | `<tmp>/pi-subagents-local` | where child sessions are written, or `null` |
| `command` / `commandArgs` | auto | override how a child is launched |
| `extraArgs` | `[]` | appended last, for host pi version differences |
| `agentsDir` | `<agent dir>/agents` | where `<type>.md` agent definitions are read |
| `agentTypes` | true | false = ignore agent definitions, always use the defaults |
| `ui` | true | draw the widget, status line, `/agents` |
| `uiPlacement` | `aboveEditor` | or `belowEditor` |
| `uiMaxRows` | 6 | agent rows before collapsing |
| `notify` | `always` | `errors` = only failed/stopped, `off` = never |
| `notifyBatchMs` | 1500 | completions in this window become one notification |

Children keep their own session file under `<sessionDir>/<id>/`, which is what to read when an
agent's returned summary is not enough.

**Spend.** The agent list header shows the tokens the agents have spent and the
**combined** cost — the session's own spend plus every subagent's — and `/agents` breaks
it down line by line (`session $X + agents $Y = $Z`, with tokens each side). The session
side is summed from `ctx.sessionManager.getEntries()`, since pi records a priced `usage`
on each entry and gives extensions no session total directly; the agent side is the child
processes' own usage, which are not in those entries. Per-agent tokens and cost appear in
the widget rows, `/agents` rows, and the notification box.

Note this is only as real as the model catalogue's rates. The default model,
`opencode-go/deepseek-v4.1-flash`, carries rates in the Zen Go catalogue ($0.15 in,
$0.6 out, $0.003 cached read per 1M), so the session and agent figures are real.
`pi/models.json` still prices the `byteplus` models at **0 for every rate**, so a
BytePlus session with `pi/extensions/byteplus-pricing.ts` absent reads `$0.00`. Token
counts are exact regardless. On another machine: clone this repo and run
`install.sh pi`, or copy the single `pi-subagents-local.ts` plus `pi/subagents-local.json`
into that host's agent dir — nothing else is required.

**Agent types are honoured.** The engine reads `<agent dir>/agents/<type>.md` (frontmatter
`model`, `thinking`, `tools`, `prompt_mode`, plus the file body as the agent's own system
prompt) and passes them to the child — `--model`, `--thinking`, `--tools`, and
`--append-system-prompt` (`prompt_mode: append`, the default) or `--system-prompt`
(`prompt_mode: replace`). Explicit per-spawn options win over the agent file, which wins over
`subagents-local.json`. An unknown type runs with defaults rather than failing the spawn, and
the `fallbackSubagent` key in `subagents.json` supplies the default type when a caller names
none. Verified: `general-purpose.md`'s model and thinking reach the child, and an agent whose
body says to answer `TYPED-OK` did exactly that.

`pi/settings.json` lists the packages pi installs on first run (`cc-my-pi`,
`pi-mcp-adapter`, `pi-context-view`, `rpiv-ask-user-question`).

MCP servers are split by which loader owns them. `pi/mcp.json` is **pi's own**
config, so it may only hold entries pi's schema understands (`command`/`args`, or
`url` with `headers`/`oauth`); today that is just `browser`. Every HTTP, bearer and
OAuth server (`halo_platform`, `cloudsql-*`, `axiom`, `slack-local`, `chrome-mcp`,
`local-mcp`, `mobbin`, plus disabled `apify`) is defined in
`<agent dir>/mcp-adapter.json`, which is the adapter's native config and where its
`settings` live. Keeping the adapter-schema copies in `pi/mcp.json` is what made
startup print `Skipped "halo_platform" (auth.provider must be a provider name) …`:
pi rejected them, and the adapter reported them as skipped while it read pi's file.
Definitions belong in exactly one of the two.

The shared Chrome MCP native server listens on 12306, which is the bridge's own
default. A machine where something else already owns that port sets a free port in
`CHROME_MCP_PORT` or in a one-line `~/.config/dev-setup/chrome-mcp-port` file; on
this Mac `cmx forward --auto` mirrors the cloud machine's own 12306, so 12399 is
set there. `install.sh` writes that port into `~/.codex/config.toml` and
`<agent dir>/mcp-adapter.json` after the repo values, so a re-run cannot revert it
— the pi merge in particular writes the repo's 12306 over the live file. The repo
keeps 12306, which is what the cloud machine needs. Verified: with no override both
files resolve to 12306; with the env var or the file both resolve to the given
port; unrelated `127.0.0.1` ports in both files are untouched; and a second run
leaves both files byte-identical.


The task widget above the editor is capped: cc-my-pi declares `maxVisible` (default 10)
and `showAll`, and its settings menu saves both, but pi-tasks 1.4.1 renders every task —
a 34-task list is 34 rows of screen. `pi/patches/cap-task-widget.mjs` makes the declared
setting real, lists open tasks before completed ones so the actionable rows survive the
cap, and adds a `… N more · /tasks` line. `pi/tasks-config.json` sets `maxVisible: 6`
(copied to the agent dir by `install.sh`; `showAll: true` disables the cap). Re-run
`install.sh pi` after `pi update --extensions`, which reinstalls the package and drops
the patch — the patch is idempotent and reports rather than guesses if pi-tasks changes
shape.

`ctx.ui.setStatus` is how an extension puts state in the footer, and pi's own footer prints
every key. cc-my-pi replaces that footer with its statusline, which renders exactly five
(`hindsight`, `codex-usage`, `caveman`, `bg-terminals`, `mcp`) and drops the rest — so the
armed state this repo publishes was in no UI at all: an agent waiting on a watch or a
background run looked idle, the tmux-tab `◔` does not exist outside tmux, and in cmx
nothing showed. `pi/patches/statusline-armed-statuses.mjs` renders every status that
statusline does not claim, ahead of the five it does, so a row cut off at the terminal edge
still shows what the session is waiting on. The claimed keys are read out of the statusline
rather than hard-coded, so a release that adds a segment does not render it twice. Same
terms: re-run `install.sh pi` after `pi update --extensions`. A **new** session shows it —
a session that is already running keeps the statusline module it loaded, and `/reload` does
not re-read a changed extension file (checked with a probe whose file said `marker-TWO` on
disk at the reload: the row still said `marker-ONE`), so a session that armed a watch
before the patch needs a restart to display it.
`pi-mcp-adapter` is pinned to `^5.0.0`: an unpinned entry resolves to npm's
`latest` on every `pi update`, so pin it and bump it deliberately. 5.x is the
line that reads pi's own `mcp.json` instead of warning that it "no longer reads"
it; 3.x warned on every start and pi 1.0.0 cannot silence that. 4.0.0+ also
defaults `mcpScript` off, so `pi/mcp-adapter.json` (merged into
`~/.pi/agent/mcp-adapter.json`) carries `settings.scriptMode: true` to keep it.
`pi/build-fork.sh` builds `afgventura/pi` and installs it as the global `pi`. This is how the
fork is meant to be installed; `install.sh pi` only installs upstream's npm build when no pi
exists yet, and until `build-fork.sh` runs that npm build is what a bare `pi` starts, whatever
the fork contains. Two things exist only in the fork:

- `transcriptMaxLines` (default 20000): the transcript keeps just the tail of what it has
  rendered. Upstream lays out the entire transcript on every frame, so a long session costs its
  whole history per keystroke or streamed token — measured on a 48 MB session (5,986 items,
  ~1.5M lines) 81 ms per warm frame and 17 s for the first render, against 2.6 ms and 8 ms with
  the window. `/settings` → "Transcript line limit"; `0` keeps everything.
- `set_cwd`, backgrounded long shell commands, an indexed session picker, and the
  `quietExtensionWarnings` gate below.

`PI_FORK_REF` (default `perf/transcript-window`), `PI_FORK_DIR` (default `~/Workspace/pi`),
`PI_BIN` (default `/usr/local/bin/pi`) and `SKIP_LINK=1` override the defaults. It prefers a
local branch over `origin`, so a dev machine never loses commits that are ahead of the remote,
refuses to build over uncommitted work unless the Mac's staging dir
`/tmp/pi-stage` (`npmrc`, `wip.patch`, `untracked.tgz`) is present, refuses to touch the
`/opt/cmx/agents` multiplexer (that wrapper forwards to `/usr/local/bin/pi` anyway), and fails
before installing if the freshly built bundle lacks the fork's markers — silently wrapping the
upstream build is the failure mode this repo has already hit twice. Back to npm's build:
`ln -sfn ../lib/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js /usr/local/bin/pi`.

`pi/patches/quiet-extension-warnings.mjs` is linked to `~/.pi/agent/patches/` and
run by `install.sh pi`: it ports the fork's `quietExtensionWarnings` gate into an
*npm-installed* pi, because upstream pi 1.0.0 has no such setting and always renders
startup diagnostics, so its extension-manifest warnings cannot be silenced any
other way. `pi update` reinstalls the package and drops the patch — re-run the
script (or `./install.sh pi`). Once `build-fork.sh` has run the patch is redundant
but still safe: the fork implements the gate itself, and the patch skips its own edit
when it finds it already present, so `install.sh pi` can be re-run either way.

`pi/pi-package-update.sh` (launchd `com.gery.pi-package-update`, at login and
every 12 h) runs `pi update --extensions`, so the "Package Updates Available"
banner stops appearing. Extensions only: a plain `pi update` would self-update
pi and drop the patch above. It also clears pi's cached update check
(`~/.pi/agent/package-update-check.json`) when that cache lists something — the
banner reads the cache, and pi only refreshes it once a day, so without this it
keeps naming packages that are already current; a clean cache is left alone
because it is what saves the ~2.9 s check at startup. A version range in
`pi/settings.json` still moves within its range (`@^5.0.0` takes the newest
5.x); only a fully exact version is left alone by pi itself. Log:
`~/.local/state/pi-package-update.log`, and only when something changed or
failed. Run it by hand with `~/.config/pi/pi-package-update.sh`, or:
`launchctl kickstart gui/$UID/com.gery.pi-package-update`.

`pi/extensions/loop.ts` adds `/loop [interval] <prompt>` like Claude Code's:
with an interval it fires on a fixed schedule; without one it is a self-paced
loop where the agent picks each delay by calling `schedule_wakeup` (30 s–24 h,
or `at: "00:00"` / ISO time for a fixed clock time; also
exposed as tools `loop_start` / `loop_stop`, so the agent can start a loop
itself instead of asking you to).
`pi/extensions/tasks.ts` adds Claude Code's background-task model: tools
`background_run` (detached command, agent is woken with the output when it
exits), `watch` (poll a command until its output matches a regex / exits 0,
then wake the agent), `task_output`, `task_stop`; `/tasks` and
`/watch [every 30s] [until <regex>] <cmd>` for humans. Logs live in
`~/.pi/agent/tasks/`.
`pi/extensions/goal.ts` is the session goal, modelled on Codex's per-thread goal:
`/goal [<objective>|clear|edit|pause|resume]` plus the `create_goal` /
`update_goal` / `get_goal` tools, one goal per session, kept as a `goal` entry
on the session branch so it survives resume and follows `/tree`. While a goal is
active it asks for one more turn each time a run settles — Codex's goal
continuation — stopping on complete / blocked / paused / budget-limited, or
after `PI_GOAL_MAX_CONTINUATIONS` (50) automatic turns without user input. It
replaces `pi-goal-x`, whose goals lived in the project (`.pi/goals/`) and were
shared by every session there, so each session had to be pointed at one with
`/goal-focus`.
`pi/extensions/skills-inline.ts` lets a prompt reference any number of skills
anywhere in the text, Claude Code style (`per /repo-safety and /testing, …`);
pi's own `/skill:name` only works as the first word and takes one skill. The
SKILL.md bodies go into context as one collapsed `📚 loaded skills` message
and the prompt stays exactly as typed. Typing `/` anywhere in the line pops
the skill picker (Tab/Enter inserts the name).
`pi/extensions/tmux-window-name/` is a vendored copy of `pi-tmux-window-name`
(auto-names the tmux tab from the first prompt; `/rename` regenerates,
`/rename <name>` sets your own) with two fixes: it
sends the `x-opencode-session` header opencode-go requires, and keeps reasoning
minimal so thinking models return a parseable name.
It also ignores in-process pi-subagents child sessions (no UI bound, name
`<agent>#<id>`), which otherwise re-fired its handlers and renamed the tab to
`general purpose 3f8a8d01` every time the orchestrator spawned a worker.
`pi/models.json` caps the opencode-go models at a 400k window of their nominal 1M:
deepseek-v4.1-flash and both muse-spark contributor models. The BytePlus deepseek
model takes the same 400k cap. Auto-compaction and the ctx meter both work off that
limit. Cost is not the constraint at $0.003/M cached input. Long-context quality and
latency are.
`tuiMode: fullscreen` renders only the visible part of the transcript on its
own screen; the default inline mode re-prints the whole transcript through
tmux on every resume, which is what made resuming a long session slow and
flickery. `PI_SKIP_VERSION_CHECK=1` in the shell rc skips the network version
check at startup (~0.8 s); run `pi update` yourself now and then (extensions are
kept current by the daemon below).
`enabledModels` scopes the catalogue to exact `provider/model` entries
(deepseek-v4.1-flash on opencode-go, the GPT models on openai-codex). Without
it a bare model name like `gpt-5.6-luna` resolved to opencode-go's copy and was billed
there instead of to the ChatGPT subscription. Log in once with `/login` → OpenAI Codex.
`opencode-go/deepseek-v4.1-flash` (opencode Zen Go,
`https://opencode.ai/zen/go/v1`) is the default provider and model, and
`modelThinkingLevels` pins it to `high`. The credential comes from `auth.json`
(`/login`), so a new machine needs that login once before the default model will answer.
`byteplus/deepseek-v4-1-flash-261017` (BytePlus Ark,
`https://ark.ap-southeast.bytepluses.com/api/v3`) stays configured as an alternative
model. Ark takes a reasoning-effort knob (`supportsReasoningEffort`), so `medium` is a real
step there and pi does not clamp it away; `modelThinkingLevels` keeps that model on
`medium`. The BytePlus key is deliberately not in `models.json`: pi resolves the `byteplus`
credential from `auth.json` (`/login`) or the provider's environment variable.
Its price is not in `models.json` either, because BytePlus bills by the time of the
request: peak is Monday–Friday 09:00–12:00 and 14:00–18:00 UTC+8 (01:00–04:00 and
06:00–10:00 UTC), and every other time is off-peak at half the rate.
`pi/extensions/byteplus-pricing.ts` writes the cost of each call from the request time
(peak in $0.12 / cache-hit $0.006 / out $0.48 per 1M, off-peak half that). `/pricing`
shows the active window. A pi process without this extension records BytePlus calls at
$0, so `pi-subagents-local` passes it with `-e` to children that run with
`--no-extensions`. The cost is pi's estimate. The BytePlus invoice is the real bill.
`opencode-go-2` (opencode-go under a second API key) was **removed** from
`pi/models.json`: one account bills every call now. The Responses-API models
(muse-spark, gpt-5.6-luna) store encrypted reasoning items that are bound to the
key that issued them, so changing a provider's key under a running session yields
`reasoning encrypted_content was not issued to this caller`. pi only replays those
items when provider *and* model match. To bill a second account again, add the
provider back and switch the session to it (`/model opencode-go-2/<same model>`) —
never swap the key in place.
`self-hosted/z-ai/glm-5.3-flash` is our own GLM 5.3 Flash behind the sgl-router
gateway (`http://10.184.0.50:9000/v1`, GKE ILB over Tailscale, $0). Its key is
read from Keychain at request time (`apiKey: "!security find-generic-password
… haloai-shell:SELF_HOSTED_LLM_API_KEY"`), and falls back to the `SELF_HOSTED_LLM_API_KEY` env var where `security` does not exist (Linux, cmx), so subagents never need `--api-key` on the command line;
store it once with `security add-generic-password -a "$USER" -s
haloai-shell:SELF_HOSTED_LLM_API_KEY -w "$(gcloud secrets versions access latest
--secret=SELF_HOSTED_LLM_API_KEY --project=halo-ai-469606)"`. pi reads
`models.json` only at startup (`/reload` doesn't touch the model catalogue), so
a session started before the provider existed has to be relaunched to see it.
`remote-pi` (the iOS "Remote Pi" remote control, with our relay in
`infra/remote-pi-relay/`) and `@lnilluv/pi-ralph-loop` were **removed** — not needed
here. Re-add either by putting its `npm:` entry back in `pi/settings.json` and running
`install.sh pi`; pi installs packages from that list, so it is the durable place to
change them, and any session started after that picks it up. Two things stay behind
while remote-pi is gone: `pi/extensions/no-mesh.ts` still blocks its agent-network
tools (a no-op today — it re-arms the moment remote-pi is reinstalled), and
`pi/extensions/tmux-window-name/` only calls `remote-pi rename` when that command
exists, so it simply skips it. The relay infra itself is untouched and now unused;
tearing it down is a separate decision.
`pi/extensions/tab-status.ts` puts a state glyph in front of the pi tab name,
like Claude Code's: `⋯ name` = a turn is running, `◔ name` = idle but something
will wake it (a `/loop` or `schedule_wakeup` timer, a `background_run`/`watch`
task, a background subagent), bare `name` = done until you type. `/waiting`
lists what is armed. loop.ts and tasks.ts publish their armed state through a
`globalThis.__piWaits` registry; subagents come from pi-subagents' events.
`fullscreenWheelScrollLines` is 5 in `pi/settings.json` — the same step as tmux
copy-mode in other panes, Alt+wheel still multiplies by 5. `pi/extensions/wheel.ts`
used to force that by wrapping `TuiAltScreen.routeWheel`, from when pi hard-coded
1 line per event and repainted the whole screen per event (upstream #9052 / #9549).
1.0.0 took the knob natively — `fullscreenWheelScrollLines`, settable in
`/settings` — and widened `routeWheel` to `(event, delta)`, so the one-argument
wrapper passed an undefined delta and the transcript stopped scrolling altogether.
The extension is gone.
`~/.pi/settings.json` has `claudeHeaderEnabled: false` — cc-my-pi's startup
banner instantiates every extension a second time (a throwaway loader just to
count them), which left remote-pi bound to a dead API and broke `/remote-pi pair`;
it also costs startup time.
`pi/agents/general-purpose.md` is the one subagent type: pi-subagents' three
built-ins (general-purpose / Explore / Plan) are switched off
(`pi/subagents.json` → `disableDefaultAgents`), and any `subagent_type` the
orchestrator makes up falls back to it (`fallbackSubagent`). It is a parent
twin (all tools, same system prompt and skills) pinned to `model:
opencode-go/deepseek-v4.1-flash`, `thinking: high` — `medium` is not a level this
model offers, and pi resolved it up to `high` — frontmatter is authoritative
in pi-subagents, so the orchestrating model cannot pick another model for a
subagent. Linked into `~/.pi/agent/agents/`; a project-local
`.pi/agents/<name>.md` still wins.
Skills are provided by those packages, not vendored here.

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

`.agents/skills/orchestrate-subagents/` is the orchestrator skill from the haloai repo:
one Codex/Claude session plans and fans work out to worker Codex sessions in
their own tmux sessions/worktrees (`scripts/codex-session.sh`), with briefs,
pushback rules, an adversarial-review stage and a closeout log. Workers run in
an isolated tmux server (`TMUX_TMPDIR` jail) so a worker's `tmux kill-session`
can never take down its siblings. `.claude/skills/orchestrate-subagents` is a
symlink to it so Claude Code sees the same skill. Copy both into another repo
to use it there.

## Search guard

Agents sometimes reach for recursive `grep` or `find`, which walk
`node_modules` and every worktree (millions of files here) while `rg`/`fd`
honour `.gitignore` and finish in under a second. `claude/guard-search.sh` is
a PreToolUse hook for the shell tool that rejects recursive grep and
directory-walking `find` (`-maxdepth 0-2` allowed) with a hint to use rg/fd.
The same protocol serves Claude Code (`claude/hooks.json`) and Codex
(`codex/hooks.json`, trusted once in the TUI); `pi/extensions/guard-search.ts`
does it for pi. Piped `grep`, `git grep`, and text inside quotes or heredocs
are untouched.

## Testing after a change

```sh
~/.config/tmux/selftest.sh        # 25 checks; closes only empty tabs
~/.config/tmux/clicktest.py 1 3   # click sidebar rows 1 and 3
```

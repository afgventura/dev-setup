#!/usr/bin/env bash
# dev-setup installer (macOS; the pi and claude sections also run on Linux). Idempotent —
# safe to re-run after `git pull`.
#
#   ./install.sh            # everything
#   ./install.sh terminal   # ghostty + tmux + notifier only
#   ./install.sh pi         # pi coding agent config only
#   ./install.sh opencode   # opencode plugin config only
#   ./install.sh claude     # Claude Code hooks, defaults, ledger skill (macOS + Linux)
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
what="${1:-all}"
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
link() {  # link SRC DST — symlink, backing up a real file if one is in the way
  local src="$1" dst="$2"
  mkdir -p "$(dirname "$dst")"
  if [ -e "$dst" ] && [ ! -L "$dst" ]; then mv "$dst" "$dst.bak-$(date +%Y%m%d%H%M%S)"; fi
  ln -sfn "$src" "$dst"
}

# Chrome MCP native server port. 12306 is the bridge's own default, and it is
# what a plain machine and the cloud machine use. A machine where something else
# already owns 12306 sets a free port here, and every re-run keeps it:
#   CHROME_MCP_PORT=12399, or a one-line file ~/.config/dev-setup/chrome-mcp-port
# On this Mac, `cmx forward --auto` mirrors the cloud machine's own 12306.
CHROME_MCP_PORT="${CHROME_MCP_PORT:-$(cat "${XDG_CONFIG_HOME:-$HOME/.config}/dev-setup/chrome-mcp-port" 2>/dev/null || true)}"
CHROME_MCP_PORT="${CHROME_MCP_PORT:-12306}"
CHROME_MCP_URL="http://127.0.0.1:${CHROME_MCP_PORT}/mcp"

port_chrome_mcp_json() {  # port_chrome_mcp_json FILE — pi's mcp-adapter.json shape
  local url
  url=$(jq -r '((.mcpServers // {})["chrome-mcp"] // {}) | .url // empty' "$1")
  [ -n "$url" ] || return 0
  jq --arg u "$CHROME_MCP_URL" '.mcpServers["chrome-mcp"].url = $u' "$1" > "$1.tmp" && mv "$1.tmp" "$1"
}

port_chrome_mcp_toml() {  # port_chrome_mcp_toml FILE — Codex [mcp_servers.chrome-mcp]
  grep -q '^\[mcp_servers\.chrome-mcp\]' "$1" || return 0
  sed "/^\[mcp_servers\.chrome-mcp\]/,/^\[/ s|^url = .*|url = \"${CHROME_MCP_URL}\"|" "$1" > "$1.tmp" && mv "$1.tmp" "$1"
}

if [ "$what" = all ] || [ "$what" = terminal ]; then
  say "dependencies (brew)"
  for f in ghostty; do brew list --cask "$f" >/dev/null 2>&1 || brew install --cask "$f"; done
  for f in tmux fzf jq; do brew list "$f" >/dev/null 2>&1 || brew install "$f"; done

  say "tmux"
  link "$REPO/tmux/tmux.conf" "$HOME/.tmux.conf"
  for f in ui.conf ghostty-ui.sh sidebar.sh sidebar-list.sh sidebar-refresh.sh sidebar-click.sh sidebar-pos.sh sidebar-nav.sh sidebar-redraw.sh sidebar-ids.sh open-url.sh copy-release.sh agent-notify.sh vite-watchdog.sh selftest.sh clicktest.py; do
    link "$REPO/tmux/$f" "$HOME/.config/tmux/$f"
  done

  say "vite watchdog (launchd, every 5 s: kills agent-started Vite dev servers)"
  mkdir -p "$HOME/Library/LaunchAgents"
  P="$HOME/Library/LaunchAgents/com.gery.vite-watchdog.plist"
  sed "s|HOME_PLACEHOLDER|$HOME|" "$REPO/launchd/com.gery.vite-watchdog.plist" > "$P"
  launchctl bootout "gui/$(id -u)/com.gery.vite-watchdog" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$P"

  say "ghostty"
  mkdir -p "$HOME/.config/ghostty"
  cat > "$HOME/.config/ghostty/config" <<EOF
# Managed by dev-setup — edit $REPO/ghostty/config instead.
config-file = $REPO/ghostty/config
command = $HOME/.config/tmux/ghostty-ui.sh
EOF

  say "Agent Notifier.app"
  "$REPO/agent-notifier/build.sh"

  say "ssh: reuse the GitHub connection (every fetch/push otherwise pays a ~2 s handshake)"
  C="$HOME/.ssh/config"; mkdir -p "$HOME/.ssh"; touch "$C"; chmod 600 "$C"
  grep -q "dev-setup: reuse one SSH connection" "$C" || { printf '\n' >> "$C"; cat "$REPO/ssh/config.snippet" >> "$C"; }

  say "Codex config + hooks (search guard; Codex asks once to trust it)"
  C="$HOME/.codex/config.toml"; mkdir -p "$HOME/.codex"; touch "$C"
  if [ -f "$HOME/.codex/hooks.json" ] && ! grep -q guard-search "$HOME/.codex/hooks.json"; then
    jq -s '.[0] * .[1]' "$HOME/.codex/hooks.json" "$REPO/codex/hooks.json" > "$HOME/.codex/hooks.json.tmp" && mv "$HOME/.codex/hooks.json.tmp" "$HOME/.codex/hooks.json"
  elif [ ! -f "$HOME/.codex/hooks.json" ]; then cp "$REPO/codex/hooks.json" "$HOME/.codex/hooks.json"; fi
  if ! grep -q "agent-notify.sh" "$C"; then
    printf '\n' >> "$C"; sed "s|~/.config|$HOME/.config|" "$REPO/codex/config.snippet.toml" >> "$C"
  fi
  port_chrome_mcp_toml "$C"
  echo "   chrome-mcp url: $CHROME_MCP_URL"

  say "reload (live sessions)"
  tmux source-file "$HOME/.tmux.conf" 2>/dev/null || true
  tmux -L ui source-file "$HOME/.config/tmux/ui.conf" 2>/dev/null || true
  # A reload re-applies the bindings/hooks but not the layout, so leave the live
  # chrome server consistent: sidebar-redraw.sh re-records @sidebar/@content and
  # puts the sidebar back to @sidebar_width (it also repaints). Sourcing ui.conf
  # used to be enough to strand the keyboard on the sidebar, because the file
  # itself blanked the ids the click guards compared against.
  "$HOME/.config/tmux/sidebar-redraw.sh" >/dev/null 2>&1 || true
  echo "   Ghostty: press ⌘⇧, (Reload Configuration) or relaunch."
fi

if [ "$what" = all ] || [ "$what" = claude ]; then
  # Claude Code: hooks, defaults, ripgrep cap, ledger skill. Runs on macOS and Linux.
  command -v jq >/dev/null || { echo "jq is required"; exit 1; }
  say "Claude Code hook scripts"
  for f in guard-search.sh guard-wide-search.py guard-search-cost.py force-haiku-subagent.sh; do
    link "$REPO/claude/$f" "$HOME/.config/claude/$f"
  done

  say "ripgrep: 2 threads by default (RIPGREP_CONFIG_PATH)"
  link "$REPO/claude/ripgreprc" "$HOME/.config/ripgrep/ripgreprc"

  say "ledger skill + CLI (~/.agents/skills/ledger, ~/.local/bin/ledger)"
  link "$REPO/.agents/skills/ledger" "$HOME/.agents/skills/ledger"
  link "$REPO/.agents/skills/ledger/scripts/ledger.py" "$HOME/.local/bin/ledger"
  mkdir -p "$HOME/.claude/skills"
  [ -e "$HOME/.claude/skills/ledger" ] || ln -s "$HOME/.agents/skills/ledger" "$HOME/.claude/skills/ledger"

  say "~/.claude/settings.json: hooks (notifier, search guards, Haiku subagents, ledger) + defaults"
  S="$HOME/.claude/settings.json"; mkdir -p "$HOME/.claude"; [ -f "$S" ] || echo '{}' > "$S"
  # Hooks: drop any existing hook whose command we ship (and old notifier variants),
  # then append ours, so a re-run never duplicates and other hooks stay untouched.
  # Defaults: existing values win; env adds RIPGREP_CONFIG_PATH.
  jq --slurpfile h "$REPO/claude/hooks.json" --slurpfile d "$REPO/claude/settings.defaults.json" \
     --arg rg "$HOME/.config/ripgrep/ripgreprc" '
    ([$h[0][][].hooks[].command]) as $ours |
    def notify: test("agent-notify[.]sh");
    .hooks //= {} |
    reduce ($h[0] | to_entries[]) as $e (.;
      .hooks[$e.key] = (((.hooks[$e.key] // [])
        | map(.hooks |= map(select(.command as $c | (($ours | index([$c])) != null or ($c | notify)) | not)))
        | map(select(.hooks | length > 0))) + $e.value)) |
    ($d[0] + {env: ($d[0].env + {RIPGREP_CONFIG_PATH: $rg})}) * .
  ' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
fi

if [ "$what" = all ] || [ "$what" = pi ]; then
  say "pi coding agent"
  # Honour pi's own override so this works on machines that do not use ~/.pi/agent.
  PI_AGENT="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
  command -v pi >/dev/null 2>&1 || npm install -g @earendil-works/pi-coding-agent
  mkdir -p "$PI_AGENT/extensions"
  # config files are copied (pi rewrites them); extensions are linked
  for f in settings.json mcp.json mcp-adapter.json models.json subagents-local.json tasks-config.json; do
    if [ -f "$PI_AGENT/$f" ]; then
      jq -s '.[0] * .[1]' "$PI_AGENT/$f" "$REPO/pi/$f" > "$PI_AGENT/$f.tmp" && mv "$PI_AGENT/$f.tmp" "$PI_AGENT/$f"
    else cp "$REPO/pi/$f" "$PI_AGENT/$f"; fi
  done
  # The merge writes the repo's 12306, so re-apply this machine's port after it.
  port_chrome_mcp_json "$PI_AGENT/mcp-adapter.json"
  echo "   chrome-mcp url: $CHROME_MCP_URL"
  # Subagent children are full sessions now; drop the old slim-child tool allowlist,
  # which hid every extension and MCP tool (the merge above cannot remove a key).
  jq 'del(.tools)' "$PI_AGENT/subagents-local.json" > "$PI_AGENT/subagents-local.json.tmp" \
    && mv "$PI_AGENT/subagents-local.json.tmp" "$PI_AGENT/subagents-local.json"
  link "$REPO/pi/extensions/loop.ts" "$PI_AGENT/extensions/loop.ts"
  link "$REPO/pi/extensions/tasks.ts" "$PI_AGENT/extensions/tasks.ts"
  link "$REPO/pi/extensions/goal.ts" "$PI_AGENT/extensions/goal.ts"
  link "$REPO/pi/extensions/skills-inline.ts" "$PI_AGENT/extensions/skills-inline.ts"
  link "$REPO/pi/extensions/no-mesh.ts" "$PI_AGENT/extensions/no-mesh.ts"
  link "$REPO/pi/extensions/guard-search.ts" "$PI_AGENT/extensions/guard-search.ts"
  link "$REPO/pi/extensions/tab-status.ts" "$PI_AGENT/extensions/tab-status.ts"
  link "$REPO/pi/extensions/pi-subagents-local.ts" "$PI_AGENT/extensions/pi-subagents-local.ts"
  link "$REPO/pi/extensions/pi-subagents-ui.ts" "$PI_AGENT/extensions/pi-subagents-ui.ts"
  link "$REPO/pi/extensions/tmux-window-name" "$PI_AGENT/extensions/tmux-window-name"
  link "$REPO/pi/extensions/byteplus-pricing.ts" "$PI_AGENT/extensions/byteplus-pricing.ts"
  # one catch-all subagent type, model pinned; the old in-process engines are off.
  # Subagents run as child pi processes (with extensions, MCP and skills) via
  # extensions/pi-subagents-local.ts,
  # which speaks the same subagents:rpc v2 protocol that cc-my-pi's tasks expect.
  mkdir -p "$PI_AGENT/agents"
  link "$REPO/pi/agents/general-purpose.md" "$PI_AGENT/agents/general-purpose.md"
  S="$PI_AGENT/subagents.json"
  if [ -f "$S" ]; then jq -s '.[0] * .[1]' "$S" "$REPO/pi/subagents.json" > "$S.tmp" && mv "$S.tmp" "$S"; else cp "$REPO/pi/subagents.json" "$S"; fi
  # The globally installed pi has no `quietExtensionWarnings` setting (the fork does), so startup
  # warns about extension manifests pi cannot fix. Patch the installed dist; re-run after a pi update.
  link "$REPO/pi/patches/quiet-extension-warnings.mjs" "$PI_AGENT/patches/quiet-extension-warnings.mjs"
  node "$PI_AGENT/patches/quiet-extension-warnings.mjs" ||
    echo "   quiet-extension-warnings: not applied (this pi is not a version the patch knows) — re-port it"
  # cc-my-pi declares maxVisible/showAll but its task widget renders every task, so a
  # long list takes the screen; this makes the declared setting real. Re-run after
  # `pi update --extensions`, which reinstalls the package.
  node "$REPO/pi/patches/cap-task-widget.mjs"
  # cc-my-pi's statusline renders a fixed five extension statuses and silently drops every
  # other one, so the state this repo's own extensions publish (a watch or background run,
  # the loop, the goal, the subagent count) never reached the footer. Re-run after
  # `pi update --extensions`, which reinstalls the package.
  node "$REPO/pi/patches/statusline-armed-statuses.mjs"
  # cc-my-pi's git-info runs `git status --untracked-files=all` after every tool call in
  # every pi process. Many sessions in one checkout then hold .git/index.lock nearly all
  # the time and every pull or reset fails. Re-run after `pi update --extensions`.
  node "$REPO/pi/patches/cc-my-pi-no-git-poll.mjs"
  echo "   pi packages install on first run from settings.json → packages"

  say "pi package auto-update (launchd: at login and every 12 h)"
  # Keeps the extension packages current so the "Package Updates Available" banner
  # stops appearing. `pi update --extensions` only -- a plain `pi update` would
  # self-update pi and drop the patch applied just above.
  link "$REPO/pi/pi-package-update.sh" "$HOME/.config/pi/pi-package-update.sh"
  if [ "$(uname)" = "Darwin" ]; then
    mkdir -p "$HOME/Library/LaunchAgents"
    P="$HOME/Library/LaunchAgents/com.gery.pi-package-update.plist"
    sed "s|HOME_PLACEHOLDER|$HOME|" "$REPO/launchd/com.gery.pi-package-update.plist" > "$P"
    launchctl bootout "gui/$(id -u)/com.gery.pi-package-update" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$(id -u)" "$P"
    echo "   log: ~/.local/state/pi-package-update.log (only when something changed or failed)"
  else
    echo "   launchd is macOS-only; on Linux run ~/.config/pi/pi-package-update.sh from cron if wanted"
  fi
fi

if [ "$what" = all ] || [ "$what" = opencode ]; then
  say "opencode plugins (loop timers, session goals, compaction tags, model failover, TUI status)"
  OC="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
  mkdir -p "$OC/plugins"
  # A machine where ~/.config/opencode/plugins is already a symlink to this repo's
  # plugins dir shows every plugin without a per-plugin link, and link() would move
  # the real plugin dir aside and leave a dangling link in its place.
  if [ "$(cd "$OC/plugins" && pwd -P)" != "$(cd "$REPO/opencode/plugins" && pwd -P)" ]; then
    for p in loop goal compaction-clean model-failover; do link "$REPO/opencode/plugins/$p" "$OC/plugins/$p"; done
  fi
  C="$OC/opencode.json"; [ -f "$C" ] || echo '{}' > "$C"
  MODEL="auto/deepseek-v4.1-flash"
  # Drop any managed entry under plugins/ first, then re-add all, so this is idempotent.
  # model-failover takes an object entry, because it reads its route order from options.
  # The default model is the failover model, so this block owns it too.
  # experimental.todo gives models the todowrite tool and shows the task list in the TUI.
  jq --arg dir "$OC/plugins" --arg log "$HOME/.local/state/opencode-model-failover.log" --arg model "$MODEL" '
    .model = $model |
    .experimental.todo = true |
    .plugins = (
      (((.plugins // []) | map(select(
          ((type == "string") and startswith($dir + "/"))
          or ((type == "object") and (.package | type == "string") and (.package | startswith($dir + "/")))
          | not)))
       + [$dir + "/loop", $dir + "/goal", $dir + "/compaction-clean",
          {package: ($dir + "/model-failover"), options: {
            logFile: $log,
            routes: [
              {providerID: "opencode", modelID: "deepseek-v4.1-flash-free"},
              {providerID: "opencode-go", modelID: "deepseek-v4.1-flash"},
              {providerID: "byteplus", modelID: "deepseek-v4-1-flash-261017"}
            ]
          }}])
      | unique
    )
  ' "$C" > "$C.tmp" && mv "$C.tmp" "$C"
  echo "   linked $OC/plugins/{loop,goal,compaction-clean,model-failover}; listed in $C"
  echo "   default model: $MODEL (set in $C)"
  echo "   todo lists: enabled (experimental.todo in $C)"
  echo "   OpenCode reloads config live; restart the service if a plugin does not appear"
fi

say "done"

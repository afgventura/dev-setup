#!/usr/bin/env bash
# dev-setup installer (macOS; the claude section also runs on Linux). Idempotent —
# safe to re-run after `git pull`.
#
#   ./install.sh            # everything
#   ./install.sh terminal   # ghostty + tmux + notifier only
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
  for f in guard-search.sh guard-wide-search.py guard-search-cost.py guard-kill.py split-proxy.py; do
    link "$REPO/claude/$f" "$HOME/.config/claude/$f"
  done

  if [ "$(uname -s)" = Linux ]; then
    say "extra guards for the cloud machine (Go, type check, servers, web builds, heavy search)"
    for f in guard-all.py guard-go.py guard-typecheck.py guard-vite-dev.py guard-test-server.py guard-openscale-vitest.py guard-govisa-heavy-node.sh guard-heavy-search.py guard-branch-ci.py; do
      link "$REPO/claude/$f" "$HOME/.config/claude/$f"
    done
  fi

  if [ -d /opt/cmx ] && command -v systemctl >/dev/null 2>&1; then
    say "cmx limits: memory and processes for each session, and memory for all sessions"
    link "$REPO/systemd/cmx-session-limits.conf" "$HOME/.config/systemd/user/cmx-session-.scope.d/50-limits.conf"
    link "$REPO/systemd/cmx-all-sessions-limits.conf" "$HOME/.config/systemd/user/app-cmx.slice.d/50-limits.conf"
    systemctl --user daemon-reload
  fi

  say "ripgrep: 2 threads by default (RIPGREP_CONFIG_PATH)"
  link "$REPO/claude/ripgreprc" "$HOME/.config/ripgrep/ripgreprc"

  say "ledger skill + CLI (~/.agents/skills/ledger, ~/.local/bin/ledger)"
  link "$REPO/.agents/skills/ledger" "$HOME/.agents/skills/ledger"
  link "$REPO/.agents/skills/ledger/scripts/ledger.py" "$HOME/.local/bin/ledger"
  mkdir -p "$HOME/.claude/skills"
  [ -e "$HOME/.claude/skills/ledger" ] || ln -s "$HOME/.agents/skills/ledger" "$HOME/.claude/skills/ledger"

  say "~/.claude/settings.json: hooks (notifier, search guards, ledger) + Ember subagent defaults"
  S="$HOME/.claude/settings.json"; mkdir -p "$HOME/.claude"; [ -f "$S" ] || echo '{}' > "$S"
  # Hooks: drop any existing hook whose command we ship (and old notifier variants),
  # then append ours, so a re-run never duplicates and other hooks stay untouched.
  # Defaults: existing values win; env adds RIPGREP_CONFIG_PATH.
  jq --slurpfile h "$REPO/claude/hooks.json" --slurpfile d "$REPO/claude/settings.defaults.json" \
     --arg rg "$HOME/.config/ripgrep/ripgreprc" '
    ([$h[0][][].hooks[].command]) as $ours |
    def notify: test("agent-notify[.]sh");
    .hooks //= {} |
    .hooks.PreToolUse = (((.hooks.PreToolUse // [])
      | map(.hooks |= map(select(.command | test("force-haiku-subagent") | not)))
      | map(select(.hooks | length > 0)))) |
    reduce ($h[0] | to_entries[]) as $e (.;
      .hooks[$e.key] = (((.hooks[$e.key] // [])
        | map(.hooks |= map(select(.command as $c | (($ours | index([$c])) != null or ($c | notify)) | not)))
        | map(select(.hooks | length > 0))) + $e.value)) |
    ($d[0] + {env: ($d[0].env + {RIPGREP_CONFIG_PATH: $rg})}) * .
    | .env.CLAUDE_CODE_SUBAGENT_MODEL = "muse-ember-1.1"
    | .env.CLAUDE_CODE_SUBAGENT_MODEL_FORCE = "1"
    | .env.ANTHROPIC_BASE_URL = "http://127.0.0.1:8799"
    | del(.apiKeyHelper, .availableModels, .enforceAvailableModels)
  ' "$S" > "$S.tmp" && mv "$S.tmp" "$S"

  if [ "$(uname -s)" = Linux ]; then
    jq '.hooks.PreToolUse = ((.hooks.PreToolUse // [])
        | map(.hooks |= map(select((.command // "") | test("/guard-[a-z-]+[.](py|sh)$") | not)))
        | map(select(.hooks | length > 0)))
        + [{matcher: "Bash|Monitor|Grep", hooks: [{type: "command", command: "~/.config/claude/guard-all.py"}]}]
    ' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
  fi

  if command -v systemctl >/dev/null 2>&1; then
    say "claude-split-proxy (systemd user service, Linux)"
    link "$REPO/claude/claude-split-proxy.service" "$HOME/.config/systemd/user/claude-split-proxy.service"
    systemctl --user daemon-reload
    systemctl --user enable --now claude-split-proxy.service
  else
    echo "   split-proxy: no systemctl here; run claude/split-proxy.py yourself and keep it listening on 127.0.0.1:8799"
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

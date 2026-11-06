#!/bin/sh
# Verify a deployed hermes-agent-mixer directory through the real host contracts.
#
# A directory plugin is loaded as ``hermes_plugins.<slug>`` and MUST have a root
# __init__.py exposing register(ctx). A partial copy that omits it fails to load
# silently (one WARNING per process start) while `hermes plugins list` still shows
# the plugin as "enabled" from config — the guard looks installed and enforces
# nothing. Always run this after deploying.
#
# Usage: scripts/verify_deploy.sh [HERMES_HOME]   (default: ~/.hermes)
set -eu

home="${1:-$HOME/.hermes}"
plugin_dir="$home/plugins/hermes-agent-mixer"

if [ ! -d "$plugin_dir" ]; then
    echo "FAIL: no plugin directory at $plugin_dir" >&2
    exit 1
fi

# The loader's own precondition, checked before spending a full doctor run.
if [ ! -f "$plugin_dir/__init__.py" ]; then
    echo "FAIL: $plugin_dir/__init__.py is missing — the loader will refuse this directory." >&2
    echo "      Copy the repo root __init__.py (it re-exports register) and re-run." >&2
    exit 1
fi

echo "== plugins doctor ($home) =="
out=$(HERMES_HOME="$home" hermes plugins doctor hermes-agent-mixer 2>&1) || {
    printf '%s\n' "$out" >&2
    echo "FAIL: plugins doctor exited non-zero" >&2
    exit 1
}
printf '%s\n' "$out"

printf '%s\n' "$out" | grep -q "registration passed" || {
    echo "FAIL: doctor did not report a passing registration" >&2
    exit 1
}

echo "== registry row =="
row=$(HERMES_HOME="$home" hermes plugins list --plain 2>&1 | grep -E "[[:space:]]hermes-agent-mixer$") || {
    echo "FAIL: hermes-agent-mixer has no row in 'hermes plugins list'" >&2
    exit 1
}
printf '%s\n' "$row"
printf '%s\n' "$row" | grep -q "^enabled" || {
    echo "FAIL: plugin row is not enabled" >&2
    exit 1
}

echo "OK: deployed plugin passes discovery, import, registration and is enabled."
echo "NOTE: a gateway started before the deploy holds no hooks — restart it to arm the dials."

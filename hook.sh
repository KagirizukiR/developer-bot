#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"
OUTBOX="$HOME/workspace/developer-bot/state/outbox"
mkdir -p "$OUTBOX"
first="$(find "$OUTBOX" -maxdepth 1 -name '*.json' -printf '%T@ %p\n' 2>/dev/null | sort -n | head -1 | cut -d' ' -f2-)"
if [[ -z "$first" ]]; then silent "developer-bot: no conversation request"; fi
payload="$(jq -c . "$first")"
if [[ "${HATCH_HOOK_DRY_RUN:-0}" == "1" ]]; then silent "developer-bot: dry run request pending"; fi
wake "developer-bot conversation request" "$payload"

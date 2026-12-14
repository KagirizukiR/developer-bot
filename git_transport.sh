#!/bin/sh
set -eu
cd "$(dirname "$0")"
GIT_SSH_COMMAND="ssh -i /home/hatch/.ssh/developer_bot_ed25519 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ProxyCommand='python3 /home/hatch/workspace/developer-bot/http-connect-proxy.py %h %p'"
export GIT_SSH_COMMAND
exec git -c gc.auto=0 -c maintenance.auto=false "$@"

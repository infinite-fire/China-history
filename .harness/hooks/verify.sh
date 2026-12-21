#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    echo "Usage: verify.sh PROJECT CHANGE_ID" >&2
    exit 2
fi
root="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
exec python3 "$root/scripts/harness.py" --project "$1" check "$2"

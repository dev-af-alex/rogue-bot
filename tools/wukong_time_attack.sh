#!/usr/bin/env bash
# One Linux user unit per attempt. The caller can close its terminal after launch.
set -euo pipefail
cd "$(dirname "$0")/.."
uv_bin=$(command -v uv)
environment=(--setenv=PATH)
for key in ANDROID_SERIAL ROGUE_MANAGED_AVD XDG_DATA_HOME; do
    if [[ -v "$key" ]]; then
        environment+=("--setenv=$key")
    fi
done
exec systemd-run --user --collect --unit=rogue-wukong-time-attack \
    --service-type=exec --working-directory="$PWD" --expand-environment=no \
    --property=RuntimeMaxSec=960 --property=Restart=no "${environment[@]}" \
    "$uv_bin" run --locked python -u tools/wukong_time_attack.py "$@"

#!/usr/bin/env bash
# Linux launcher for the Google Play AVD. Never start a series from here.
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${ANDROID_HOME:-"$HOME/Android/Sdk"}
export ANDROID_SERIAL=emulator-5554 ROGUE_CAPTURE=grpc
export PATH="$sdk/platform-tools:$PATH"
mode=${ROGUE_GPU:-host}
cache=${XDG_CACHE_HOME:-"$HOME/.cache"}/rogue-bot
avd=RogueLegend37

nvidia_libraries() {
    local package version dir staging
    package=$(dpkg-query -W -f='${Version}' libnvidia-compute-595-server:amd64)
    version=${package%%-*}
    grep -Fq " $version " /proc/driver/nvidia/version || {
        echo "NVIDIA driver and packages differ. Check the loaded kernel module." >&2
        exit 1
    }
    dir="$cache/nvidia-$version"
    if [[ ${1:-} == --prepare && ! -d $dir ]]; then
        mkdir -p "$cache"
        staging=$(mktemp -d "$cache/.nvidia.XXXXXXXX")
        (
            cd "$staging"
            apt-get download "libnvidia-gl-595-server:amd64=$package" \
                "libnvidia-encode-595-server:amd64=$package" \
                "libnvidia-decode-595-server:amd64=$package"
            for file in ./*.deb; do dpkg-deb -x "$file" libs; done
            mv -T libs "$dir"
            for file in ./*.deb; do unlink "$file"; done
        )
        rmdir "$staging"
    fi
    if [[ ! -f $dir/usr/share/vulkan/icd.d/nvidia_icd.json ]]; then
        echo "Run bash tools/emulator.sh --prepare first, or set ROGUE_GPU=swiftshader." >&2
        exit 1
    fi
    export LD_LIBRARY_PATH="$dir/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export VK_DRIVER_FILES="$dir/usr/share/vulkan/icd.d/nvidia_icd.json"
    export VK_ICD_FILENAMES="$VK_DRIVER_FILES"
}

if [[ $# == 0 ]] && systemctl --user is-active --quiet rogue-panel-grpc; then
    echo "Using the running emulator panel at http://127.0.0.1:8766"
    unset LD_LIBRARY_PATH VK_ICD_FILENAMES VK_DRIVER_FILES
    exec xdg-open http://127.0.0.1:8766
fi
if [[ ${1:-} == --prepare ]]; then
    nvidia_libraries --prepare
    exit 0
fi
case "$mode" in
    host) nvidia_libraries; export ROGUE_NVENC=${ROGUE_NVENC:-1} ;;
    swiftshader) ;;
    *) echo "Use ROGUE_GPU=host or swiftshader" >&2; exit 1 ;;
esac
if [[ ${1:-} != --avd-only ]]; then
    unset VK_ICD_FILENAMES VK_DRIVER_FILES
    export ROGUE_MANAGED_AVD=1
    exec uv run --locked rogue-panel --port 8766 "$@"
fi

selected_avd() {
    adb -s "$ANDROID_SERIAL" emu avd name 2>/dev/null | sed -n '1{s/\r$//;p;}'
}
if adb devices | grep -q "^$ANDROID_SERIAL[[:space:]]"; then
    [[ $(selected_avd) == "$avd" ]] || { echo "Port 5554 belongs to another device." >&2; exit 1; }
    echo "Using the running $avd. Renderer settings apply at cold start."
else
    gpu=()
    if [[ $mode == host ]]; then
        gpu=(--setenv="LD_LIBRARY_PATH=$LD_LIBRARY_PATH" --setenv="VK_DRIVER_FILES=$VK_DRIVER_FILES"
             --setenv="VK_ICD_FILENAMES=$VK_ICD_FILENAMES" --setenv=MESA_LOADER_DRIVER_OVERRIDE=zink
             --setenv=GALLIUM_DRIVER=zink --setenv=LIBGL_KOPPER_DRI2=true)
    fi
    systemd-run --user --collect --unit=roguelegend37-avd "${gpu[@]}" \
        "$sdk/emulator/emulator" -avd "$avd" -port 5554 -no-window -gpu "$mode" \
        -no-snapshot -no-boot-anim -no-audio -no-metrics -grpc 8554 -grpc-use-token
    timeout 120 adb -s "$ANDROID_SERIAL" wait-for-device
    [[ $(selected_avd) == "$avd" ]] || exit 1
    timeout 120 adb -s "$ANDROID_SERIAL" shell 'until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 1; done'
    # A successful am start can still return to Home during Android startup.
    sleep 8
    launches=0
    for ((attempt=0; attempt<30; attempt++)); do
        focus=$(adb -s "$ANDROID_SERIAL" shell 'dumpsys window | grep mCurrentFocus' || true)
        if [[ $focus == *com.pockethaven.roguelegend/* ]]; then break; fi
        if [[ $focus == *com.google.android.apps.nexuslauncher/* || $focus == *com.android.launcher3/* ]]; then
            if (( launches >= 2 )); then break; fi
            adb -s "$ANDROID_SERIAL" shell am start -W -a android.intent.action.MAIN \
                -c android.intent.category.LAUNCHER \
                -n com.pockethaven.roguelegend/com.pockethaven.pocketroll.GameActivity
            launches=$((launches + 1))
            sleep 7
            continue
        fi
        sleep 1
    done
    if [[ $focus != *com.pockethaven.roguelegend/* ]]; then
        echo "Check the emulator screen in Live view." >&2
    fi
fi
adb -s "$ANDROID_SERIAL" shell 'dumpsys SurfaceFlinger | grep "GLES:"'

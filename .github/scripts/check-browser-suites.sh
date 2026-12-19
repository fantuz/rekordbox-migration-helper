#!/usr/bin/env bash
# Each harness owns a disposable library and HTTP server. Keep the long
# language suite on its own display while its companion checks run in sequence.
set -euo pipefail
browser=${1:?provide a Playwright browser}
output=${2:?provide an artifact directory}
mkdir -p "$output"

# GitHub runners have no physical audio device. Give the real browser
# decoders a software sink for audition, seek and natural-end assertions.
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  # The player decodes ALAC, WMA and compressed AIFF-C with an installed FFmpeg, and the server
  # measures the waveform of every file FFmpeg reads. The audition formats and waveform checks use
  # it, and also check a Workbench without FFmpeg. The waveform check makes its synthetic audio with it.
  if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    sudo apt-get install -y --no-install-recommends ffmpeg
  fi
  if ! command -v pactl >/dev/null || ! pactl info >/dev/null 2>&1; then
    sudo apt-get install -y --no-install-recommends pulseaudio pulseaudio-utils
    if ! pactl info >/dev/null 2>&1; then
      pulseaudio --start --exit-idle-time=-1
    fi
  fi
  ci_sink_module=$(pactl load-module module-null-sink sink_name=workbench_ci)
  trap 'pactl unload-module "$ci_sink_module"' EXIT
  pactl set-default-sink workbench_ci
  export PULSE_SINK=workbench_ci
fi

run_suite() {
  local name=$1 started=$SECONDS
  shift
  echo "Starting $name ($browser)"
  if "$@" >"$output/$name.log" 2>&1; then
    echo "Passed $name ($browser) in $((SECONDS - started))s"
  else
    echo "Failed $name ($browser), see $name.log" >&2
    tail -n 200 "$output/$name.log" >&2
    return 1
  fi
}

run_suite interface env GTK_OVERLAY_SCROLLING=0 xvfb-run -a -n 99 python packaging/check_browser_languages.py \
  --headed --browser "$browser" --output "$output" &
interface_pid=$!

failed=0
if [[ $browser == chromium ]]; then
  run_suite integrity python packaging/check_workflow_integrity.py \
    --output "$output/workflow-integrity" || failed=1
fi
run_suite dropbox xvfb-run -a -n 199 python packaging/check_dropbox_connector_ui.py \
  --headed --browser "$browser" --output "$output/dropbox-connector" || failed=1
run_suite cloud xvfb-run -a -n 199 python packaging/check_cloud_connections_ui.py \
  --headed --browser "$browser" --output "$output/cloud-connections" || failed=1
run_suite usb_integrity python packaging/check_usb_integrity_ui.py --browser "$browser" || failed=1
run_suite issue_fixes python packaging/check_issue_fixes_ui.py --browser "$browser" || failed=1
run_suite track_editor python packaging/check_track_editor_exit_ui.py --browser "$browser" || failed=1
run_suite library_history python packaging/check_library_history_ui.py --browser "$browser" \
  --output "$output/library-history" || failed=1
run_suite audio_grid python packaging/check_audio_grid_ui.py --browser "$browser" \
  --output "$output/audio-grid" || failed=1
wait "$interface_pid" || failed=1
exit "$failed"

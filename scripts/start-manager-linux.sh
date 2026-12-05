#!/usr/bin/env bash
set -euo pipefail

# httpx does not accept socks:// in proxy environment variables. The manager
# connects directly to the configured model gateway, so remove inherited
# proxy settings before launching Python (and for local health checks).
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.tmp/pyvenv/bin/python"
PORT="${NOVEL_HELPER_PORT:-18765}"
LOG="$ROOT/backend/integration_data/manager.log"
PIDFILE="$ROOT/backend/integration_data/manager.pid"
BASE="http://127.0.0.1:$PORT"

mkdir -p "$ROOT/backend/integration_data"

healthy() {
  curl -fsS --max-time 2 "$BASE/api/health" >/dev/null 2>&1
}

start() {
  if healthy; then
    echo "小说助手管理端已在运行：$BASE"
    return 0
  fi
  [[ -x "$PY" ]] || { echo "缺少 Python 虚拟环境：$PY" >&2; return 1; }
  nohup env \
    PLAYWRIGHT_BROWSERS_PATH="$ROOT/backend/playwright-browsers" \
    HEADLESS="${HEADLESS:-True}" \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    "$PY" "$ROOT/backend/manager/app.py" --port "$PORT" \
    >> "$LOG" 2>&1 < /dev/null &
  echo "$!" > "$PIDFILE"
  for _ in $(seq 1 30); do
    if healthy; then
      echo "小说助手管理端已启动：$BASE"
      echo "PID: $(cat "$PIDFILE")"
      echo "日志: $LOG"
      return 0
    fi
    sleep 0.5
  done
  echo "启动超时，请查看日志：$LOG" >&2
  return 1
}

stop() {
  if [[ -f "$PIDFILE" ]]; then
    pid="$(cat "$PIDFILE")"
    if kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid"
    fi
    for _ in $(seq 1 40); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.25
    done
    kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" || true
  fi
  echo "小说助手管理端已停止"
}

status() {
  if healthy; then
    curl -fsS "$BASE/api/health"
    echo
  else
    echo "小说助手管理端未运行：$BASE"
    return 1
  fi
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *) echo "用法：$0 {start|stop|restart|status}" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# Linux / WSL best-effort version of scripts/start.ps1.
#   scripts/start.sh [--install] [--dry-run] [--no-web] [--api-port 8000] [--web-port 5180]
#   scripts/start.sh --stop        # stop what this script started (.run/*.pid)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN="$ROOT/.run"; API_PORT=8000; WEB_PORT=5180; INSTALL=0; DRY=0; NOWEB=0; STOP=0
while [ $# -gt 0 ]; do
  case "$1" in
    --install) INSTALL=1 ;; --dry-run) DRY=1 ;; --no-web) NOWEB=1 ;; --stop) STOP=1 ;;
    --api-port) API_PORT="$2"; shift ;; --web-port) WEB_PORT="$2"; shift ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac; shift
done
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8
PY="$ROOT/.venv/bin/python"
step() { if [ "$DRY" = 1 ]; then echo "  [dry-run] $1"; else echo "  -> $1"; eval "$2"; fi; }

if [ "$STOP" = 1 ]; then
  for f in "$RUN"/*.pid; do [ -e "$f" ] || continue
    pid=$(head -1 "$f"); step "stop $(basename "$f" .pid) (pid $pid)" "kill -- -$pid 2>/dev/null || kill $pid 2>/dev/null || true; rm -f '$f'"
  done; exit 0
fi

echo "=== 1. 檢查環境 ==="
[ -x "$PY" ] && echo "  [OK] $($PY --version)" || echo "  [!!] 還沒有 .venv（加 --install）"
command -v node >/dev/null && echo "  [OK] node $(node --version)" || echo "  [!!] 沒有 Node.js"
curl -fsS -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && echo "  [OK] Ollama 開著" || echo "  [!!] Ollama 沒開（ollama serve；AI 功能才需要）"

if [ "$INSTALL" = 1 ]; then
  echo "=== 2. 安裝 ==="
  if [ ! -x "$PY" ]; then
    if command -v uv >/dev/null; then step "uv venv --python 3.11 .venv" "uv venv --python 3.11 '$ROOT/.venv'"
    else step "python3.11 -m venv .venv" "python3.11 -m venv '$ROOT/.venv'"; fi
  fi
  PKGS="-e $ROOT/engine[dev,mcp] -e $ROOT/services/api[dev] -e $ROOT/services/worker -e $ROOT/services/platform[dev,mcp,analytics]"
  if command -v uv >/dev/null; then step "uv pip install (4 local packages)" "uv pip install --python '$PY' $PKGS"
  else step "pip install (4 local packages)" "'$PY' -m pip install $PKGS"; fi
  [ "$NOWEB" = 1 ] || step "npm --prefix apps/web install" "npm --prefix '$ROOT/apps/web' install"
fi

echo "=== 3. 啟動 ==="
step "mkdir .run" "mkdir -p '$RUN' && echo '*' > '$RUN/.gitignore'"
cd "$ROOT"
step "API on :$API_PORT" "setsid '$PY' -X utf8 -m uvicorn cellgen_api.main:app --port $API_PORT --app-dir services/api > '$RUN/api.log' 2>&1 & echo \$! > '$RUN/api.pid'"
[ "$NOWEB" = 1 ] || step "web on :$WEB_PORT" "setsid npm --prefix apps/web run dev -- --port $WEB_PORT --strictPort > '$RUN/web.log' 2>&1 & echo \$! > '$RUN/web.pid'"

echo "=== 4. 等健康檢查 ==="
if [ "$DRY" = 1 ]; then echo "  [dry-run] poll http://localhost:$API_PORT/api/platform/health/ready"; exit 0; fi
for _ in $(seq 1 90); do
  if curl -fsS -m 5 "http://localhost:$API_PORT/api/platform/health/ready" 2>/dev/null | grep -q '"ready":true'; then
    echo "  [OK] 平台可以用了"; [ "$NOWEB" = 1 ] || echo "網頁 http://localhost:$WEB_PORT/"
    (command -v xdg-open >/dev/null && [ "$NOWEB" = 0 ] && xdg-open "http://localhost:$WEB_PORT/" >/dev/null 2>&1) || true
    exit 0
  fi; sleep 2
done
echo "  [XX] API 沒有就緒，看 .run/api.log"; exit 1

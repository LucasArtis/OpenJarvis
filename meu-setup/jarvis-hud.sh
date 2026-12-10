#!/usr/bin/env bash
# Abre o J.A.R.V.I.S. HUD (modo filme) neste computador.
set -e
OJ_HOME="${OJ_HOME:-$HOME/.openjarvis}"
PY="$OJ_HOME/src/.venv/bin/python"
[ -x "$PY" ] || PY="$OJ_HOME/.venv/bin/python"
DIR="$(cd "$(dirname "$0")" && pwd)"
MODELO="${1:-qwen3.5:4b}"
URL="http://127.0.0.1:8765"
[ -n "$GROQ_API_KEY$CEREBRAS_API_KEY$GEMINI_API_KEY" ] || (ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$MODELO") || ollama pull "$MODELO" || true
"$PY" "$DIR/hud/jarvis_hud.py" --model "$MODELO" &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT INT TERM
for i in $(seq 1 60); do curl -fs "$URL/api/health" >/dev/null 2>&1 && break; sleep 1; done
if [ "$(uname)" = Darwin ]; then
  open -na "Google Chrome" --args --app="$URL" --start-fullscreen 2>/dev/null || open "$URL"
else
  (google-chrome --app="$URL" --start-fullscreen || chromium --app="$URL" --start-fullscreen || xdg-open "$URL") >/dev/null 2>&1 &
fi
echo "J.A.R.V.I.S. rodando em $URL  (Ctrl+C para desligar)"
wait $PID

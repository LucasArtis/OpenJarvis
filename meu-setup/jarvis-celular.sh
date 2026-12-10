#!/usr/bin/env bash
# Liga o OpenJarvis e libera o acesso pelo celular via Tailscale (HTTPS).
# Uso:  bash jarvis-celular.sh      (deixe o terminal aberto; Ctrl+C para parar)
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

TS="$(command -v tailscale || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)"
if [ ! -x "$TS" ]; then
  echo "Tailscale não encontrado. Rode antes: bash instalar-mac-linux.sh"; exit 1
fi

# Publica a interface (porta 5173) só para os seus aparelhos, com HTTPS.
"$TS" serve --bg 5173 >/dev/null 2>&1 || sudo "$TS" serve --bg 5173
ENDERECO="$("$TS" status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"

echo
echo "  Abra no celular (com o Tailscale ligado nele):"
echo "      https://$ENDERECO/jarvis.html"
echo "  Na primeira vez, toque em 'Continue without sharing' e permita o microfone."
echo

# Sem esta variável a interface recusa o endereço *.ts.net (erro 403).
export __VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS=.ts.net
exec jarvis gui --no-browser

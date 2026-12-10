#!/usr/bin/env bash
# Instala o OpenJarvis com voz em português (PT-BR) no Mac ou no Linux,
# e prepara o acesso pelo celular via Tailscale.
# Uso:  bash instalar-mac-linux.sh
set -euo pipefail

OJ_HOME="${OPENJARVIS_HOME:-$HOME/.openjarvis}"
export PATH="$HOME/.local/bin:$PATH"
SO="$(uname -s)"

passo() { printf '\n\033[1;36m==> %s\033[0m\n' "$1"; }
aviso() { printf '\033[1;33m[aviso] %s\033[0m\n' "$1"; }

# 1. OpenJarvis (instalador oficial: uv, Python, Ollama e o modelo qwen3.5:2b)
if [ -x "$OJ_HOME/.venv/bin/jarvis" ]; then
  passo "OpenJarvis já está instalado em $OJ_HOME"
else
  passo "Instalando o OpenJarvis (instalador oficial, ~3 min)"
  curl -fsSL https://open-jarvis.github.io/OpenJarvis/install.sh | bash
fi
JARVIS="$OJ_HOME/.venv/bin/jarvis"

# 2. Dependências de voz (Whisper para ouvir, Kokoro para falar, microfone)
passo "Instalando as dependências de voz"
#    (no ambiente do 'jarvis' e no ambiente que o 'jarvis gui' usa para o servidor)
(cd "$OJ_HOME/src" && uv pip install --python "$OJ_HOME/.venv/bin/python" -e ".[desktop,voice]")
(cd "$OJ_HOME/src" && uv sync --extra desktop --extra voice)

# 3. espeak-ng (o Kokoro precisa dele para falar português)
#    e, no Linux, PortAudio (microfone e alto-falante; no Mac já vem junto)
passo "Instalando o espeak-ng e o áudio"
if [ "$SO" = "Darwin" ]; then
  if command -v espeak-ng >/dev/null 2>&1; then echo "espeak-ng já instalado"
  elif command -v brew >/dev/null 2>&1; then brew install espeak-ng
  else aviso "Instale o Homebrew (https://brew.sh) e rode: brew install espeak-ng"; fi
elif command -v apt-get >/dev/null 2>&1; then sudo apt-get install -y espeak-ng libportaudio2
elif command -v dnf >/dev/null 2>&1; then sudo dnf install -y espeak-ng portaudio
elif command -v pacman >/dev/null 2>&1; then sudo pacman -S --noconfirm espeak-ng portaudio
else aviso "Instale os pacotes espeak-ng e portaudio pelo gerenciador do seu Linux."; fi

# 4. Voz em português do Brasil
passo "Configurando voz em português"
"$JARVIS" config set speech.language pt
"$JARVIS" config set speech.model small
"$JARVIS" config set speech.tts_backend kokoro
"$JARVIS" config set speech.voice_id pf_dora      # ou pm_alex (masculina)

# 5. Modo Jarvis (tela de conversa por voz para o celular)
passo "Instalando o modo Jarvis"
AQUI="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$AQUI/jarvis.html" ]; then cp "$AQUI/jarvis.html" "$OJ_HOME/src/frontend/public/jarvis.html"; echo "ok"
else aviso "jarvis.html não está na mesma pasta deste script."; fi

# 5b. Cérebro maior para o HUD (modo filme)
passo "Baixando o modelo qwen3.5:9b para o HUD (pode demorar)"
ollama pull qwen3.5:9b || aviso "Não consegui baixar o qwen3.5:9b agora; o jarvis-hud.sh tenta de novo."

# 6. Node.js 22.22+ e npm 11.19+ (a interface web exige essas versões)
passo "Verificando Node.js e npm"
if ! command -v npm >/dev/null 2>&1; then
  if [ "$SO" = "Darwin" ] && command -v brew >/dev/null 2>&1; then brew install node
  else aviso "Instale o Node.js 22 ou mais novo: https://nodejs.org"; fi
fi
if command -v npm >/dev/null 2>&1; then
  NPM_MAJOR="$(npm -v | cut -d. -f1)"; NPM_MINOR="$(npm -v | cut -d. -f2)"
  if [ "$NPM_MAJOR" -lt 11 ] || { [ "$NPM_MAJOR" -eq 11 ] && [ "$NPM_MINOR" -lt 19 ]; }; then
    echo "npm $(npm -v) é antigo; atualizando para o npm 11"
    npm install -g npm@11 || sudo npm install -g npm@11
  fi
fi

# 7. Tailscale (para abrir o Jarvis no celular com HTTPS e microfone)
passo "Verificando o Tailscale"
if command -v tailscale >/dev/null 2>&1 || [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
  echo "Tailscale já instalado"
elif [ "$SO" = "Darwin" ]; then
  aviso "Instale o app Tailscale: https://tailscale.com/download/mac (ou pela App Store) e faça login."
else
  curl -fsSL https://tailscale.com/install.sh | sh
  sudo tailscale up
fi

passo "Pronto!"
cat <<EOF
  No computador, conversar por voz:   jarvis chat --voice
  No computador, interface gráfica:   jarvis gui
  No celular:                          bash jarvis-celular.sh  (e abra o link no celular)
  Diagnóstico:                         jarvis doctor
(Se 'jarvis' não for encontrado, abra um terminal novo.)
EOF

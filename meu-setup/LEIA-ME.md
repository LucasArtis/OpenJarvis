# Jarvis no computador e no iPhone (voz em português)

## 1. No computador (uma vez só)
Baixe esta pasta `meu-setup` e, dentro dela, rode:

- **Mac / Linux:** `bash instalar-mac-linux.sh`
- **Windows (PowerShell):** `powershell -ExecutionPolicy Bypass -File .\instalar-windows.ps1`

Ele instala o OpenJarvis, o modelo local, a voz em português (Whisper + Kokoro),
o modo Jarvis e o Tailscale. Depois, faça login no Tailscale.

## 2. No iPhone (uma vez só)
Instale o app **Tailscale** e entre com a mesma conta do computador.

## 3. Para usar
- **No computador, por voz:** `jarvis chat --voice`
- **No iPhone:** no computador rode `bash jarvis-celular.sh` (Windows: `jarvis-celular.ps1`),
  abra no Safari o endereço `https://…ts.net/jarvis.html` que aparecer, e use
  Compartilhar → **Adicionar à Tela de Início**. Abra o ícone "Jarvis" e toque na esfera.

## 4. Modo filme (HUD em tela cheia no computador)
Windows: `powershell -ExecutionPolicy Bypass -File .\jarvis-hud.ps1`  ·  Mac/Linux: `bash jarvis-hud.sh`

Clique na tela, permita o microfone e diga "Jarvis, ...". Exemplos: "abra o YouTube", "mostre quem foi Nikola Tesla",
"como está o tempo em São Paulo?", "como está o meu computador?", "pesquise notícias de tecnologia",
"liste meus Downloads". Comandos e alterações em arquivos aparecem numa janela e só rodam se você disser "sim".
Precisa de ~16 GB de RAM para o qwen3.5:9b (use `-Modelo qwen3.5:4b` se ficar lento).

## Histórico
Resumo da conversa e próximos passos: [HISTORICO.md](HISTORICO.md)

## Dicas
- Toque na esfera enquanto ele fala para interromper. Diga "até logo, Jarvis" para encerrar.
- ⚙︎ no canto: voz (Dora, Alex, Santa ou a do iPhone), como ele te chama, modelo e sensibilidade do microfone.
- Modelo mais inteligente (se o computador aguentar): `ollama pull qwen3.5:9b` e escolha no ⚙︎.
- O computador precisa ficar ligado. Problemas: `jarvis doctor`.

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

### Deixar o Jarvis rápido (cérebro na nuvem, opcional)
Sem placa de vídeo, o cérebro local é lento. Com a **Groq** (grátis, com limite diário) ele responde em ~1 s:
Jeito fácil: `powershell -ExecutionPolicy Bypass -File .\configurar-nuvem.ps1` e cole a chave quando pedir
(reconhece Groq, Cerebras ou Gemini, testa a chave, salva e já abre o Jarvis). Ou, manualmente:
1. Entre em **console.groq.com**, faça login e vá em **API Keys → Create API Key**. Copie a chave.
2. No PowerShell (a chave fica só no seu PC; **nunca cole a chave em chats**):
   `[Environment]::SetEnvironmentVariable('GROQ_API_KEY', 'COLE_A_CHAVE_AQUI', 'User')`
3. Feche e abra o PowerShell de novo e rode o `jarvis-hud.ps1`. Deve aparecer "cérebro na nuvem: Groq".
Para voltar ao local: `[Environment]::SetEnvironmentVariable('GROQ_API_KEY', $null, 'User')`.
Alternativas grátis (mesmo passo a passo, troque o nome da variável):
- **Cerebras** — cloud.cerebras.ai → API Keys → variável `CEREBRAS_API_KEY`
- **Google Gemini** — aistudio.google.com → Get API key → variável `GEMINI_API_KEY`
Suas perguntas vão para a Groq; arquivos e comandos continuam rodando só no seu PC, com sua autorização.

**Audição:** por padrão usa o reconhecimento do Edge (rápido, bom em português; o áudio vai para a Microsoft).
O botão "Audição" no rodapé troca para o Whisper local (nada sai do PC, mas é mais lento).

## Histórico
Resumo da conversa e próximos passos: [HISTORICO.md](HISTORICO.md)

## Dicas
- Toque na esfera enquanto ele fala para interromper. Diga "até logo, Jarvis" para encerrar.
- ⚙︎ no canto: voz (Dora, Alex, Santa ou a do iPhone), como ele te chama, modelo e sensibilidade do microfone.
- Modelo mais inteligente (se o computador aguentar): `ollama pull qwen3.5:9b` e escolha no ⚙︎.
- O computador precisa ficar ligado. Problemas: `jarvis doctor`.

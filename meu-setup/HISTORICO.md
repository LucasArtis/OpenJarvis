# Histórico do projeto "Jarvis no computador e no iPhone"

Resumo da conversa com o Claude (sessão de 10/12/2026), para continuar em sessões futuras.
Idioma combinado: **sempre responder em português do Brasil.**

## Objetivo
Ter um "Jarvis" (estilo assistente do Tony Stark) com **conversa por voz em português**,
rodando **localmente** com o OpenJarvis, usável **no computador (Mac e Windows)** e **no iPhone 17 Pro**.

## O que foi feito
1. Clonado o OpenJarvis (framework de IA local de Stanford). Testes: 10.148 passaram, 2 falharam
   só por bloqueio de rede da nuvem (99,98%).
2. Instalados no contêiner de teste: dependências, Ollama e o modelo `qwen3.5:2b`. O `jarvis ask` respondeu em português.
3. Configurada a voz em PT-BR (`jarvis config set ...`):
   `speech.language=pt`, `speech.model=small`, `speech.tts_backend=kokoro`, `speech.voice_id=pf_dora`.
   Testado: Kokoro falou "Boa noite, senhor..." e o Whisper transcreveu igual.
4. Criados os scripts desta pasta:
   - `instalar-mac-linux.sh`: testado do zero num usuário Linux limpo (ok).
   - `instalar-windows.ps1`: **ainda não testado** (não havia Windows disponível).
   - `jarvis-celular.sh` / `.ps1`: liga o Jarvis e publica via `tailscale serve` (HTTPS) para o iPhone.
   - `jarvis.html`: **modo Jarvis**, com esfera animada, conversa sem as mãos, persona de mordomo britânico,
     respostas faladas e ajustes (voz Dora/Alex/Santa/iPhone, tratamento, modelo, sensibilidade).
     Testado de ponta a ponta num iPhone simulado: ouviu "qual é a capital da França?" e respondeu falando.
5. Tudo salvo no fork `LucasArtis/openjarvis`, branch `claude/meu-setup-jarvis`.

## Detalhes técnicos importantes (aprendidos nos testes)
- A interface exige **npm 11.19+** (`engine-strict`); o script atualiza.
- Sem `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS=.ts.net`, o endereço do Tailscale dá **403**; o script do celular já define.
- O `jarvis gui` liga o servidor com `uv run --extra desktop` dentro de `src/`; por isso o script instala
  `desktop` e `voice` também em `src/.venv` (senão o servidor fica sem voz).
- O Kokoro fica no extra `voice` (não no `desktop`). O espeak-ng vem embutido (`espeakng_loader`).
  No Linux é preciso PortAudio (`libportaudio2`).
- O iPhone só libera o microfone em HTTPS: por isso o Tailscale.
- Na 1ª abertura da interface aparece "Win a Mac mini": escolher **Continue without sharing**.

## Situação atual / próximos passos
- [x] Tailscale instalado no iPhone (falta login com a mesma conta do computador).
- [ ] Instalar no **Mac** (recomendado como principal) com `bash instalar-mac-linux.sh`.
- [ ] Instalar no **Windows** com `instalar-windows.ps1`. 1º teste real (10/12): o instalador oficial parou por falta do
      **Visual Studio Build Tools (C++)**; o usuário instalou via winget. O script agora instala isso sozinho e
      sempre roda o instalador oficial (que continua de onde parou). Scripts .ps1 salvos em UTF-8 com BOM.
      O instalador oficial travou em "Running OllamaSetup.exe /S" (Start-Process -Wait espera o app do
      Ollama, que não fecha); destravou com "Quit Ollama" no ícone da bandeja. O script agora instala o
      Ollama via winget antes. A compilação do openjarvis-rust levou ~15 min no notebook.
      Instalação no Windows CONCLUÍDA (voz PT-BR, modo Jarvis, Node 26). O winget do Tailscale falhou
      (id com maiúsculas errado, corrigido para Tailscale.Tailscale).
- [ ] Tailscale nos computadores, mesma conta.
- [ ] Rodar `jarvis-celular`, abrir `https://<pc>.ts.net/jarvis.html` no Safari → Adicionar à Tela de Início.
- [ ] Ideias futuras: modelo maior (`qwen3.5:9b`) se o computador aguentar; conectar e-mail/agenda;
      iniciar o Jarvis automaticamente com o computador.

## Voz no Windows (10/12)
- `jarvis chat --voice` FUNCIONOU no Windows: ouviu e respondeu em português (Enter para falar, silêncio encerra).
- O modelo pequeno "finge" que troca de voz; a voz só muda por configuração (`jarvis config set speech.voice_id ...`).
- Pedido: voz parecida com o Jarvis dos filmes. Não copiamos voz de ator real; opções: OpenAI TTS `onyx`/`echo`
  (`speech.tts_backend=openai_tts`, chave em OPENAI_API_KEY, pago e na nuvem) ou local `pm_alex`/`pm_santa`.
- `jarvis.html` agora usa por padrão a voz configurada no computador (opção "A configurada no computador").
- Persona no terminal: `jarvis chat --voice --system-prompt "Você é o Jarvis..."`.

## HUD "modo filme" no computador (10/12)
- Pedido: Jarvis igual ao do filme, controlando o computador e mostrando textos e imagens na tela.
- Escolhas do usuário: todas as ações (apps/sites, pesquisa, sistema, arquivos/comandos); **só ações arriscadas
  pedem confirmação** (comandos e escrever arquivos); cérebro local **qwen3.5:9b**.
- Visual (10/12): redesenhado no estilo "bolha de vidro/cromo" (referência Tekuma): fundo cinza claro, linha
  central de textos, bolha 3D em WebGL que ondula com a voz, vira cápsula com a frase falada e moldura com a imagem;
  demais painéis em cartões de vidro fosco.
- Arquivos: `hud/jarvis_hud.py` (servidor FastAPI em 127.0.0.1:8765, usa o Python do OpenJarvis e o Ollama com
  ferramentas) e `hud/hud.html` (tela cheia: esfera, relógio, medidores ao vivo, painéis com imagens/listas/clima,
  janela de autorização). Atalhos: `jarvis-hud.ps1` (Windows, abre no Edge em tela cheia) e `jarvis-hud.sh`.
- Palavra de ativação "Jarvis"; por 10 s após a resposta dá para continuar sem repetir o nome.
- Fontes sem chave: pesquisa You.com (OpenJarvis), Wikipédia (imagem + resumo), Open-Meteo (clima).
- Teste no contêiner: "como está o meu computador?" → chamou status_do_sistema e respondeu (~90 s na CPU da nuvem).
  O 9b às vezes dizia que "executou" sem chamar a ferramenta; agora o servidor cobra a chamada uma vez.
- Plugin "Website Design" instalado a pedido (10/12). "taste skill", "web design guidelines", "image2code" não
  existem no catálogo; "awesome design" corresponde ao plugin designs-drift. Playwright já vem na nuvem.

## Velocidade (10/12)
- No notebook do usuário (sem GPU) as respostas demoravam. Melhorias: instruções fixas primeiro e hora no fim (o
  Ollama reaproveita o que já leu), modelo pré-carregado e mantido 60 min, resposta em fluxo (a 1ª frase já é
  falada), e o modelo só usa ferramentas quando precisa. Teste com qwen3.5:4b na nuvem: 21 s → 7 s.
- Recomendado no notebook (15,8 GB): qwen3.5:4b. O 9b fica pesado.

## Nuvem opcional (10/12)
- Mesmo com o 4b e a rota rápida, o notebook (sem GPU) levou ~1 min em pedidos com ferramentas e errava a audição.
- Recomendado e implementado como opção: cérebro **Groq** (GROQ_API_KEY no ambiente do usuário; também aceita
  OpenAI com JARVIS_CEREBRO=openai) e audição pelo **reconhecimento do Edge** (botão "Audição" alterna p/ Whisper).
- Testado com servidor falso no formato OpenAI: chamada de ferramenta + resposta em fluxo OK.

## ✅ Funcionando no Windows (10/12)
- Com Groq (via `configurar-nuvem.ps1`), audição e voz do Edge e o HUD de bolha: o usuário confirmou
  "ESTÁ FLUIDO, perfeito". Para abrir nas próximas vezes: `powershell -ExecutionPolicy Bypass -File .\jarvis-hud.ps1`.
- A chave da Groq apareceu no chat (sessão compartilhada); o usuário optou por mantê-la. Se surgir erro de limite
  ou uso estranho, revogar em console.groq.com e rodar `configurar-nuvem.ps1` com uma nova.
- Próximas ideias: levar o visual de bolha + Groq para o iPhone; iniciar o Jarvis junto com o Windows.

## HUD v2: mais funções e mais dinâmico (10/12)
- Pedido: painéis/imagens não apareciam; texto ilegível sobre o cromo; mais funções e interface toda dinâmica.
- Causa dos painéis: o modelo respondia em texto sem chamar a ferramenta. Agora um **pré-roteador** no servidor
  executa direto os pedidos claros (mostrar/quem foi, clima, status, volume, música, print, timer, tela, cotações,
  notícias, mapa, horas) e o modelo só narra. Erro "tool_use_failed" da Groq: tenta de novo, depois sem ferramentas.
- Legibilidade: com texto dentro, a face da bolha vira vidro fosco claro e o cromo fica só na borda.
- Novas ferramentas: controlar_pc, desligar_pc (autorização), ver_tela (visão), memoria, notas, lembrete, timer,
  cancelar_avisos, noticias (Bing/Google com imagens), cotacoes (AwesomeAPI + gráfico 30 dias), resumir_pagina, mostrar_mapa.
- Dinamismo: bolha vira destaque (ícone, números, gráfico, contagem, relógio), mapa e imagem; fala do usuário escrita
  ao vivo; palavras acendem conforme a voz fala; linha do tempo das ações; sons sutis; partículas e ondas; números
  e paralaxe animados; chips de timers/lembretes no topo com alarme falado.
- Testado no contêiner com nuvem falsa + Playwright (sem erros). Não testável aqui: internet real (Wikipédia,
  notícias, cotações, mapas), captura de tela e volume/brilho do Windows.

## Desempenho e autoajuste (10/12)
- Usuário viu 100% de CPU. Causas achadas: animações CSS infinitas (fundo e ponto pulsando) faziam o navegador
  recompor a tela inteira 60x/s (~75% de um núcleo só nisso); a bolha era desenhada na tela inteira; layout
  recalculado a cada quadro; servidor listava todos os processos a cada 2 s e carregava Whisper/Kokoro sem uso.
- Correções: bolha desenhada só na sua área; quadros reduzidos quando parada; movimentos do fundo no laço da bolha;
  estilos só mudam quando o valor muda; status leve; Whisper/Kokoro só carregam se usados (modo nuvem).
- **Autoajuste a cada segundo**: mede tempo de quadro, quadros atrasados e CPU do PC, e muda entre 5 níveis
  (mínima → máxima: resolução, quadros/s, partículas, passos do raymarching, vidro, fundo). Botão "Qualidade" trava/destrava.
- Medido no contêiner (sem placa de vídeo, tudo em software): navegador parado 180% → 73% de um núcleo no nível leve.
- Microfone simples: aceita variações que o Edge ouve no lugar de "Jarvis" (Jarbas, Jarvas...) e escolhe entre
  4 alternativas a que contém o nome.

## Limitações combinadas
- O iPhone não escuta com a tela bloqueada ("Hey Jarvis" sem abrir o app não é possível na web).
- O computador precisa ficar ligado; a velocidade depende dele (melhor com Mac M-series ou GPU NVIDIA).
- O vídeo de referência do Instagram não pôde ser aberto (site bloqueado na nuvem).

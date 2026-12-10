# Instala o OpenJarvis com voz em português (PT-BR) no Windows
# e prepara o acesso pelo celular via Tailscale.
# Uso (PowerShell):  powershell -ExecutionPolicy Bypass -File .\instalar-windows.ps1
$ErrorActionPreference = 'Stop'

function Passo($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Aviso($t) { Write-Host "[aviso] $t" -ForegroundColor Yellow }
function Atualizar-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

$OJ = if ($env:OPENJARVIS_HOME) { $env:OPENJARVIS_HOME } else { Join-Path $env:LOCALAPPDATA 'OpenJarvis' }
$Src = Join-Path $OJ 'src'

# 0. Ferramentas de compilação C++ da Microsoft (o OpenJarvis exige para a parte em Rust)
Passo "Verificando as ferramentas de compilação C++ (Build Tools)"
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$temVC = $false
if (Test-Path $vswhere) {
    $temVC = [bool](& $vswhere -products * -latest -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
}
if ($temVC) {
    Write-Host "Build Tools já instalado"
} else {
    Write-Host "Instalando o Build Tools (vários GB, pode levar de 15 a 40 minutos; aceite o pedido de administrador)"
    winget install --id Microsoft.VisualStudio.2022.BuildTools --override "--wait --quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended" --accept-source-agreements --accept-package-agreements
}

# 0b. Ollama antes do instalador oficial: o instalador oficial roda o OllamaSetup com
#     Start-Process -Wait, que fica preso porque o setup abre o app do Ollama e ele
#     não fecha. Instalando antes, o instalador oficial pula essa etapa.
Atualizar-Path
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Passo "Instalando o Ollama"
    winget install -e --id Ollama.Ollama --accept-source-agreements --accept-package-agreements
    Atualizar-Path
}

# 1. OpenJarvis (instalador oficial: uv, Python, Ollama e o modelo qwen3.5:2b)
#    Roda sempre: se uma tentativa anterior parou no meio, ele continua de onde parou.
Passo "Instalando o OpenJarvis (instalador oficial, alguns minutos)"
Invoke-RestMethod https://open-jarvis.github.io/OpenJarvis/install.ps1 | Invoke-Expression
Atualizar-Path
if (-not (Get-Command jarvis -ErrorAction SilentlyContinue)) {
    throw "O instalador oficial não terminou. Veja a mensagem acima, corrija e rode este script de novo."
}

# 2. Dependências de voz (Whisper para ouvir, Kokoro para falar, microfone)
Passo "Instalando as dependências de voz"
Push-Location $Src
uv sync --extra desktop --extra voice --group desktop-native
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "uv sync falhou" }
Pop-Location

# 3. Voz em português do Brasil
Passo "Configurando voz em português"
jarvis config set speech.language pt
jarvis config set speech.model small
jarvis config set speech.tts_backend kokoro
jarvis config set speech.voice_id pf_dora     # ou pm_alex (masculina)

# 4. Modo Jarvis (tela de conversa por voz para o celular)
Passo "Instalando o modo Jarvis"
$pagina = Join-Path $PSScriptRoot 'jarvis.html'
if (Test-Path $pagina) { Copy-Item $pagina (Join-Path $Src 'frontend\public\jarvis.html') -Force; Write-Host "ok" }
else { Aviso "jarvis.html não está na mesma pasta deste script." }

# 4b. Cérebro maior para o HUD (modo filme)
Passo "Baixando o modelo qwen3.5:9b para o HUD (pode demorar)"
ollama pull qwen3.5:9b
if ($LASTEXITCODE -ne 0) { Aviso "Não consegui baixar o qwen3.5:9b agora; o jarvis-hud.ps1 tenta de novo." }

# 5. Node.js 22.22+ e npm 11.19+ (a interface web exige essas versões)
Passo "Verificando Node.js e npm"
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements
    Atualizar-Path
}
if (Get-Command npm -ErrorAction SilentlyContinue) {
    $v = (npm -v).Split('.')
    if ([int]$v[0] -lt 11 -or ([int]$v[0] -eq 11 -and [int]$v[1] -lt 19)) {
        Write-Host "npm $(npm -v) é antigo; atualizando para o npm 11"
        npm install -g npm@11
    }
} else {
    Aviso "Instale o Node.js 22 ou mais novo: https://nodejs.org e rode este script de novo."
}

# 6. Tailscale (para abrir o Jarvis no celular com HTTPS e microfone)
Passo "Verificando o Tailscale"
if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
    winget install -e --id Tailscale.Tailscale --accept-source-agreements --accept-package-agreements
    Atualizar-Path
}
Aviso "Abra o Tailscale (ícone perto do relógio) e faça login, se ainda não fez."

Passo "Pronto!"
Write-Host "  No computador, conversar por voz:   jarvis chat --voice"
Write-Host "  No computador, interface gráfica:   jarvis gui"
Write-Host "  No celular:  powershell -ExecutionPolicy Bypass -File .\jarvis-celular.ps1"
Write-Host "  Diagnóstico:                         jarvis doctor"
Write-Host "(Se 'jarvis' não for encontrado, abra um PowerShell novo.)"

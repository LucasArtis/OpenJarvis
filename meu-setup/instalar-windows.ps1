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

# 1. OpenJarvis (instalador oficial: uv, Python, Ollama e o modelo qwen3.5:2b)
if (Test-Path (Join-Path $Src 'pyproject.toml')) {
    Passo "OpenJarvis já está instalado em $OJ"
} else {
    Passo "Instalando o OpenJarvis (instalador oficial, alguns minutos)"
    Invoke-RestMethod https://open-jarvis.github.io/OpenJarvis/install.ps1 | Invoke-Expression
}
Atualizar-Path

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
    winget install -e --id tailscale.tailscale --accept-source-agreements --accept-package-agreements
    Atualizar-Path
}
Aviso "Abra o Tailscale (ícone perto do relógio) e faça login, se ainda não fez."

Passo "Pronto!"
Write-Host "  No computador, conversar por voz:   jarvis chat --voice"
Write-Host "  No computador, interface gráfica:   jarvis gui"
Write-Host "  No celular:  powershell -ExecutionPolicy Bypass -File .\jarvis-celular.ps1"
Write-Host "  Diagnóstico:                         jarvis doctor"
Write-Host "(Se 'jarvis' não for encontrado, abra um PowerShell novo.)"

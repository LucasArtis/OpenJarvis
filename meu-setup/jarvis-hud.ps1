# Abre o J.A.R.V.I.S. HUD (modo filme) neste computador.
# Uso:  powershell -ExecutionPolicy Bypass -File .\jarvis-hud.ps1   [-Modelo qwen3.5:9b]
param([string]$Modelo = "qwen3.5:4b")
$ErrorActionPreference = "Stop"
$Py = Join-Path $env:LOCALAPPDATA "OpenJarvis\src\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = Join-Path $env:LOCALAPPDATA "OpenJarvis\.venv\Scripts\python.exe" }
if (-not (Test-Path $Py)) { throw "OpenJarvis não encontrado. Rode antes o instalar-windows.ps1" }
$Hud = Join-Path $PSScriptRoot "hud\jarvis_hud.py"
$Url = "http://127.0.0.1:8765"

$tem = (ollama list 2>$null | Where-Object { ($_ -split '\s+')[0] -eq $Modelo })
if ($env:GROQ_API_KEY -or $env:CEREBRAS_API_KEY -or $env:GEMINI_API_KEY) { $tem = $true; Write-Host "Usando o cérebro na nuvem." -ForegroundColor Cyan }
if (-not $tem) { Write-Host "Baixando o cérebro $Modelo (só na primeira vez)..."; ollama pull $Modelo }

$env:PYTHONIOENCODING = "utf-8"
$srv = Start-Process -FilePath $Py -ArgumentList "`"$Hud`"", "--model", $Modelo -PassThru -NoNewWindow
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-RestMethod "$Url/api/health" -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep 1 }
}
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($edge) { Start-Process $edge "--app=$Url --start-fullscreen" } else { Start-Process $Url }
Write-Host ""
Write-Host "  J.A.R.V.I.S. rodando em $Url" -ForegroundColor Cyan
Write-Host "  Clique na tela para iniciar e diga: 'Jarvis, ...'   (F11 sai da tela cheia)"
Write-Host "  Para desligar: feche esta janela ou aperte Ctrl+C."
try { Wait-Process -Id $srv.Id } finally { if (-not $srv.HasExited) { Stop-Process -Id $srv.Id -Force } }

# Configura o cérebro na nuvem do Jarvis (Groq, Cerebras ou Gemini) e já abre o HUD.
# Uso:  powershell -ExecutionPolicy Bypass -File .\configurar-nuvem.ps1 -Chave 'SUA_CHAVE'
#       (sem -Chave, ele pergunta). A chave fica só nas variáveis de ambiente do seu usuário.
param([string]$Chave = "")
$ErrorActionPreference = "Stop"

if (-not $Chave) { $Chave = Read-Host "Cole a chave da API e aperte Enter" }
$Chave = $Chave.Trim().Trim("'").Trim('"')

if     ($Chave -like "gsk_*") { $Var = "GROQ_API_KEY";     $Nome = "Groq";     $Url = "https://api.groq.com/openai/v1/models" }
elseif ($Chave -like "csk-*") { $Var = "CEREBRAS_API_KEY"; $Nome = "Cerebras"; $Url = "https://api.cerebras.ai/v1/models" }
elseif ($Chave -like "AIza*") { $Var = "GEMINI_API_KEY";   $Nome = "Gemini";   $Url = "https://generativelanguage.googleapis.com/v1beta/openai/models" }
else { throw "Não reconheci essa chave (Groq começa com gsk_, Cerebras com csk-, Gemini com AIza)." }

Write-Host "Chave da $Nome reconhecida. Testando..." -ForegroundColor Cyan
try {
  $r = Invoke-RestMethod -Uri $Url -Headers @{ Authorization = "Bearer $Chave" } -TimeoutSec 20
  Write-Host ("  OK: a {0} respondeu com {1} modelos disponíveis." -f $Nome, @($r.data).Count) -ForegroundColor Green
} catch {
  throw "A $Nome recusou a chave ($($_.Exception.Message)). Confira se copiou a chave inteira ou crie outra."
}

# só uma nuvem ativa: limpa as outras para não haver confusão
foreach ($v in "GROQ_API_KEY", "CEREBRAS_API_KEY", "GEMINI_API_KEY") {
  if ($v -ne $Var) { [Environment]::SetEnvironmentVariable($v, $null, "User"); Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
}
[Environment]::SetEnvironmentVariable($Var, $Chave, "User")   # para as próximas vezes
Set-Item "Env:$Var" $Chave                                      # para agora, sem reabrir o PowerShell
Write-Host "  Chave salva em $Var (só no seu usuário do Windows)." -ForegroundColor Green

Write-Host "Atualizando o Jarvis..." -ForegroundColor Cyan
Push-Location $PSScriptRoot
try { git pull --quiet } catch { Write-Host "  (não consegui atualizar agora; seguindo com a versão atual)" }
Pop-Location

& (Join-Path $PSScriptRoot "jarvis-hud.ps1")

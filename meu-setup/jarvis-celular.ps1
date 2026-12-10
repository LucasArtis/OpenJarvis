# Liga o OpenJarvis e libera o acesso pelo celular via Tailscale (HTTPS).
# Uso:  powershell -ExecutionPolicy Bypass -File .\jarvis-celular.ps1
# Deixe a janela aberta; Ctrl+C para parar.
$ErrorActionPreference = 'Stop'

if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
    Write-Host "Tailscale não encontrado. Rode antes: instalar-windows.ps1"; exit 1
}

# Publica a interface (porta 5173) só para os seus aparelhos, com HTTPS.
tailscale serve --bg 5173 | Out-Null
$endereco = ((tailscale status --json | ConvertFrom-Json).Self.DNSName).TrimEnd('.')

Write-Host ""
Write-Host "  Abra no celular (com o Tailscale ligado nele):" -ForegroundColor Green
Write-Host "      https://$endereco/jarvis.html" -ForegroundColor Green
Write-Host "  Na primeira vez, toque em 'Continue without sharing' e permita o microfone."
Write-Host ""

# Sem esta variável a interface recusa o endereço *.ts.net (erro 403).
$env:__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS = '.ts.net'
jarvis gui --no-browser

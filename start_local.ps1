# Локальный запуск приложения после setup_local.ps1.
#   powershell -ExecutionPolicy Bypass -File .\start_local.ps1
# Для доступа с телефона по Wi-Fi:
#   powershell -ExecutionPolicy Bypass -File .\start_local.ps1 -ListenHost 0.0.0.0
# и укажите в .env APP_BASE_URL=http://<IP-компьютера>:8000

param(
    [string]$ListenHost = '127.0.0.1',
    [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Сначала выполните: powershell -ExecutionPolicy Bypass -File .\setup_local.ps1'
}

Write-Host "Открывайте: http://localhost:$Port"
& $python -m uvicorn app.main:app --host $ListenHost --port $Port --reload

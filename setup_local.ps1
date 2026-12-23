# Локальная настройка проекта на Windows без Docker.
# Запуск из корня проекта:
#   powershell -ExecutionPolicy Bypass -File .\setup_local.ps1
#
# Скрипт:
#   1) создаёт .venv на Python 3.11 и ставит зависимости;
#   2) создаёт роль и базу в локальном PostgreSQL (нужен пароль postgres);
#   3) применяет Alembic-миграции (схема + сиды станций).

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Get-DotEnvValue {
    param([string]$Name)
    $line = Get-Content -LiteralPath (Join-Path $PSScriptRoot '.env') |
        Where-Object { $_ -match "^\s*$([regex]::Escape($Name))\s*=" } |
        Select-Object -First 1
    if (-not $line) {
        return $null
    }
    $value = ($line -split '=', 2)[1].Trim()
    return $value.Trim('"').Trim("'")
}

if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env'))) {
    throw 'Файл .env не найден. Скопируйте .env.example в .env и заполните его.'
}

$dbUser = Get-DotEnvValue 'POSTGRES_USER'
$dbPass = Get-DotEnvValue 'POSTGRES_PASSWORD'
$dbName = Get-DotEnvValue 'POSTGRES_DB'
if (-not $dbUser -or -not $dbPass -or -not $dbName) {
    throw 'В .env должны быть заданы POSTGRES_USER, POSTGRES_PASSWORD и POSTGRES_DB.'
}

$venvDir = Join-Path $PSScriptRoot '.venv'
$python = Join-Path $venvDir 'Scripts\python.exe'

# 1. Виртуальное окружение ------------------------------------------------
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'Создаём .venv на Python 3.11...'
    $py311 = 'C:\Users\Huawei\AppData\Local\Programs\Python\Python311\python.exe'
    if (Test-Path -LiteralPath $py311) {
        & $py311 -m venv $venvDir
    } else {
        & py -3.11 -m venv $venvDir
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python)) {
        throw 'Не удалось создать .venv. Проверьте, что установлен Python 3.11 (или 3.12).'
    }
}

# 2. Зависимости ----------------------------------------------------------
$requirements = Join-Path $PSScriptRoot 'requirements.txt'
$stamp = Join-Path $venvDir 'requirements.installed'
$needInstall = $true
if (Test-Path -LiteralPath $stamp) {
    $installedAt = (Get-Item -LiteralPath $stamp).LastWriteTimeUtc
    $requiredAt = (Get-Item -LiteralPath $requirements).LastWriteTimeUtc
    $needInstall = $requiredAt -gt $installedAt
}

if ($needInstall) {
    Write-Host 'Устанавливаем зависимости (это может занять несколько минут)...'
    & $python -m pip install --no-cache-dir --disable-pip-version-check --no-input -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw 'pip install завершился с ошибкой. Проверьте доступ к интернету/PyPI и повторите.'
    }
    Set-Content -LiteralPath $stamp -Value (Get-Date).ToString('o')
} else {
    Write-Host 'Зависимости уже установлены.'
}

# 3. Роль и база PostgreSQL ----------------------------------------------
$psql = $null
$psqlCommand = Get-Command psql -ErrorAction SilentlyContinue
if ($psqlCommand) {
    $psql = $psqlCommand.Source
} else {
    $candidate = Get-ChildItem -LiteralPath 'C:\Program Files\PostgreSQL' -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        ForEach-Object { Join-Path $_.FullName 'bin\psql.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
    if ($candidate) {
        $psql = $candidate
    }
}
if (-not $psql) {
    throw 'Не найден psql.exe. Установите PostgreSQL 15+ или добавьте его bin в PATH.'
}

$previousPassword = $env:PGPASSWORD
$superPassword = $env:PGPASSWORD
if (-not $superPassword) {
    $secure = Read-Host 'Введите пароль пользователя postgres (PostgreSQL 17)' -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $superPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

try {
    $env:PGPASSWORD = $superPassword
    Write-Host "Создаём роль '$dbUser' и базу '$dbName' (если их ещё нет)..."
    $sqlFile = Join-Path $PSScriptRoot 'scripts\init_db.sql'
    & $psql -U postgres -h 127.0.0.1 -d postgres `
        -v ON_ERROR_STOP=1 `
        -v "db_user=$dbUser" `
        -v "db_pass=$dbPass" `
        -v "db_name=$dbName" `
        -f $sqlFile
    if ($LASTEXITCODE -ne 0) {
        throw 'Не удалось создать базу. Проверьте пароль postgres и что служба PostgreSQL запущена.'
    }
} finally {
    if ($null -eq $previousPassword) {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    } else {
        $env:PGPASSWORD = $previousPassword
    }
}

# 4. Миграции -------------------------------------------------------------
Write-Host 'Применяем миграции Alembic...'
& $python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) {
    throw 'Alembic завершился с ошибкой. Проверьте DATABASE_URL в .env и доступность PostgreSQL.'
}

Write-Host ''
Write-Host 'Готово. Теперь запустите:' -ForegroundColor Green
Write-Host '  powershell -ExecutionPolicy Bypass -File .\start_local.ps1'
Write-Host ''
Write-Host 'Админка: http://localhost:8000/admin/login'
Write-Host 'Логин/пароль администратора и преподавателя — в .env.'

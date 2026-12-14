# Копирует профиль Firefox в .\browser_profile
# ВАЖНО: закройте Firefox полностью перед запуском!

param(
    [string]$SourceProfile = ""
)

$ErrorActionPreference = "Stop"
$dest = Join-Path $PSScriptRoot "..\browser_profile" | Resolve-Path -ErrorAction SilentlyContinue
if (-not $dest) {
    $dest = Join-Path (Split-Path $PSScriptRoot -Parent) "browser_profile"
}

$profilesIni = Join-Path $env:APPDATA "Mozilla\Firefox\profiles.ini"
if (-not (Test-Path $profilesIni)) {
    Write-Error "Не найден profiles.ini: $profilesIni"
}

if (-not $SourceProfile) {
    # Берём Default=1 или первый Path=
    $lines = Get-Content $profilesIni
    $defaultPath = $null
    $currentPath = $null
    $isDefault = $false
    foreach ($line in $lines) {
        if ($line -match '^\[Profile') { $currentPath = $null; $isDefault = $false }
        if ($line -match '^Default=1') { $isDefault = $true }
        if ($line -match '^Path=(.+)$') { $currentPath = $Matches[1] }
        if ($isDefault -and $currentPath) { $defaultPath = $currentPath; break }
    }
    if (-not $defaultPath) {
        $defaultPath = ($lines | Where-Object { $_ -match '^Path=' } | Select-Object -First 1) -replace '^Path=', ''
    }
    if ($defaultPath -match '^[A-Za-z]:\\' -or $defaultPath.StartsWith('/')) {
        $SourceProfile = $defaultPath
    } else {
        $SourceProfile = Join-Path (Join-Path $env:APPDATA "Mozilla\Firefox") $defaultPath
    }
}

Write-Host "Источник: $SourceProfile"
Write-Host "Назначение: $dest"

$firefox = Get-Process firefox -ErrorAction SilentlyContinue
if ($firefox) {
    Write-Error "Firefox запущен (PID: $($firefox.Id -join ', ')). Закройте его и повторите."
}

if (Test-Path $dest) {
    Write-Host "Удаляю старый browser_profile..."
    Remove-Item -Recurse -Force $dest
}
New-Item -ItemType Directory -Path $dest | Out-Null
Copy-Item -Path (Join-Path $SourceProfile '*') -Destination $dest -Recurse -Force
Write-Host "Готово. Дальше: ds-chat или ds-run (Google-сессия должна подхватиться)."
Write-Host "Если DeepSeek всё же просит логин — используйте ds-login."

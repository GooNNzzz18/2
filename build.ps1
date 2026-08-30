param(
    [switch]$SkipTests,
    [switch]$SkipOfflineResources,
    [string]$PythonExe = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $PythonExe) {
    $PythonExe = (Get-Command python -ErrorAction Stop).Source
}
if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "Не найден Python: $PythonExe"
}

Push-Location -LiteralPath $ProjectRoot
try {
    if (-not $SkipTests) {
        & $PythonExe -m unittest discover -s tests -v
        if ($LASTEXITCODE -ne 0) { throw 'Самопроверки завершились с ошибкой.' }
    }
    & $PythonExe -m pip install -r requirements-build.txt
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить PyInstaller.' }
    & $PythonExe -m PyInstaller --noconfirm --clean VideoRestorer.spec
    if ($LASTEXITCODE -ne 0) { throw 'Сборка приложения завершилась с ошибкой.' }

    if (-not $SkipOfflineResources) {
        & (Join-Path $ProjectRoot 'prepare_offline_package.ps1') -Destination (Join-Path $ProjectRoot 'dist\VideoRestorer') -PythonExe $PythonExe
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось добавить офлайн-компоненты.' }
    }
    Write-Host "Готовый пакет: $(Join-Path $ProjectRoot 'dist\VideoRestorer')"
}
finally {
    Pop-Location
}


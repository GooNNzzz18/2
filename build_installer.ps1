$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Compiler = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if (-not $Compiler) {
    $DefaultCompiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (Test-Path -LiteralPath $DefaultCompiler) { $Compiler = Get-Item -LiteralPath $DefaultCompiler }
}
if (-not $Compiler) { throw 'Не найден Inno Setup 6. Сначала установите его или используйте готовую папку dist\VideoRestorer.' }
$CompilerPath = if ($Compiler.Source) { $Compiler.Source } else { $Compiler.FullName }
& $CompilerPath (Join-Path $ProjectRoot 'installer\VideoRestorer.iss')
if ($LASTEXITCODE -ne 0) { throw 'Сборка установщика завершилась с ошибкой.' }
Write-Host "Установщик готов: $(Join-Path $ProjectRoot 'installer_output\VideoRestorer-Setup-x64.exe')"


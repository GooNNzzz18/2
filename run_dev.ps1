$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location -LiteralPath $ProjectRoot
try {
    python app.py
}
finally {
    Pop-Location
}



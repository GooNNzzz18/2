@'
 = Get-Process -Name VideoRestorer -ErrorAction SilentlyContinue
if () {  | Stop-Process -Force }
Start-Sleep -Milliseconds 500
 = 'C:\Users\PlanB_User\Documents\ChatGPT\Вопросы личного характера\outputs\video_colorization\VideoRestorer\dist\VideoRestorer'
if (Test-Path -LiteralPath ) { Remove-Item -LiteralPath  -Recurse -Force -ErrorAction SilentlyContinue }
 = Join-Path C:\Users\PlanB_User '.cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\python\\python.exe'
if (-not (Test-Path -LiteralPath )) {  = (Get-Command python -ErrorAction Stop).Source }
Set-Location -LiteralPath 'C:\Users\PlanB_User\Documents\ChatGPT\Вопросы личного характера\outputs\video_colorization\VideoRestorer'
&  -m PyInstaller --noconfirm --clean VideoRestorer.spec
if ( -ne 0) { throw 'PyInstaller failed' }
& (Join-Path C:\Users\PlanB_User\Documents\ChatGPT\Вопросы личного характера 'prepare_offline_package.ps1') -Destination (Join-Path C:\Users\PlanB_User\Documents\ChatGPT\Вопросы личного характера 'dist\VideoRestorer') -PythonExe 
'@


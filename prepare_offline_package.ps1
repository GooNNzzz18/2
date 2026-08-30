param(
    [Parameter(Mandatory=$true)][string]$Destination,
    [string]$PipelineRoot = (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)),
    [string]$WorkModels = (Join-Path $env:LOCALAPPDATA 'Temp\codex_video_colorization'),
    [string]$PythonExe = (Get-Command python -ErrorAction Stop).Source
)

$ErrorActionPreference = 'Stop'
$Target = [System.IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Force -Path $Target | Out-Null
$Runtime = New-Item -ItemType Directory -Force -Path (Join-Path $Target 'runtime')
$Resources = New-Item -ItemType Directory -Force -Path (Join-Path $Target 'resources')
$PipelineTarget = New-Item -ItemType Directory -Force -Path (Join-Path $Resources 'pipeline')
$ModelsTarget = New-Item -ItemType Directory -Force -Path (Join-Path $Resources 'models')

$Scripts = @(
    'gpu_colorize_video.py',
    'colorize_video.py',
    'codeformer_video_gpu.py',
    'analyze_motion.py',
    'generate_music.py',
    'final_speed_gpu_filter.txt',
    'final_speed_video_only_filter.txt'
)
foreach ($Name in $Scripts) {
    $Source = Join-Path $PipelineRoot $Name
    if (Test-Path -LiteralPath $Source) { Copy-Item -LiteralPath $Source -Destination $PipelineTarget -Force }
}
if (Test-Path -LiteralPath (Join-Path $PipelineRoot 'models')) {
    Copy-Item -LiteralPath (Join-Path $PipelineRoot 'models') -Destination $PipelineTarget -Recurse -Force
}

$CudaSource = Join-Path $WorkModels 'cuda_deps'
$ColorSource = Join-Path $WorkModels 'colorization_gpu'
$CodeFormerSource = Join-Path $WorkModels 'CodeFormer'
if (Test-Path -LiteralPath $CudaSource) { Copy-Item -LiteralPath $CudaSource -Destination (Join-Path $Runtime 'cuda_deps') -Recurse -Force }
if (Test-Path -LiteralPath $ColorSource) { Copy-Item -LiteralPath $ColorSource -Destination $ModelsTarget -Recurse -Force }
if (Test-Path -LiteralPath $CodeFormerSource) { Copy-Item -LiteralPath $CodeFormerSource -Destination $ModelsTarget -Recurse -Force }

$PythonRoot = Split-Path -Parent $PythonExe
Copy-Item -LiteralPath $PythonRoot -Destination (Join-Path $Runtime 'python') -Recurse -Force

$Ffmpeg = Get-ChildItem -LiteralPath (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Filter 'ffmpeg.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Ffmpeg) {
    $FfmpegTarget = New-Item -ItemType Directory -Force -Path (Join-Path $Runtime 'ffmpeg')
    Copy-Item -LiteralPath $Ffmpeg.FullName -Destination $FfmpegTarget -Force
    $Ffprobe = Join-Path $Ffmpeg.DirectoryName 'ffprobe.exe'
    if (Test-Path -LiteralPath $Ffprobe) { Copy-Item -LiteralPath $Ffprobe -Destination $FfmpegTarget -Force }
}

Write-Host "Офлайн-компоненты добавлены в $Target"


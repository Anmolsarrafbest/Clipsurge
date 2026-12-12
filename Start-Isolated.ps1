$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:CLIPSURGE_DATA = Join-Path $PSScriptRoot 'data'
$env:CLIPSURGE_PORT = '8421'
$env:HF_HOME = Join-Path $env:CLIPSURGE_DATA 'huggingface'
$env:HF_HUB_CACHE = Join-Path $env:HF_HOME 'hub'
$env:XDG_CACHE_HOME = Join-Path $env:CLIPSURGE_DATA 'cache'
$env:MPLCONFIGDIR = Join-Path $env:CLIPSURGE_DATA 'matplotlib'
$env:TEMP = Join-Path $env:CLIPSURGE_DATA 'temp'
$env:TMP = $env:TEMP
New-Item -Path $env:TEMP -ItemType Directory -Force | Out-Null
& '.\.venv\Scripts\python.exe' -m clipsurge.server
exit $LASTEXITCODE

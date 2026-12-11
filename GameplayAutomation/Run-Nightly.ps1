$ErrorActionPreference = 'Stop'
$install = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $PSScriptRoot 'logs'
New-Item -Path $logs -ItemType Directory -Force | Out-Null
$log = Join-Path $logs ((Get-Date -Format 'yyyy-MM-dd') + '.log')
& (Join-Path $install '.venv\Scripts\python.exe') -u (Join-Path $PSScriptRoot 'run_gameplay.py') *>> $log
exit $LASTEXITCODE

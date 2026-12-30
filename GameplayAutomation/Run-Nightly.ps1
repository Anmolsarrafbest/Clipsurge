param(
    [string] $WorkerRun,
    [switch] $Viewer,
    [switch] $NoCleanup,
    [switch] $LocalOnly
)

$ErrorActionPreference = 'Stop'
$install = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $PSScriptRoot 'logs'
$runs = Join-Path $logs 'runs'
New-Item -Path $runs -ItemType Directory -Force | Out-Null

if ($WorkerRun) {
    $runLog = Join-Path $runs "$WorkerRun.log"
    $dailyLog = Join-Path $logs ($WorkerRun.Substring(0, 10) + '.log')
    $output = [IO.File]::Open($runLog, 'Append', 'Write', 'ReadWrite')
    $writer = [IO.StreamWriter]::new($output, [Text.UTF8Encoding]::new($false))
    $writer.AutoFlush = $true
    function Write-RunLog([string] $Message) {
        $writer.WriteLine($Message)
        if (Test-Path -LiteralPath $dailyLog) {
            # Preserve the encoding of daily logs written by older launchers.
            Add-Content -LiteralPath $dailyLog -Value $Message
        } else {
            Add-Content -LiteralPath $dailyLog -Value $Message -Encoding UTF8
        }
    }

    $exitCode = 1
    try {
        Write-RunLog "[$(Get-Date -Format 'HH:mm:ss')] Starting nightly gameplay automation."
        $python = Join-Path $install '.venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
            throw "Python executable not found: $python"
        }
        $arguments = @('-u', (Join-Path $PSScriptRoot 'run_gameplay.py'))
        $arguments += '--no-cleanup'
        if ($LocalOnly) { $arguments += '--local-only' }
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        $env:PYTHONIOENCODING = 'utf-8'
        # Windows PowerShell can wrap native stderr as error records.
        $ErrorActionPreference = 'Continue'
        $pendingFailed = $false
        if (-not $LocalOnly) {
            $env:CLIPSURGE_QUOTA_MARKER = "$runLog.quota"
            $epScript = Join-Path $PSScriptRoot 'tools\episode_splitter.py'
            $coopScript = Join-Path $PSScriptRoot 'tools\away_out_queue.py'
            Write-RunLog "Sending due reviewed Shorts and ready episodes before new renders."
            & $python -u $coopScript 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
            if ($LASTEXITCODE -ne 0) { $pendingFailed = $true }
            & $python -u $epScript --auto-upload-pending --defer-cleanup 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
            if ($LASTEXITCODE -ne 0) { $pendingFailed = $true }
        }
        & $python @arguments 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
        $exitCode = $LASTEXITCODE
        if ($pendingFailed) { $exitCode = 1 }
        if (-not $LocalOnly) {
            try {
                & $python -u $coopScript --fill-evening-slot 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
                if ($LASTEXITCODE -ne 0) {
                    Write-RunLog "[WARNING] Evening fallback Short check failed (exit code $LASTEXITCODE)."
                }
            } catch {
                Write-RunLog "[WARNING] Co-op Short scheduling failed: $($_.Exception.Message)"
            }
            try {
                Write-RunLog "[$(Get-Date -Format 'HH:mm:ss')] Preparing long-form edits for the next upload window..."
                $epScript = Join-Path $PSScriptRoot 'tools\episode_splitter.py'
                & $python -u $epScript --render-only --defer-cleanup 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
                if ($LASTEXITCODE -ne 0) {
                    Write-RunLog "Long-form worker failed (exit code $LASTEXITCODE)."
                    $exitCode = 1
                }
            } catch {
                Write-RunLog "Long-form worker failed: $($_.Exception.Message)"
                $exitCode = 1
            }
            if (-not $NoCleanup) {
                & $python -u (Join-Path $PSScriptRoot 'run_gameplay.py') --cleanup-only 2>&1 | ForEach-Object { Write-RunLog $_.ToString() }
                if ($LASTEXITCODE -ne 0) { $exitCode = 1 }
            }
        }
    } catch {
        Write-RunLog "Launcher error: $($_.Exception.Message)"
    } finally {
        Write-RunLog "[$(Get-Date -Format 'HH:mm:ss')] Nightly run finished (exit code $exitCode)."
        $writer.Dispose()
    }
    exit $exitCode
}

$shell = (Get-Process -Id $PID).Path
if (-not $Viewer) {
    # Let Task Scheduler release its instance while the independent viewer remains open.
    $viewerArgs = @('-NoProfile', '-File', ('"{0}"' -f $PSCommandPath), '-Viewer')
    if ($LocalOnly) { $viewerArgs += '-LocalOnly' }
    if ($NoCleanup) { $viewerArgs += '-NoCleanup' }
    Start-Process -FilePath $shell -ArgumentList $viewerArgs -WindowStyle Normal
    exit 0
}

$exitCode = 1
try {
    $run = "$(Get-Date -Format 'yyyy-MM-dd-HHmmss')-$([guid]::NewGuid().ToString('N').Substring(0, 8))"
    $runLog = Join-Path $runs "$run.log"
    $startupErrorLog = Join-Path $runs "$run.stderr.log"
    New-Item -Path $runLog -ItemType File | Out-Null
    $workerArgs = @('-NoProfile', '-File', ('"{0}"' -f $PSCommandPath), '-WorkerRun', $run)
    if ($LocalOnly) { $workerArgs += '-LocalOnly' }
    if ($NoCleanup) { $workerArgs += '-NoCleanup' }
    # A separate, hidden console keeps the worker alive if the viewer is closed.
    $worker = Start-Process -FilePath $shell -ArgumentList $workerArgs -WindowStyle Hidden `
        -RedirectStandardError $startupErrorLog -PassThru
    # Keep the process handle open so PowerShell can retrieve ExitCode after exit.
    $null = $worker.Handle
    Write-Host "Live gameplay log: $runLog"
    Write-Host 'Waiting for the background worker to start.'

    $stream = [IO.File]::Open($runLog, 'Open', 'Read', 'ReadWrite')
    $reader = [IO.StreamReader]::new($stream)
    $workerLogged = $false
    $progressLine = $null
    $interactive = -not [Console]::IsOutputRedirected
    try {
        do {
            $finished = $worker.HasExited
            while ($null -ne ($line = $reader.ReadLine())) {
                if (-not $workerLogged) {
                    Write-Host 'You can close this window. The worker will keep running.'
                    $workerLogged = $true
                }
                if ($line -match '^Full video upload: (\d{1,3})%(.*)$') {
                    $percent = [Math]::Min(100, [int]$Matches[1])
                    $detail = $Matches[2]
                    $filled = [int][Math]::Floor($percent / 5)
                    $bar = ('#' * $filled) + ('-' * (20 - $filled))
                    $nextProgress = '  Full upload [{0}] {1,3}%{2}' -f $bar, $percent, $detail
                    if ($interactive) {
                        $width = [Math]::Max($progressLine.Length, $nextProgress.Length)
                        [Console]::Write("`r" + $nextProgress.PadRight($width))
                    }
                    $progressLine = $nextProgress
                    continue
                }

                if ($progressLine) {
                    if ($interactive) { [Console]::WriteLine() }
                    else { Write-Host $progressLine }
                    $progressLine = $null
                }
                if ($line -match '^(Creating Shorts from|Uploading (?:full recording|long-form highlight|Short):|Run totals:)') {
                    Write-Host ''
                }
                if ($line -match '^Short \d+, fight:') { Write-Host "  $line" }
                else { Write-Host $line }
            }
            if (-not $finished) { Start-Sleep -Milliseconds 300 }
        } until ($finished)
    } finally {
        if ($progressLine) {
            if ($interactive) { [Console]::WriteLine() }
            else { Write-Host $progressLine }
        }
        $reader.Dispose()
    }
    if ((Get-Item -LiteralPath $startupErrorLog).Length -gt 0) {
        Get-Content -LiteralPath $startupErrorLog | ForEach-Object {
            Write-Host $_
            Add-Content -LiteralPath $runLog -Value $_ -Encoding UTF8
        }
    }
    $worker.WaitForExit()
    $exitCode = $worker.ExitCode
    if ($null -eq $exitCode) {
        $lastLine = Get-Content -LiteralPath $runLog -Tail 1
        $exitCode = if ($lastLine -match 'Nightly run finished \(exit code (-?\d+)\)') { [int]$Matches[1] } else { 1 }
    }
    if ($exitCode -ne 0) {
        Write-Host "Run finished with items needing attention (exit code $exitCode). See $runLog"
    }
} catch {
    Write-Host "Launcher error: $($_.Exception.Message)"
} finally {
    if (-not [Console]::IsInputRedirected) {
        Write-Host ''
        [void](Read-Host 'Press Enter to close this window')
    }
}
exit $exitCode

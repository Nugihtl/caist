[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('ECMWF', 'BMKG')]
    [string]$Provider,

    [ValidatePattern('^admin_[A-Za-z0-9_-]+$')]
    [string]$AdminId,

    [ValidatePattern('^smoke_[A-Za-z0-9_-]+$')]
    [string]$SmokeId,

    [switch]$Plan
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'CAIST Python environment is missing.'
}

if ($Provider -eq 'BMKG') {
    if (-not $AdminId -or -not $SmokeId) {
        throw 'BMKG requires an administrative audit ID and a passing smoke test ID.'
    }
    foreach ($path in @(
        "data\CAIST_BMKG_API\admin\audits\$AdminId\file_hashes.json",
        "data\processed\bmkg\admin\$AdminId\file_hashes.json",
        "data\CAIST_BMKG_API\weather\runs\$SmokeId\plan\manifest.json"
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $path) -PathType Leaf)) {
            throw "Missing BMKG prerequisite $path"
        }
    }
    $commandArgs = @('-B', 'scripts/collect_bmkg.py', '--collect-weather',
                     '--admin-id', $AdminId, '--smoke-id', $SmokeId)
} else {
    $commandArgs = @('-B', 'scripts/acquire_ecmwf_grid.py', '--live', '--forecast-hours', '74', '--archive')
}

if ($Plan) {
    [pscustomobject]@{Provider=$Provider; Root=$root; Python=$python; Arguments=$commandArgs} | ConvertTo-Json
    return
}

$logDir = Join-Path $root 'logs\forecasts'
[IO.Directory]::CreateDirectory($logDir) | Out-Null
$tag = '{0}_{1}_{2}' -f ([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')), $Provider, $PID
$file = Join-Path $logDir $tag
$lockPath = Join-Path $logDir ('{0}.lock.log' -f $Provider)
$lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate,
                       [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
    $started = [DateTimeOffset]::UtcNow
    $launch = @{
        FilePath = $python
        ArgumentList = $commandArgs
        WorkingDirectory = $root
        RedirectStandardOutput = "$file.out.log"
        RedirectStandardError = "$file.err.log"
        WindowStyle = 'Hidden'
        Wait = $true
        PassThru = $true
    }
    $job = Start-Process @launch
    [pscustomobject]@{
        provider = $Provider
        started_at_utc = $started.ToString('o')
        finished_at_utc = [DateTimeOffset]::UtcNow.ToString('o')
        exit_code = $job.ExitCode
    } | ConvertTo-Json | Set-Content -LiteralPath "$file.status.log" -Encoding UTF8
    exit $job.ExitCode
} finally {
    $lock.Dispose()
}

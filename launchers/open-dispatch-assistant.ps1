$ErrorActionPreference = 'Stop'
$installed = Join-Path $env:USERPROFILE 'Documents\ChatGPT\AI Training DMDsuite'
$source = Join-Path $installed 'dispatch-assistant\app.py'
$data = Join-Path $installed '.dispatch-assistant'
$url = 'http://127.0.0.1:8765'
$keyFile = Join-Path $PSScriptRoot 'state\assistant-browser-key.dpapi'
if (-not (Test-Path -LiteralPath $source)) { throw 'The updated Dispatch Assistant install could not be found.' }

function Test-Unlock([string]$key) {
    if (-not $key) { return $false }
    try {
        $response = Invoke-RestMethod "$url/api/unlock-browser" -Method Post -UseBasicParsing -ContentType 'application/json' -Headers @{'X-Dispatch-Request'='1'} -Body (@{key=$key} | ConvertTo-Json -Compress) -TimeoutSec 3
        return $response.authenticated -eq $true
    } catch { return $false }
}

$key = $null
if (Test-Path -LiteralPath $keyFile) {
    try {
        $secret = Get-Content -LiteralPath $keyFile -Raw | ConvertTo-SecureString
        $key = [System.Net.NetworkCredential]::new('', $secret).Password
    } catch { $key = $null }
}

$python = (Get-Command python -ErrorAction Stop).Source
if (-not (Test-Unlock $key)) {
    $listener = @(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)
    if ($listener.Count) {
        $owners = @($listener.OwningProcess | Sort-Object -Unique)
        if ($owners.Count -ne 1) { throw 'More than one process owns the Dispatch Assistant port.' }
        $owner = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $owners[0])
        if ($owner.Name -ne 'python.exe' -or -not $owner.CommandLine.Contains($source) -or -not $owner.CommandLine.Contains($data)) {
            throw 'Port 8765 belongs to a different service. It was left running.'
        }
        Stop-Process -Id $owners[0]
        Wait-Process -Id $owners[0] -Timeout 5 -ErrorAction SilentlyContinue
    }
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $key = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    New-Item -ItemType Directory -Path (Split-Path -Parent $keyFile) -Force | Out-Null
    ConvertTo-SecureString $key -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -LiteralPath $keyFile -Encoding ASCII
    $env:DISPATCH_ACCESS_KEY = $key
    try {
        $process = Start-Process $python -ArgumentList @('-B', ('"' + $source + '"'), '--data', ('"' + $data + '"'), '--no-browser') -WindowStyle Hidden -PassThru
    } finally { $env:DISPATCH_ACCESS_KEY = $null }
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        if (Test-Unlock $key) { $ready = $true; break }
        if ($process.HasExited) { throw 'Dispatch Assistant exited while starting.' }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) { throw 'The assistant started, but could not unlock the browser.' }
}

$env:DISPATCH_OPEN_URL = $url + '#unlock=' + $key
$env:DISPATCH_OPEN_DATA = $data
Push-Location (Split-Path -Parent $source)
try {
    & $python -B -c "import os; from brave_browser import open_dispatch_window; assert open_dispatch_window(os.environ['DISPATCH_OPEN_URL'], os.environ['DISPATCH_OPEN_DATA'])"
    if ($LASTEXITCODE) { throw 'Could not open Dispatch Assistant in the browser.' }
} finally {
    Pop-Location
    $env:DISPATCH_OPEN_URL = $null
    $env:DISPATCH_OPEN_DATA = $null
}
Write-Output 'Dispatch Assistant is open in an unlocked browser window.'

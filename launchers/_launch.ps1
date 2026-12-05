<#
_launch.ps1 - one launcher for the whole stack: Windows cmdlets only, no
modules, no admin rights, nothing installed.

A double-click on any .bat wrapper in this folder starts that server (if it is
not already listening), waits until the door actually answers, then opens that
page in your browser. "Listening" is never assumed: it is an HTTP request to
the port that came back. Servers keep running after the window closes.

Switches
  -Service dmdsuite|assistant|asstsuite|engine|runner   start one thing
  -All                     start the three dashboards (the suite first)
  -Browser / -NoBrowser    open the page when it answers / do not open it
  -Port N                  use a different port for that one service
  -Folder X                index this project as soon as the suite starts
  -Endpoint U -Model M     point the Assistant Suite at a real local runner
  -WithRunner              also bring up the loopback model runner in -All
  -WithEngine              also bring up the DMD engine, for DMDsuite live checks
  -Stop                    stop what this launcher started (-All stops every one)
  -Restart                 stop, then start
  -Status                  what is listening now, port by port
  -Force                 start even when physical RAM says the machine is tight
#>
param(
    [string]$Service = "",
    [switch]$All, [switch]$Stop, [switch]$Restart, [switch]$Status,
    [switch]$Browser, [switch]$NoBrowser,
    [switch]$Force, [switch]$WithRunner, [switch]$WithEngine,
    [int]$Port = 0, [string]$Folder = "",
    [string]$Endpoint = "", [string]$Model = ""
)

$script:LastLaunch = $false
$ErrorAction = "Stop"
$Root = $PSScriptRoot
if (-not $Root) { $Root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$EngineRoot = $env:DISPATCH_ENGINE
if (-not $EngineRoot) { $EngineRoot = Split-Path -Parent $Root }
$Desktop = Split-Path -Parent $EngineRoot
$AssistantRoot = $env:ASSISTANT_ROOT
if (-not $AssistantRoot) { $AssistantRoot = Join-Path $Desktop "dispatch-assistant" }
$StateDir = Join-Path $Root "state"
$Logs = Join-Path $Root "logs"
foreach ($path in @($StateDir, $Logs)) {
    if (-not (Test-Path -LiteralPath $path)) {
        New-Item -ItemType Directory -Path $path -Force | Out-Null
    }
}

$Python = $null
$found = Get-Command python -ErrorAction SilentlyContinue
if ($found) { $Python = $found.Source }
$Ollama = $null
$found = Get-Command ollama -ErrorAction SilentlyContinue
if ($found) { $Ollama = $found.Source }
if (-not $Ollama) {
    foreach ($candidate in @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
                             "C:\Program Files\Ollama\ollama.exe",
                             "C:\Users\Wcd20\AppData\Local\Programs\Ollama\ollama.exe")) {
        if (Test-Path -LiteralPath $candidate) { $Ollama = $candidate; break }
    }
}

# ------------------------------------------------------------- service table
$Table = @{}
$Table["dmdsuite"] = @{
    Name = "dmdsuite"; Marker = "dmdsuite.dashboard"; Title = "DMDsuite"
    Dir = $EngineRoot; Needs = Join-Path $EngineRoot "dmdsuite\dashboard.py"
    Port = 8100; Path = "/"; Exe = $Python; Kind = "python"
    Note = "the engine's own suite: pillars, checks, live mode against port 8000"
}
$Table["assistant"] = @{
    Name = "assistant"; Marker = "app.py"; Title = "Dispatch Assistant"
    Dir = $AssistantRoot; Needs = Join-Path $AssistantRoot "app.py"
    Port = 8765; Path = "/"; Exe = $Python; Kind = "python"
    Note = "the assistant under test: read-only access, citations, patch review"
}
$Table["asstsuite"] = @{
    Name = "asstsuite"; Marker = "assistant_suite.dashboard"; Title = "Assistant Suite"
    Dir = $EngineRoot; Needs = Join-Path $EngineRoot "assistant_suite\dashboard.py"
    Port = 8120; Path = "/"; Exe = $Python; Kind = "python"
    Note = "68 checks over six pillars plus LIVE HARDWARE MONITORING and usage"
}
$Table["engine"] = @{
    Name = "engine"; Marker = "run.py"; Title = "DMD engine"
    Dir = $EngineRoot; Needs = Join-Path $EngineRoot "run.py"
    Port = 8000; Path = "/api/health"; Exe = $Python; Kind = "python"
    Note = "the product itself; DMDsuite's live checks need it (synthetic runs do not)"
}
$Table["runner"] = @{
    Name = "runner"; Marker = "serve"; Title = "Local model runner"
    Dir = $EngineRoot; Needs = $Ollama; Port = 11434; Path = "/api/tags"
    Exe = $Ollama; Kind = "ollama"
    Note = "loopback Ollama; the Assistant calls it, this suite never does"
}

function Get-Row {
    param([string]$Name)
    if (-not $Table.ContainsKey($Name)) { return $null }
    $row = $Table[$Name]
    if ($Port -gt 0) { $row["Port"] = $Port }
    return $row
}

function Get-Args {
    param($Row)
    $port = [string]$Row["Port"]
    if ($Row["Name"] -eq "dmdsuite") {
        return @("-B", "-m", "dmdsuite.dashboard", $port)
    }
    if ($Row["Name"] -eq "assistant") {
        $data = Join-Path $StateDir "assistant-store"
        return @("-B", "app.py", "--port", $port, "--data", $data)
    }
    if ($Row["Name"] -eq "asstsuite") {
        $built = @("-B", "-m", "assistant_suite.dashboard", "--port", $port)
        if ($Folder) { $built += @("--folder", $Folder) }
        if ($Endpoint) { $built += @("--runner", $Endpoint) }
        if ($Model) { $built += @("--model", $Model) }
        return $built
    }
    if ($Row["Name"] -eq "engine") { return @("-B", "run.py", "first_call") }
    return @("serve")
}

function Get-Url {
    param($Row)
    $url = "http://127.0.0.1:" + [string]$Row["Port"] + $Row["Path"]
    return $url
}

function Test-Door {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 4
        return @{ Live = $true; Code = [int]$response.StatusCode }
    } catch {
        $code = 0
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code -gt 0) { return @{ Live = $true; Code = $code } }
        return @{ Live = $false; Code = 0 }
    }
}

function Get-LogPaths {
    param($Row)
    $safe = $Row["Name"]
    $out = Join-Path $Logs ($safe + ".log")
    $err = Join-Path $Logs ($safe + ".err.log")
    return @($out, $err)
}

function Get-PidPath {
    param($Row)
    return Join-Path $StateDir ($Row["Name"] + ".pid")
}

function Get-RecordedPid {
    param($Row)
    $path = Get-PidPath -Row $Row
    if (-not (Test-Path -LiteralPath $path)) { return 0 }
    $text = Get-Content -LiteralPath $path -First 1 -ErrorAction SilentlyContinue
    if (-not $text) { return 0 }
    $text = [string]$text
    if ($text -notmatch '^[0-9]+$') { return 0 }
    return [int]$text
}

function Guard-Warning {
    param([switch]$Force)
    if ($Force) { return "" }
    $os = Get-WMIObject -Class Win32_OperatingSystem -ErrorAction SilentlyContinue
    $box = Get-WMIObject -Class Win32_ComputerSystem -ErrorAction SilentlyContinue
    if (-not $os -or -not $box) { return "" }
    $free = [double]$os.FreePhysicalMemory * 1024
    $total = [double]$box.TotalPhysicalMemory
    if ($total -le 0) { return "" }
    $fraction = $free / $total
    if ($fraction -ge 0.05) { return "" }
    $percent = [math]::Round($fraction * 100, 1)
    $freeGb = [math]::Round($free / 1GB, 1)
    $warning = "Only " + $percent + "% of physical RAM is free (" + $freeGb +
        " GB): starting another server now risks paging the machine. Start it " +
        "after something else closes, or pass -Force if you accept the risk."
    return $warning
}

function Launch-One {
    param($Row, [switch]$QuietBrowser)
    $url = Get-Url -Row $Row
    $answer = Test-Door -Url $url
    if ($answer["Live"]) {
        Write-Output ($Row["Title"] + ": already running at " + $url +
                      " (HTTP " + $answer["Code"] + ") - not started a second time.")
        if (-not $QuietBrowser) { Open-Browser -Url $url }
        $script:LastLaunch = $true
        return
    }
    if (-not $Row["Exe"]) {
        Write-Output ($Row["Title"] + ": cannot start - " + $Row["Name"] +
                      " was not found on this machine.")
        $script:LastLaunch = $false
        return
    }
    if ($Row["Kind"] -ne "ollama" -and -not (Test-Path -LiteralPath $Row["Needs"])) {
        Write-Output ($Row["Title"] + ": cannot start - no " +
                      (Split-Path -Leaf $Row["Needs"]) + " in " + $Row["Dir"] +
                      ". Set DISPATCH_ENGINE or ASSISTANT_ROOT to the right folder.")
        $script:LastLaunch = $false
        return
    }
    $warning = Guard-Warning -Force:$Force
    if ($warning) {
        Write-Output $warning
        Write-Output "(-Force starts it anyway.)"
        $script:LastLaunch = $false
        return
    }
    $paths = Get-LogPaths -Row $Row
    $out = $paths[0]
    $err = $paths[1]
$built = Get-Args -Row $Row
    if ($Row["Name"] -eq "engine") { $env:PORT = [string]$Row["Port"] }
    $process = Start-Process -FilePath $Row["Exe"] -ArgumentList $built `
        -WorkingDirectory $Row["Dir"] -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    if (-not $process) {
        Write-Output ($Row["Title"] + ": the start command was refused by Windows.")
        $script:LastLaunch = $false
        return
    }
    Set-Content -LiteralPath (Get-PidPath -Row $Row) -Value ([string]$process.Id)
    $limit = 8.0
    if ($Row["Name"] -eq "asstsuite") { $limit = 16.0 }
    if ($Row["Name"] -eq "runner") { $limit = 20.0 }
    if ($Row["Name"] -eq "engine") { $limit = 12.0 }
    $waited = 0.0
    while ($waited -lt $limit) {
        $answer = Test-Door -Url $url
        if ($answer["Live"]) {
            Write-Output ($Row["Title"] + ": started (pid " + $process.Id +
                          ") and the door answered HTTP " + $answer["Code"] + " at " +
                          $url + " after " + [math]::Round($waited, 1) + "s.")
            if (-not $QuietBrowser) { Open-Browser -Url $url }
            $script:LastLaunch = $true
            return
        }
        Start-Sleep -Milliseconds 400
        $waited += 0.4
    }
    Write-Output ($Row["Title"] + ": started (pid " + $process.Id + ") but nothing " +
                  "answered at " + $url + " within " + $limit + "s. Last log lines:")
    foreach ($path in @($err, $out)) {
        if (Test-Path -LiteralPath $path) {
            foreach ($line in (Get-Content -LiteralPath $path -Tail 4 -ErrorAction SilentlyContinue)) {
                Write-Output ("   " + [string]$line)
            }
        }
    }
    $script:LastLaunch = $false
    return
}

function Open-Browser {
    param([string]$Url)
    $first = Start-Process -FilePath "explorer.exe" -ArgumentList $Url `
        -WindowStyle Hidden -PassThru -ErrorAction SilentlyContinue
    if ($first) {
        Write-Output ("Opened " + $Url + " in your default browser.")
        return $true
    }
    $second = Start-Process -FilePath "cmd.exe" -ArgumentList @("/c", "start", $Url) `
        -WindowStyle Hidden -PassThru -ErrorAction SilentlyContinue
    if ($second) {
        Write-Output ("Opened " + $Url + " in your default browser.")
        return $true
    }
    Write-Output ("No browser window could be opened: go to " + $Url + " yourself.")
    return $false
}

function Get-CommandLine {
    param([int]$ProcessId)
    $row = Get-WMIObject -Class Win32_Process -Filter ("ProcessId=" + $ProcessId) -ErrorAction SilentlyContinue
    if (-not $row) { return "" }
    if (-not $row.CommandLine) { return "" }
    return [string]$row.CommandLine
}

function Halt-One {
    param($Row)
    $url = Get-Url -Row $Row
    $recorded = Get-RecordedPid -Row $Row
    $door = Test-Door -Url $url
    if ($recorded -le 0) {
        $answer = "no"
        if ($door["Live"]) { $answer = "yes" }
        Write-Output ($Row["Title"] + ": this launcher did not start it, so nothing is " +
                      "stopped here. Something else answers at " + $url + ": " + $answer + ".")
        return
    }
    $alive = Get-Process -Id $recorded -ErrorAction SilentlyContinue
    if ($alive) {
        $line = Get-CommandLine -ProcessId $recorded
        $marker = $Row["Marker"]
        if (-not $line -or $line -notmatch [regex]::Escape($marker)) {
            Write-Output ($Row["Title"] + ": the pid recorded here (" + $recorded +
                          ") is alive but is not " + $Row["Name"] +
                          ", so it was NOT stopped: a number was reused by another " +
                          "program. The stale pid file was dropped.")
            Remove-Item -LiteralPath (Get-PidPath -Row $Row) -Force -ErrorAction SilentlyContinue
            return
        }
        Start-Process -FilePath "taskkill.exe" -ArgumentList @("/PID", "$recorded", "/T", "/F") -WindowStyle Hidden -Wait
        Write-Output ($Row["Title"] + ": stopped pid " + $recorded + " and its children.")
    } else {
        Write-Output ($Row["Title"] + ": the recorded pid " + $recorded + " was already gone.")
    }
    Remove-Item -LiteralPath (Get-PidPath -Row $Row) -Force -ErrorAction SilentlyContinue
    $waited = 0.0
    while ($waited -lt 5.0) {
        if (-not (Test-Door -Url $url)["Live"]) { break }
        Start-Sleep -Milliseconds 400
        $waited += 0.4
    }
    if ((Test-Door -Url $url)["Live"]) {
        Write-Output ($Row["Title"] + ": something still answers at " + $url +
                      " - it was started by another process, so it was left running.")
    } else {
        Write-Output ($Row["Title"] + ": nothing answers at " + $url + " now.")
    }
}

function Show-Status {
    $names = @("dmdsuite", "assistant", "asstsuite", "engine", "runner")
    Write-Output ("Launcher:  " + $Root)
    Write-Output ("Engine:    " + $EngineRoot)
    Write-Output ("Assistant: " + $AssistantRoot)
    if ($Python) { Write-Output ("python:    " + $Python) } else { Write-Output "python:    not on PATH" }
    if ($Ollama) { Write-Output ("ollama:    " + $Ollama) } else { Write-Output "ollama:    not found (the suite does not need it)" }
    Write-Output ""
    Write-Output ("{0,-22} {1,6}  {2,-30} {3}" -f "service", "port", "door", "who started it")
    foreach ($name in $names) {
        $row = Get-Row -Name $name
        $answer = Test-Door -Url (Get-Url -Row $row)
        $doorState = "down"
        if ($answer["Live"]) { $doorState = "listening (HTTP " + [string]$answer["Code"] + ")" }
        $recorded = Get-RecordedPid -Row $row
        if ($recorded -gt 0) { $owner = "this launcher, pid " + $recorded } else { $owner = "not by this launcher" }
        Write-Output ("{0,-22} {1,6}  {2,-30} {3}" -f $row["Title"], $row["Port"], $doorState, $owner)
    }
    Write-Output ""
    $os = Get-WMIObject -Class Win32_OperatingSystem -ErrorAction SilentlyContinue
    $box = Get-WMIObject -Class Win32_ComputerSystem -ErrorAction SilentlyContinue
    if ($os -and $box) {
        $free = [double]$os.FreePhysicalMemory / 1MB
        $total = [double]$box.TotalPhysicalMemory / 1GB
        $percent = [math]::Round($free / $total * 100, 1)
        Write-Output ("machine: " + [math]::Round($free, 1) + " GB free of " +
                      [math]::Round($total, 1) + " GB physical RAM (" + $percent +
                      "% free) - the Assistant Suite strip shows this live.")
    }
    Write-Output ("logs: " + $Logs)
}

# ------------------------------------------------------------------ dispatch
if (-not $Service -and -not $All -and -not $Stop -and -not $Status) {
    Write-Output "What to start: -Service dmdsuite|assistant|asstsuite|engine|runner, or -All, or -Status, or -Stop."
    exit 2
}
if ($Status) {
    Show-Status
    exit 0
}
if ($Stop) {
    if ($All) {
        foreach ($name in @("dmdsuite", "assistant", "asstsuite", "engine", "runner")) {
            Halt-One -Row (Get-Row -Name $name)
        }
        exit 0
    }
    if (-not $Service) {
        Write-Output "Stop needs a name: -Service assistant -Stop, or -Stop -All."
        exit 2
    }
    $row = Get-Row -Name $Service
    if (-not $row) {
        Write-Output ("No such service: " + $Service + ". Try dmdsuite, assistant, asstsuite, engine, runner.")
        exit 1
    }
    Halt-One -Row $row
    exit 0
}
if ($Restart) {
    if ($Service) { Halt-One -Row (Get-Row -Name $Service) }
}
if ($All) {
    $names = @("asstsuite", "dmdsuite", "assistant")
    if ($WithRunner) { $names = @("runner") + $names }
    if ($WithEngine) { $names = @("engine") + $names }
    $quiet = -not $Browser
    $up = 0
    foreach ($name in $names) {
        Launch-One -Row (Get-Row -Name $name) -QuietBrowser:$true
        if ($script:LastLaunch) { $up++ }
    }
    Write-Output ""
    Write-Output ("{0} of {1} services answer. Open these:" -f $up, $names.Count)
    Write-Output "  Assistant Suite   http://127.0.0.1:8120/   checks + live hardware strip"
    Write-Output "  DMDsuite          http://127.0.0.1:8100/"
    Write-Output "  Assistant         http://127.0.0.1:8765/"
    if (-not $quiet) { Open-Browser -Url "http://127.0.0.1:8120/" }
    exit 0
}
if (-not $Service) {
    Write-Output "Say what to start: -Service dmdsuite|assistant|asstsuite|engine|runner, or -All."
    exit 2
}
$row = Get-Row -Name $Service
if (-not $row) {
    Write-Output ("No such service: " + $Service + ". Try dmdsuite, assistant, asstsuite, engine, runner.")
    exit 1
}
$quietBrowser = $true
if ($Browser -and -not $NoBrowser) { $quietBrowser = $false }
Launch-One -Row $row -QuietBrowser:$quietBrowser
if ($script:LastLaunch) { exit 0 }
exit 1







<#
Install test of the Windows x64 MSI preview on a clean runner
(lot L7-d; decisions D-6, I-24: a release gate).

  install-test-windows.ps1 -Msi <installer.msi> [-Port 8765]

1. installs the MSI per user, silently (msiexec /i /qn ALLUSERS=2
   MSIINSTALLPERUSER=1, verbose log): no elevation, into
   %LOCALAPPDATA%\Programs, and checks the installed files;
2. with a PATH where no Python resolves: `Silene.exe --selfcheck`
   (`silene selfcheck` run by the bundle's own interpreter), then a
   headless launch (SILENE_DESKTOP_HEADLESS=1: no window, no dialog);
3. the assistant answers on loopback (same probe as probe.sh --desktop,
   curl.exe): the sign-in's session cookie is HttpOnly, SameSite=Strict
   and not Secure (decision I-28);
4. stops the app;
5. `Silene.exe --webview-check`: the real window (WebView2) follows the
   one-time link to the setup wizard's form (I-28); a window that cannot
   open fails the test;
6. uninstalls (msiexec /x); the user data in %APPDATA%\Silene stay, as
   with every uninstall;
7. installs again, launches headless on the kept data, and erases them
   from Silene (lot L6-g, decision I-38): a wrong confirmation word is
   refused, "ERASE" stops the server, deletes %APPDATA%\Silene and the
   app exits 0; the last uninstall leaves nothing behind.

Logs (msiexec, launcher.log) go to $env:INSTALL_TEST_LOGS.
#>
param(
    [Parameter(Mandatory = $true)][string] $Msi,
    [int] $Port = 8765,
    [int] $TimeoutSeconds = 180
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$logs = if ($env:INSTALL_TEST_LOGS) { $env:INSTALL_TEST_LOGS } else { Join-Path $env:RUNNER_TEMP 'install-test' }
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$data = Join-Path $env:APPDATA 'Silene'
$launcherLog = Join-Path $data 'logs\launcher.log'
$keyFile = Join-Path $data 'data\bootstrap_admin.key'
$programs = Join-Path $env:LOCALAPPDATA 'Programs'
$Msi = (Resolve-Path $Msi).Path
$app = $null

function Fail([string] $message) {
    # Straight to the console: Write-Output inside a function that returns
    # a value would be swallowed into that value.
    [Console]::Out.WriteLine("::error title=Windows install test::$message")
    throw $message
}

# Start a process and wait at most $Seconds; returns its exit code.
function Invoke-Bounded([string] $File, [string[]] $Arguments, [int] $Seconds) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -NoNewWindow
    $null = $process.Handle  # without it, ExitCode stays empty once the process is gone
    if (-not $process.WaitForExit($Seconds * 1000)) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        Fail "$File $Arguments did not finish within $Seconds s"
    }
    return $process.ExitCode
}

function Install-Msi([string] $LogName) {
    $code = Invoke-Bounded -File 'msiexec.exe' -Seconds 600 -Arguments @(
        '/i', "`"$Msi`"", '/qn', 'ALLUSERS=2', 'MSIINSTALLPERUSER=1',
        '/l*v', "`"$(Join-Path $logs $LogName)`"")
    if ($code -ne 0) { Fail "msiexec /i exited with $code (log: $LogName)" }
}

function Uninstall-Msi([string] $LogName) {
    $code = Invoke-Bounded -File 'msiexec.exe' -Seconds 600 -Arguments @(
        '/x', "`"$Msi`"", '/qn', '/l*v', "`"$(Join-Path $logs $LogName)`"")
    if ($code -ne 0) { Fail "msiexec /x exited with $code (log: $LogName)" }
}

# Launch headless and wait for the sign-in page; returns the process.
function Start-Headless([string] $Exe) {
    $env:SILENE_DESKTOP_HEADLESS = '1'
    $process = Start-Process -FilePath $Exe -ArgumentList @('--port', "$Port") -PassThru
    $null = $process.Handle
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $status = '000'
    while ((Get-Date) -lt $deadline) {
        if ($process.HasExited) { Fail "the app exited with $($process.ExitCode) before answering" }
        $status = Get-Status @("http://127.0.0.1:$Port/admin/login")
        if ($status -eq '200') { return $process }
        Start-Sleep -Seconds 1
    }
    Fail "the sign-in page did not answer 200 within $TimeoutSeconds s (last: $status)"
}

# POST /admin/v1/retirement/erase; the key goes through a temporary header
# file outside the uploaded logs, never on a command line.
function Request-Erase([string] $Word) {
    $header = [IO.Path]::GetTempFileName()
    $body = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($header, "x-api-key: $((Get-Content $keyFile -Raw).Trim())")
    [IO.File]::WriteAllText($body, "{`"confirm`": `"$Word`"}")
    try {
        return Get-Status @('-X', 'POST', '-H', "@$header", '-H', 'content-type: application/json',
            '--data-binary', "@$body", "http://127.0.0.1:$Port/admin/v1/retirement/erase")
    } finally {
        Remove-Item -Force $header, $body
    }
}

function Get-Status([string[]] $CurlArguments) {
    $status = & curl.exe -sS -o (Join-Path $work 'body') -w '%{http_code}' @CurlArguments 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $status) { return '000' }
    return "$status"
}

try {
    $os = [Environment]::OSVersion.VersionString
    Write-Output "Runner: $os, $env:PROCESSOR_ARCHITECTURE"
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { Fail "the runner is $env:PROCESSOR_ARCHITECTURE, not x64" }
    if (Test-Path $data) { Fail "$data exists: not a clean runner" }
    if (Get-ChildItem $programs -Recurse -Filter 'Silene.exe' -ErrorAction SilentlyContinue) {
        Fail "Silene is already installed under $programs"
    }

    Write-Output '== Install (msiexec /i, per user, silent)'
    Install-Msi 'msiexec-install.log'

    $installed = @(Get-ChildItem $programs -Recurse -Filter 'Silene.exe' -ErrorAction SilentlyContinue)
    if ($installed.Count -ne 1) { Fail "expected one Silene.exe under $programs, found $($installed.Count)" }
    $exe = $installed[0].FullName
    $root = $installed[0].DirectoryName
    Write-Output "Installed per user: $exe"
    foreach ($machineRoot in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($machineRoot -and (Get-ChildItem $machineRoot -Recurse -Depth 3 -Filter 'Silene.exe' -ErrorAction SilentlyContinue)) {
            Fail "Silene.exe found under ${machineRoot}: not a per-user install"
        }
    }
    foreach ($relative in @('app\silene\__main__.py', 'app\app\desktop.py', 'app\app\main.py', 'app\app\admin_ui\templates')) {
        if (-not (Test-Path (Join-Path $root $relative))) { Fail "not installed: $relative" }
    }
    if (-not (Get-ChildItem $root -Filter 'python3*.dll')) { Fail "no bundled Python runtime in $root" }

    Write-Output '== No Python on the PATH'
    $env:Path = (($env:Path -split ';') | Where-Object {
            $_ -and
            ($_ -notmatch '(?i)python|hostedtoolcache|WindowsApps') -and
            -not (Test-Path (Join-Path $_ 'python.exe')) -and
            -not (Test-Path (Join-Path $_ 'python3.exe')) -and
            -not (Test-Path (Join-Path $_ 'py.exe'))
        }) -join ';'
    foreach ($variable in @('PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP')) {
        Remove-Item "Env:$variable" -ErrorAction SilentlyContinue
    }
    foreach ($name in @('python', 'python3', 'py', 'pip')) {
        $found = Get-Command $name -ErrorAction SilentlyContinue
        if ($found) { Fail "$name resolves on the PATH: $($found.Source)" }
    }

    Write-Output '== Selfcheck (silene selfcheck, bundled interpreter)'
    $code = Invoke-Bounded -File $exe -Arguments @('--selfcheck') -Seconds 180
    if (Test-Path $launcherLog) { Get-Content $launcherLog }
    if ($code -ne 0) { Fail "Silene.exe --selfcheck exited with $code" }
    $report = Get-Content $launcherLog -Raw
    if ($report -notmatch '"ok": true') { Fail 'selfcheck report not ok' }
    if ($report -notmatch '"fts5": true') { Fail "FTS5 missing in the bundle's SQLite" }

    Write-Output "== Headless launch on 127.0.0.1:$Port"
    $env:SILENE_DESKTOP_HEADLESS = '1'
    $app = Start-Process -FilePath $exe -ArgumentList @('--port', "$Port") -PassThru
    $null = $app.Handle

    $work = Join-Path $logs 'probe'
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $base = "http://127.0.0.1:$Port"
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $status = '000'
    while ((Get-Date) -lt $deadline) {
        if ($app.HasExited) { Fail "the app exited with $($app.ExitCode) before answering" }
        $status = Get-Status @("$base/admin/login")
        if ($status -eq '200') { break }
        Start-Sleep -Seconds 1
    }
    if ($status -ne '200') { Fail "$base/admin/login did not answer 200 within $TimeoutSeconds s (last: $status)" }
    Write-Output 'probe: sign-in page 200'

    # The key is read from the file, written without a newline to a
    # private file for curl; never printed, never on a command line.
    if (-not (Test-Path $keyFile)) { Fail "no admin key at $keyFile" }
    $form = Join-Path $work 'key'
    [IO.File]::WriteAllText($form, (Get-Content $keyFile -Raw).Trim())
    $jar = Join-Path $work 'jar'
    $headers = Join-Path $work 'headers'
    try {
        $status = Get-Status @('-D', $headers, '-c', $jar, '-b', $jar, '--data-urlencode', "api_key@$form", "$base/admin/login")
    } finally {
        Remove-Item -Force $form
    }
    if ($status -ne '303') { Fail "signing in with the admin key answered $status, not 303" }
    # The attributes only: the cookie's value is a credential, never printed.
    $cookies = @(Get-Content $headers | Where-Object { $_ -match '^set-cookie:\s*silene_admin_session=' })
    if ($cookies.Count -ne 1) { Fail 'the sign-in did not set exactly one session cookie' }
    $attributes = @(($cookies[0] -split ';' | Select-Object -Skip 1) | ForEach-Object { $_.Trim().ToLowerInvariant() })
    if ($attributes -notcontains 'httponly') { Fail 'the session cookie is not HttpOnly' }
    if ($attributes -notcontains 'samesite=strict') { Fail 'the session cookie is not SameSite=Strict' }
    if ($attributes -contains 'secure') { Fail 'the desktop session cookie is Secure on loopback (I-28)' }
    Remove-Item -Force $headers
    Write-Output 'probe: session cookie HttpOnly, SameSite=Strict, not Secure (desktop, loopback)'
    $status = Get-Status @('-b', $jar, "$base/admin/ui/setup")
    $body = Get-Content (Join-Path $work 'body') -Raw
    if ($status -ne '200' -or $body -notmatch 'action="/admin/ui/setup/start"') {
        Fail "the setup wizard answered $status without its form"
    }
    Write-Output 'probe: setup wizard 200'
    $status = Get-Status @("$base/v1/livez")
    if ($status -ne '200') { Fail "/v1/livez answered $status" }
    Write-Output "probe: assistant reachable at $base"
    $keyBefore = (Get-FileHash $keyFile).Hash

    Write-Output '== Stop'
    Stop-Process -Id $app.Id -Force
    if (-not $app.WaitForExit(60000)) { Fail 'the app did not stop within 60 s' }
    $app = $null

    Write-Output '== Webview round trip (--webview-check, WebView2)'
    Remove-Item Env:SILENE_DESKTOP_HEADLESS
    $code = Invoke-Bounded -File $exe -Arguments @('--webview-check', '--port', "$Port") -Seconds 300
    # One JSON line, in launcher.log (the windowed build has no console);
    # it never holds the link.
    $report = Select-String -Path $launcherLog -Pattern 'desktop_webview_check (\{.*\})$' |
        Select-Object -Last 1 | ForEach-Object { $_.Matches[0].Groups[1].Value }
    Write-Output "webview check: $report"
    if ($code -ne 0) { Fail "Silene.exe --webview-check exited with $code`: $report" }
    if (-not $report -or ($report | ConvertFrom-Json).ok -ne $true) { Fail "webview check not ok: $report" }
    if (Select-String -Path $launcherLog -Pattern 'setup-otp/[A-Za-z0-9_-]{16}' -Quiet) {
        Fail 'the one-time link reached launcher.log'
    }

    Write-Output '== Uninstall (msiexec /x): the data stay'
    Uninstall-Msi 'msiexec-uninstall.log'
    if (Test-Path $exe) { Fail "$exe still there after the uninstall" }
    # The data are the user's: an uninstall never deletes them.
    if (-not (Test-Path $keyFile)) { Fail 'the uninstall removed the user data' }

    Write-Output '== Reinstall, then erase the data from Silene (I-38)'
    Install-Msi 'msiexec-reinstall.log'
    if (-not (Test-Path $exe)) { Fail "$exe not installed again" }
    $app = Start-Headless $exe
    if ((Get-FileHash $keyFile).Hash -ne $keyBefore) { Fail 'the reinstall did not reuse the kept data' }
    $status = Request-Erase 'DELETE'
    if ($status -ne '400') { Fail "a wrong confirmation word answered $status, not 400" }
    if (-not (Test-Path $keyFile)) { Fail 'a refused erasure deleted something' }
    $status = Request-Erase 'ERASE'
    if ($status -ne '202') { Fail "the erasure answered $status, not 202" }
    if (-not $app.WaitForExit(120000)) { Fail 'the app did not exit within 120 s of the erasure' }
    if ($app.ExitCode -ne 0) { Fail "the app exited with $($app.ExitCode) after the erasure" }
    $app = $null
    if (Test-Path $data) {
        Get-ChildItem $data -Recurse -Force | ForEach-Object { Write-Output "left: $($_.FullName)" }
        Fail "$data is still there after the erasure"
    }
    Write-Output "erasure: $data deleted, the app exited 0"

    Write-Output '== Uninstall again: nothing left'
    Uninstall-Msi 'msiexec-uninstall-2.log'
    if (Test-Path $exe) { Fail "$exe still there after the second uninstall" }
    if (Test-Path $data) { Fail "$data came back" }
    Write-Output 'Windows install test passed'
} finally {
    if ($app -and -not $app.HasExited) { Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue }
    if (Test-Path $launcherLog) { Copy-Item $launcherLog (Join-Path $logs 'launcher.log') -Force }
}

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'MTA') {
    throw 'Run with Windows PowerShell -Mta.'
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
$references = @(
    [Windows.Automation.AutomationElement].Assembly.Location
    [Windows.Automation.ControlType].Assembly.Location
    [Windows.Rect].Assembly.Location
    [System.Linq.Enumerable].Assembly.Location
)
$clientSources = @(
    (Join-Path $PSScriptRoot 'windows_uia.cs')
    (Join-Path $PSScriptRoot 'windows_uia_no_focus.cs')
)
Add-Type -Path $clientSources -ReferencedAssemblies ($references | Select-Object -Unique)

function Wait-ForMarker([string]$path, [int]$seconds, [string]$onTimeout) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt $seconds) {
        if ([IO.File]::Exists($path)) { return }
        if ([IO.File]::Exists((Join-Path $directory 'registration-failed'))) {
            throw 'foreground-raw-mouse-registration-failed'
        }
        if ($consent.HasExited -or ($null -ne $target -and $target.HasExited)) {
            throw 'a-test-window-closed'
        }
        Start-Sleep -Milliseconds 30
    }
    throw $onTimeout
}

function Start-Owned([string]$exe, [string]$arguments) {
    $start = [Diagnostics.ProcessStartInfo]::new($exe, $arguments)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $directory
    [Diagnostics.Process]::Start($start)
}

$directory = Join-Path ([IO.Path]::GetTempPath()) ('glide-takeover-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$consent = $null
$target = $null
$session = $null
$report = $null
try {
    $framework = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    $compiler = Join-Path $framework 'csc.exe'
    $consentExe = Join-Path $directory 'consent.exe'
    $targetExe = Join-Path $directory 'target.exe'
    & $compiler /nologo /target:winexe "/out:$consentExe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll (Join-Path $PSScriptRoot 'windows_uia_takeover_consent.cs')
    if ($LASTEXITCODE -ne 0) { throw 'consent-compilation-failed' }
    Add-Type -AssemblyName PresentationFramework, PresentationCore
    $fixtureReferences = @(
        '/reference:' + [Windows.Window].Assembly.Location
        '/reference:' + [Windows.Media.Visual].Assembly.Location
        '/reference:' + [Windows.Rect].Assembly.Location
        '/reference:' + [Windows.Automation.ControlType].Assembly.Location
        '/reference:System.Xaml.dll'
    )
    & $compiler /nologo /target:winexe "/out:$targetExe" @fixtureReferences (Join-Path $PSScriptRoot 'windows_uia_wpf_fixture.cs')
    if ($LASTEXITCODE -ne 0) { throw 'target-compilation-failed' }

    $consent = Start-Owned $consentExe ('"' + $directory + '"')
    Wait-ForMarker (Join-Path $directory 'consent') 75 'consent-timed-out'

    $title = 'Glide takeover ' + [Guid]::NewGuid().ToString('N')
    $state = Join-Path $directory 'target.state'
    $target = Start-Owned $targetExe ('"' + $title + '" "' + $state + '"')
    Wait-ForMarker $state 8 'target-readiness-timed-out'

    $age = [TimeSpan]::FromSeconds(30)
    $session = [Glide.NativeUiAutomation.Session]::Open($target, $title, $age, [Glide.NativeUiAutomation.Mode]::QualifiedBackground)
    if ($session.ReadValue('Glide result') -cne 'applied:0') { throw 'unexpected-initial-value' }
    $pending = $session.Locate('Apply sample', [Glide.NativeUiAutomation.Operation]::Invoke)
    [IO.File]::Create((Join-Path $directory 'armed')).Dispose()
    Wait-ForMarker (Join-Path $directory 'takeover') 20 'physical-mouse-movement-timed-out'
    $session.Stop()

    $rejection = $null
    try {
        $session.Invoke($pending)
    } catch {
        $cause = $_.Exception.GetBaseException()
        if ($cause -isnot [Glide.NativeUiAutomation.Rejected]) { throw }
        $rejection = $cause.Code
    }
    if ($rejection -cne 'stopped') { throw 'pending-invoke-was-not-revoked' }

    $verification = [Glide.NativeUiAutomation.Session]::Open($target, $title, $age)
    $lines = [IO.File]::ReadAllLines($state)
    if ($verification.ReadValue('Glide result') -cne 'applied:0' -or
        $lines.Length -ne 2 -or $lines[0] -cne '' -or $lines[1] -cne 'applied:0') {
        throw 'target-state-changed'
    }
    $report = [ordered]@{
        passed = $true
        backend = 'windows-uia'
        attended_consent = $true
        foreground_device_mouse_motion = $true
        pending_invoke_rejected = $rejection
        uia_and_fixture_confirm_no_effect = $true
    }
} finally {
    if ($null -ne $session) { $session.Stop() }
    foreach ($process in @($target, $consent)) {
        if ($null -ne $process) {
            try {
                if (-not $process.HasExited) {
                    $process.Kill()
                    if (-not $process.WaitForExit(5000)) { throw 'fixture-cleanup-timed-out' }
                }
            } finally {
                $process.Dispose()
            }
        }
    }
    [IO.Directory]::Delete($directory, $true)
}

$report | ConvertTo-Json

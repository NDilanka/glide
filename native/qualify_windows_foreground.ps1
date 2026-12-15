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

$directory = Join-Path ([IO.Path]::GetTempPath()) ('glide-foreground-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$target = $null
$session = $null
$report = $null
try {
    $framework = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    $compiler = Join-Path $framework 'csc.exe'
    $exe = Join-Path $directory 'fixture.exe'
    & $compiler /nologo /target:winexe "/out:$exe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll (Join-Path $PSScriptRoot 'windows_uia_fixture.cs')
    if ($LASTEXITCODE -ne 0) { throw 'fixture-compilation-failed' }

    $title = 'Glide foreground approval ' + [Guid]::NewGuid().ToString('N')
    $state = Join-Path $directory 'target.state'
    $start = [Diagnostics.ProcessStartInfo]::new($exe, ('"' + $title + '" "' + $state + '" foreground-value'))
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $directory
    $target = [Diagnostics.Process]::Start($start)

    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (-not [IO.File]::Exists($state + '.consent')) {
        if ($target.HasExited) { throw 'foreground-fixture-closed' }
        if ($clock.Elapsed.TotalSeconds -ge 75) { throw 'foreground-approval-timed-out' }
        Start-Sleep -Milliseconds 30
    }
    Start-Sleep -Milliseconds 950

    $foregroundMode = [Glide.NativeUiAutomation.Mode]::Foreground
    $session = [Glide.NativeUiAutomation.Session]::Open($target, $title, [TimeSpan]::FromSeconds(8), $foregroundMode)
    $write = [Glide.NativeUiAutomation.Operation]::SetValue
    try {
        $null = $session.Locate('Glide result', $write)
        throw 'write-to-readonly-control-was-allowed'
    } catch {
        $cause = $_.Exception.GetBaseException()
        if ($cause -isnot [Glide.NativeUiAutomation.Rejected] -or $cause.Code -cne 'unsupported') {
            throw
        }
    }
    if ($session.ReadValue('Glide input') -cne '') { throw 'unexpected-initial-value' }
    $selection = $session.Locate('Glide input', $write)
    if ($session.SetValue($selection, 'Glide sample 42') -cne 'Glide sample 42' -or
        $session.ReadValue('Glide input') -cne 'Glide sample 42') {
        throw 'uia-value-readback-failed'
    }
    $lines = [IO.File]::ReadAllLines($state)
    if ($lines.Length -ne 2 -or $lines[0] -cne 'Glide sample 42' -or $lines[1] -cne 'applied:0') {
        throw 'fixture-value-readback-failed'
    }
    $report = [ordered]@{
        passed = $true
        backend = 'windows-uia'
        attended_foreground_approval = $true
        exact_foreground_at_dispatch = $true
        readonly_edit_rejected = $true
        set_value_uia_readback = $true
        independent_fixture_readback = $true
    }
} finally {
    if ($null -ne $session) { $session.Stop() }
    if ($null -ne $target) {
        try {
            if (-not $target.HasExited) {
                $target.Kill()
                if (-not $target.WaitForExit(5000)) { throw 'fixture-cleanup-timed-out' }
            }
        } finally {
            $target.Dispose()
        }
    }
    [IO.Directory]::Delete($directory, $true)
}

$report | ConvertTo-Json

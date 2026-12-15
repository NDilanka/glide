param([ValidateSet('Cobalt', 'Quartz')][string]$Item = 'Quartz')

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'MTA') {
    throw 'Run with Windows PowerShell -Mta.'
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase, PresentationFramework, PresentationCore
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

function Assert($condition, [string]$code) {
    if (-not $condition) { throw $code }
}

function Assert-Rejected([string]$code, [scriptblock]$action) {
    try {
        $null = & $action
    } catch {
        $cause = $_.Exception.GetBaseException()
        if (($cause -is [Glide.NativeUiAutomation.Rejected]) -and ($cause.Code -ceq $code)) {
            return
        }
        throw
    }
    throw "Expected refusal $code."
}

function Wait-Until([scriptblock]$condition, [string]$code) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 8) {
        if (& $condition) { return }
        Start-Sleep -Milliseconds 50
    }
    throw $code
}

function Read-State([string]$path) {
    try {
        $sharing = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
        $stream = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $sharing)
    } catch [IO.IOException] {
        return
    }
    try {
        $reader = [IO.StreamReader]::new($stream)
        try {
            while (-not $reader.EndOfStream) { $reader.ReadLine() }
        } finally {
            $reader.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Assert-State($session, [string]$path, [string]$item, [string]$receipt, [string]$step) {
    Wait-Until {
        $lines = @(Read-State $path)
        $lines.Length -eq 2 -and $lines[0] -ceq $item -and $lines[1] -ceq $receipt
    } "${step}-fixture-readback"
    if ($null -ne $session) {
        Wait-Until {
            $session.ReadValue('Selected item') -ceq $item -and
            $session.ReadValue('Confirmation receipt') -ceq $receipt
        } "${step}-uia-readback"
    }
}

function Start-Fixture([string]$exe, [string]$title, [string]$state) {
    $start = [Diagnostics.ProcessStartInfo]::new($exe)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = [IO.Path]::GetDirectoryName($exe)
    $start.Arguments = '"' + $title + '" "' + $state + '"'
    [Diagnostics.Process]::Start($start)
}

function Stop-Fixture($process) {
    if ($null -eq $process) { return }
    try {
        if (-not $process.HasExited) {
            $process.Kill()
            Assert ($process.WaitForExit(5000)) 'fixture-cleanup-timeout'
        }
    } finally {
        $process.Dispose()
    }
}

$requested, $alternate = if ($Item -eq 'Quartz') { 'Quartz', 'Cobalt' } else { 'Cobalt', 'Quartz' }
$directory = Join-Path ([IO.Path]::GetTempPath()) ('glide-uia-workflow-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$target = $null
$other = $null
try {
    $exe = Join-Path $directory 'fixture.exe'
    $compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    $fixtureSource = Join-Path $PSScriptRoot 'windows_uia_wpf_workflow_fixture.cs'
    $fixtureReferences = @(
        '/reference:' + [Windows.Window].Assembly.Location
        '/reference:' + [Windows.Media.Visual].Assembly.Location
        '/reference:' + [Windows.Rect].Assembly.Location
        '/reference:' + [Windows.Automation.ControlType].Assembly.Location
        '/reference:System.Xaml.dll'
    )
    & $compiler /nologo /target:winexe "/out:$exe" @fixtureReferences $fixtureSource
    Assert ($LASTEXITCODE -eq 0 -and [IO.File]::Exists($exe)) 'fixture-compilation-failed'

    $title = 'Glide workflow ' + [Guid]::NewGuid().ToString('N')
    $state = Join-Path $directory 'target.state'
    $otherState = Join-Path $directory 'other.state'
    $before = [Glide.NativeUiAutomation.Native]::DesktopSample()
    $target = Start-Fixture $exe $title $state
    $other = Start-Fixture $exe $title $otherState
    Assert-State $null $state 'None' 'None' 'target-start'
    Assert-State $null $otherState 'None' 'None' 'other-start'

    $mode = [Glide.NativeUiAutomation.Mode]::QualifiedBackground
    $maxAge = [TimeSpan]::FromSeconds(20)
    $invoke = [Glide.NativeUiAutomation.Operation]::Invoke
    $session = [Glide.NativeUiAutomation.Session]::Open($target, $title, $maxAge, $mode)
    $otherSession = [Glide.NativeUiAutomation.Session]::Open($other, $title, $maxAge, $mode)

    $choice = $session.Locate("Choose $alternate", $invoke)
    Assert-Rejected 'wrong-selection' { $otherSession.Invoke($choice) }
    Assert-State $otherSession $otherState 'None' 'None' 'other-after-wrong-selection'
    $session.Invoke($choice)
    Assert-State $session $state $alternate 'None' 'alternate-selected'
    $staleConfirm = $session.Locate('Confirm item', $invoke)

    $session.Invoke($session.Locate("Choose $requested", $invoke))
    Assert-State $session $state $requested 'None' 'requested-selected'
    Assert-Rejected 'stale-control' { $session.Invoke($staleConfirm) }
    Assert-State $session $state $requested 'None' 'after-stale-confirmation'

    $session.Invoke($session.Locate('Confirm item', $invoke))
    $receipt = $requested + ':1'
    Assert-State $session $state $requested $receipt 'requested-confirmed'

    $session.Invoke($session.Locate("Choose $alternate", $invoke))
    Assert-State $session $state $alternate $receipt 'alternate-selected-again'
    $pendingConfirm = $session.Locate('Confirm item', $invoke)
    $session.Stop()
    Assert-Rejected 'stopped' { $session.Invoke($pendingConfirm) }
    $observer = [Glide.NativeUiAutomation.Session]::Open($target, $title, $maxAge)
    Assert-State $observer $state $alternate $receipt 'after-stop'
    Assert-State $otherSession $otherState 'None' 'None' 'other-after-workflow'

    foreach ($fixtureState in @($state, $otherState)) {
        Assert (-not [IO.File]::Exists($fixtureState + '.activated')) 'fixture-window-activated'
    }
    $after = [Glide.NativeUiAutomation.Native]::DesktopSample()
    Assert ($before[0] -eq $after[0]) 'foreground-sample-changed'
    Assert ($before[1] -eq $after[1] -and $before[2] -eq $after[2]) 'cursor-sample-changed'

    $report = [ordered]@{
        passed = $true
        backend = 'windows-uia'
        fixture = 'wpf-item-confirmation'
        windows_version = [Environment]::OSVersion.Version.ToString()
        own_fixture_processes = 2
        requested_item = $requested
        verified_receipt = $receipt
        uia_and_fixture_readback = $true
        same_title_other_process_unchanged = $true
        foreground_samples_equal = $true
        cursor_samples_equal = $true
        fixture_activation_events_absent = $true
        rejections = @('wrong-selection', 'stale-control', 'stopped')
    }
} finally {
    try {
        Stop-Fixture $target
    } finally {
        Stop-Fixture $other
    }
    [IO.Directory]::Delete($directory, $true)
}

$report | ConvertTo-Json -Depth 3

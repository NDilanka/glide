param([switch]$WinForms)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# A separate MTA client thread avoids UI Automation calls on a GUI thread.
# Launch this script with Windows PowerShell -Mta, as documented below.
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

function Assert($condition, [string]$code) {
    if (-not $condition) { throw $code }
}

function Expect-Rejection([string[]]$codes, [scriptblock]$action) {
    try {
        $null = & $action
    } catch {
        $cause = $_.Exception.GetBaseException()
        if (($cause -is [Glide.NativeUiAutomation.Rejected]) -and ($cause.Code -in $codes)) {
            return $cause.Code
        }
        throw
    }
    throw 'Expected a refusal.'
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
        [IO.File]::ReadAllLines($path)
    } catch [IO.IOException] {
        # The fixture publishes via atomic replacement. Retry during a sharing conflict.
    }
}

function Assert-State([string]$path, [string]$value, [string]$result) {
    Wait-Until {
        $lines = @(Read-State $path)
        $lines.Length -eq 2 -and $lines[0] -ceq $value -and $lines[1] -ceq $result
    } 'independent-readback-failed'
}

$directory = Join-Path ([IO.Path]::GetTempPath()) ('glide-uia-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$first = $null
$second = $null
$report = $null
try {
    $exe = Join-Path $directory 'fixture.exe'
    $framework = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    $compiler = Join-Path $framework 'csc.exe'
    if ($WinForms) {
        $sources = Join-Path $PSScriptRoot 'windows_uia_fixture.cs'
        $fixtureReferences = @('/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll')
    } else {
        Add-Type -AssemblyName PresentationFramework, PresentationCore
        $sources = Join-Path $PSScriptRoot 'windows_uia_wpf_fixture.cs'
        $fixtureReferences = @(
            '/reference:' + [Windows.Window].Assembly.Location
            '/reference:' + [Windows.Media.Visual].Assembly.Location
            '/reference:' + [Windows.Rect].Assembly.Location
            '/reference:' + [Windows.Automation.ControlType].Assembly.Location
            '/reference:System.Xaml.dll'
        )
    }
    & $compiler /nologo /target:winexe "/out:$exe" @fixtureReferences $sources
    Assert ($LASTEXITCODE -eq 0 -and [IO.File]::Exists($exe)) 'fixture-compilation-failed'

    $title = 'Glide UIA ' + [Guid]::NewGuid().ToString('N')
    $state = Join-Path $directory 'target.state'
    $otherState = Join-Path $directory 'other.state'
    $start = [Diagnostics.ProcessStartInfo]::new($exe)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $directory
    $start.Arguments = '"' + $title + '" "' + $state + '"'
    $before = [Glide.NativeUiAutomation.Native]::DesktopSample()
    $first = [Diagnostics.Process]::Start($start)
    $start.Arguments = '"' + $title + '" "' + $otherState + '"'
    $second = [Diagnostics.Process]::Start($start)
    Assert-State $state '' 'applied:0'
    Assert-State $otherState '' 'applied:0'

    $backgroundMode = [Glide.NativeUiAutomation.Mode]::QualifiedBackground
    $session = [Glide.NativeUiAutomation.Session]::Open($first, $title, [TimeSpan]::FromSeconds(8), $backgroundMode)
    $other = [Glide.NativeUiAutomation.Session]::Open($second, $title, [TimeSpan]::FromSeconds(8))
    $invoke = [Glide.NativeUiAutomation.Operation]::Invoke
    $write = [Glide.NativeUiAutomation.Operation]::SetValue
    $read = [Glide.NativeUiAutomation.Operation]::ReadValue
    $controls = $session.Discover()
    Assert ('Apply sample' -cin $controls.Name) 'button-not-discovered'
    Assert ('Glide input' -cin $controls.Name) 'edit-not-discovered'
    Assert ('Protected sample' -cnotin $controls.Name) 'protected-edit-discovered'
    $protected = Expect-Rejection 'not-found' { $session.Locate('Protected sample', $read) }
    $ambiguous = Expect-Rejection 'ambiguous-control' { $session.Locate('Ambiguous sample', $invoke) }
    $disabled = Expect-Rejection 'disabled' { $session.Locate('Disabled sample', $invoke) }
    $foregroundRequired = Expect-Rejection 'foreground-approval-required' { $session.Locate('Glide input', $write) }
    $missing = Expect-Rejection 'not-found' { $session.Locate('Missing sample', $invoke) }
    $unqualified = [Glide.NativeUiAutomation.Session]::Open($first, $title, [TimeSpan]::FromSeconds(8))
    $backgroundDenied = Expect-Rejection 'background-provider-unqualified' {
        $unqualified.Invoke($unqualified.Locate('Apply sample', $invoke))
    }
    Assert-State $state '' 'applied:0'

    Assert ($session.ReadValue('Glide input') -ceq '') 'value-readback-failed'

    $button = $session.Locate('Apply sample', $invoke)
    $crossSession = Expect-Rejection 'wrong-selection' { $other.Invoke($button) }
    $rejections = @($protected, $ambiguous, $disabled, $foregroundRequired, $missing, $backgroundDenied, $crossSession)
    $expected = 'applied:0'
    if ($WinForms) {
        $providerDenied = Expect-Rejection 'background-provider-unqualified' { $session.Invoke($button) }
        $rejections += $providerDenied
    } else {
        $session.Invoke($button)
        $expected = 'applied:1'
        Wait-Until { $session.ReadValue('Glide result') -ceq $expected } 'invoke-readback-failed'

        $staleSelection = $session.Locate('Replaceable sample', $invoke)
        $session.Invoke($session.Locate('Replace sample', $invoke))
        Wait-Until { [IO.File]::Exists($state + '.replaced') } 'fixture-did-not-replace-control'
        $stale = Expect-Rejection 'stale-control' { $session.Invoke($staleSelection) }
        $rejections += $stale
    }
    $consumed = Expect-Rejection 'consumed' { $session.Invoke($button) }
    Assert ($session.ReadValue('Glide result') -ceq $expected) 'target-counter-unexpected'
    Assert-State $state '' $expected
    Assert ($other.ReadValue('Glide input') -ceq '') 'other-value-changed'
    Assert ($other.ReadValue('Glide result') -ceq 'applied:0') 'other-counter-changed'
    Assert-State $otherState '' 'applied:0'

    $short = [Glide.NativeUiAutomation.Session]::Open($first, $title, [TimeSpan]::FromMilliseconds(500))
    $old = $short.Locate('Apply sample', $invoke)
    Start-Sleep -Milliseconds 650
    $expired = Expect-Rejection 'expired' { $short.Invoke($old) }

    $pending = $session.Locate('Apply sample', $invoke)
    $session.Stop()
    $stopped = Expect-Rejection 'stopped' { $session.Invoke($pending) }
    Assert-State $state '' $expected
    Assert (-not [IO.File]::Exists($state + '.unexpected')) 'rejected-control-fired'

    if (-not $WinForms) {
        $duplicate = [Glide.NativeUiAutomation.Session]::Open($first, $title, [TimeSpan]::FromSeconds(8), $backgroundMode)
        $duplicate.Invoke($duplicate.Locate('Duplicate window', $invoke))
        Wait-Until { [IO.File]::Exists($state + '.duplicate') } 'fixture-did-not-duplicate-window'
        $duplicateTitle = Expect-Rejection 'ambiguous-window' { $duplicate.Discover() }
        $rejections += $duplicateTitle
    }
    foreach ($fixtureState in @($state, $otherState, ($state + '.duplicate'))) {
        Assert (-not [IO.File]::Exists($fixtureState + '.activated')) 'fixture-window-activated'
    }

    # End only our second fixture and verify that its prior authorization is invalid.
    $second.Kill()
    Assert ($second.WaitForExit(5000)) 'fixture-did-not-exit'
    $exited = Expect-Rejection 'process-stale' { $other.Discover() }
    $after = [Glide.NativeUiAutomation.Native]::DesktopSample()
    Assert ($before[0] -eq $after[0]) 'foreground-sample-changed'
    Assert ($before[1] -eq $after[1] -and $before[2] -eq $after[2]) 'cursor-sample-changed'

    $report = [ordered]@{
        passed = $true
        backend = 'windows-uia'
        fixture = $(if ($WinForms) { 'winforms' } else { 'wpf' })
        windows_version = [Environment]::OSVersion.Version.ToString()
        own_fixture_processes = 2
        read_value_uia = $true
        independent_fixture_readback = $true
        same_title_other_process_unchanged = $true
        foreground_samples_equal = $true
        cursor_samples_equal = $true
        fixture_activation_events_absent = $true
        rejections = $rejections + @($consumed, $expired, $stopped, $exited)
    }
    if ($WinForms) {
        $report['background_invoke_refused_before_dispatch'] = $true
    } else {
        $report['invoke_effect_uia_readback'] = $true
    }
} finally {
    foreach ($process in @($first, $second)) {
        if ($null -ne $process) {
            try {
                if (-not $process.HasExited) {
                    $process.Kill()
                    if (-not $process.WaitForExit(5000)) { throw 'fixture-cleanup-timeout' }
                }
            } finally {
                $process.Dispose()
            }
        }
    }
    [IO.Directory]::Delete($directory, $true)
}

$report | ConvertTo-Json -Depth 3

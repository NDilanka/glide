param(
    [ValidateSet('Cobalt', 'Quartz')][string]$Item = 'Quartz',
    [string]$Supervisor = (Join-Path $PSScriptRoot 'windows_workflow.exe')
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'MTA') {
    throw 'Run with Windows PowerShell -Mta.'
}
$Supervisor = (Resolve-Path -LiteralPath $Supervisor).Path
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase, PresentationFramework, PresentationCore
$references = @(
    [Windows.Automation.AutomationElement].Assembly.Location
    [Windows.Automation.ControlType].Assembly.Location
    [Windows.Rect].Assembly.Location
    [System.Linq.Enumerable].Assembly.Location
)
$sources = @(
    (Join-Path $PSScriptRoot 'windows_uia.cs')
    (Join-Path $PSScriptRoot 'windows_uia_no_focus.cs')
    (Join-Path $PSScriptRoot 'windows_uia_supervisor.cs')
)
Add-Type -Path $sources -ReferencedAssemblies ($references | Select-Object -Unique)

function Read-State([string]$path) {
    $sharing = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    $stream = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $sharing)
    try {
        $reader = [IO.StreamReader]::new($stream)
        try { $reader.ReadToEnd() } finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}

function Wait-For([scriptblock]$test, [string]$reason) {
    $started = [Diagnostics.Stopwatch]::StartNew()
    while ($started.Elapsed.TotalSeconds -lt 5) {
        if (& $test) { return }
        Start-Sleep -Milliseconds 25
    }
    throw $reason
}

function Close-Child($child) {
    if ($null -ne $child) {
        try {
            if (-not $child.HasExited) {
                $child.Kill()
                if (-not $child.WaitForExit(5000)) { throw 'child-cleanup-timeout' }
            }
        } finally { $child.Dispose() }
    }
}

$directory = Join-Path ([IO.Path]::GetTempPath()) ('glide-supervised-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$fixture = $null
$controller = $null
try {
    $exe = Join-Path $directory 'fixture.exe'
    $state = Join-Path $directory 'workflow.state'
    $title = 'Glide qualification ' + [Guid]::NewGuid().ToString('N')
    $compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    $fixtureReferences = @(
        '/reference:' + [Windows.Window].Assembly.Location
        '/reference:' + [Windows.Media.Visual].Assembly.Location
        '/reference:' + [Windows.Rect].Assembly.Location
        '/reference:' + [Windows.Automation.ControlType].Assembly.Location
        '/reference:System.Xaml.dll'
    )
    $fixtureSource = Join-Path $PSScriptRoot 'windows_uia_wpf_workflow_fixture.cs'
    & $compiler /nologo /target:winexe "/out:$exe" @fixtureReferences $fixtureSource
    if ($LASTEXITCODE -ne 0) { throw 'fixture-compilation-failed' }

    $before = [Glide.NativeUiAutomation.Native]::DesktopSample()
    $start = [Diagnostics.ProcessStartInfo]::new($exe, ('"' + $title + '" "' + $state + '"'))
    $start.UseShellExecute = $false
    $fixture = [Diagnostics.Process]::Start($start)
    Wait-For { [IO.File]::Exists($state) } 'fixture-startup-timeout'
    $session = [Glide.NativeUiAutomation.Session]::Open($fixture, $title, [TimeSpan]::FromSeconds(20),
        [Glide.NativeUiAutomation.Mode]::QualifiedBackground)

    $start = [Diagnostics.ProcessStartInfo]::new($Supervisor, ('"' + $state + '" ' + $Item))
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $controller = [Diagnostics.Process]::Start($start)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $dispatches = 0
    $result = $null
    while ($null -eq $result) {
        $read = $controller.StandardOutput.ReadLineAsync()
        $remaining = 60000 - [int]$clock.ElapsedMilliseconds
        if ($remaining -le 0 -or -not $read.Wait([Math]::Min($remaining, 20000))) {
            throw 'controller-timeout'
        }
        $command = $read.Result
        if ($null -eq $command) { throw 'controller-closed-without-result' }
        if ($command.StartsWith('result ')) {
            $result = $command.Substring(7) | ConvertFrom-Json
            break
        }
        switch -Regex -CaseSensitive ($command) {
            '^identity$' { $reply = $session.FixtureIdentity() }
            '^snapshot$' { $reply = @{ identity = $session.FixtureIdentity(); rows = $session.FixtureButtons() } }
            '^desktop$' {
                if ([IO.File]::Exists($state + '.activated')) { throw 'fixture-activated' }
                $desktop = [Glide.NativeUiAutomation.Native]::DesktopSample()
                $reply = @{ identity = $session.FixtureIdentity(); foreground = $desktop[0]; pointer = @($desktop[1], $desktop[2]) }
            }
            '^invoke ([1-9][0-9]{0,8})$' {
                $prior = Read-State $state
                $session.InvokeFixtureButton([long]$Matches[1])
                $dispatches++
                # UIA Invoke can return before WPF processes the click. Rust
                # independently opens this file to check the exact transition.
                Wait-For { (Read-State $state) -cne $prior } 'fixture-effect-timeout'
                $reply = $true
            }
            default { throw 'unknown-controller-command' }
        }
        $controller.StandardInput.WriteLine((ConvertTo-Json -InputObject $reply -Depth 5 -Compress))
        $controller.StandardInput.Flush()
    }
    $controller.StandardInput.Close()
    if (-not $controller.WaitForExit(5000) -or $controller.ExitCode -ne 0) { throw 'controller-failed' }
    $receipt = $Item + ':1'
    if ($result.receipt -cne $receipt -or $result.submitted -ne 3 -or $dispatches -ne 3 -or
        $session.ReadValue('Selected item') -cne $Item -or
        $session.ReadValue('Confirmation receipt') -cne $receipt) { throw 'workflow-mismatch' }
    $after = [Glide.NativeUiAutomation.Native]::DesktopSample()
    if ($before[0] -ne $after[0] -or $before[1] -ne $after[1] -or $before[2] -ne $after[2] -or
        [IO.File]::Exists($state + '.activated')) { throw 'desktop-isolation-check-failed' }
    [ordered]@{
        passed = $true
        backend = 'rust-app-scope-wpf-uia'
        windows_version = [Environment]::OSVersion.Version.ToString()
        receipt = $receipt
        uia_dispatches = $dispatches
        rejections = $result.rejections
        fixture_file_and_uia_readback = $true
        foreground_and_cursor_samples_equal = $true
        fixture_activation_events_absent = $true
    } | ConvertTo-Json -Depth 3
} finally {
    try { Close-Child $controller } finally {
        try { Close-Child $fixture } finally { [IO.Directory]::Delete($directory, $true) }
    }
}

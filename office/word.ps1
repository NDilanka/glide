$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Release-ComObject($value) {
    if ($null -ne $value) {
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($value)
    }
}

function Check-Cancel {
    if (Test-Path -LiteralPath '.\cancel') {
        throw 'Stopped before publishing a Word artifact.'
    }
}

function Check-WordStopped {
    if ([Diagnostics.Process]::GetProcessesByName('WINWORD').Length -ne 0) {
        throw 'Word is already running. Close Word before using the isolated Word action.'
    }
}

Check-WordStopped
Check-Cancel
$workingDirectory = (Get-Location).ProviderPath
$destination = [IO.Path]::Combine($workingDirectory, 'writer.docx')
$source = [IO.Path]::Combine($workingDirectory, 'request.json')
if (Test-Path -LiteralPath $destination) {
    throw 'The output file already exists.'
}
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$json = [IO.File]::ReadAllText($source, $utf8)
$request = ConvertFrom-Json -InputObject $json
if ($null -eq $request -or @($request.PSObject.Properties).Count -ne 1 -or
    $null -eq $request.PSObject.Properties['text'] -or $request.text -isnot [string]) {
    throw 'The Word request must contain exactly one text string.'
}

$word = $null
$documents = $null
$document = $null
$range = $null
$owned = $false
$security = $null
$alerts = $null
try {
    Check-WordStopped
    Check-Cancel
    $started = [DateTime]::UtcNow
    # Word is a single-use COM server. Activation creates its own instance.
    $word = New-Object -ComObject Word.Application
    $processes = [Diagnostics.Process]::GetProcessesByName('WINWORD')
    if ($processes.Length -ne 1 -or $processes[0].StartTime.ToUniversalTime() -lt $started -or
        $word.Visible) {
        throw 'Could not confirm a fresh hidden Word process.'
    }
    $documents = $word.Documents
    if ($documents.Count -ne 0) {
        throw 'The Word instance already has an open document.'
    }
    $owned = $true
    $security = $word.AutomationSecurity
    $alerts = $word.DisplayAlerts
    $word.AutomationSecurity = 3
    $word.DisplayAlerts = 0
    Check-Cancel
    $document = $documents.Add([Type]::Missing, $false, 0, $false)
    $range = $document.Content
    # Keep Word's required final paragraph mark outside the replaced range.
    $range.End = $range.End - 1
    $range.Text = $request.text
    Check-Cancel
    if ($word.Visible -or $documents.Count -ne 1 -or (Test-Path -LiteralPath $destination)) {
        throw 'Word or its output location changed during the action.'
    }
    # 12 is DOCX. The fifth argument disables the recent-files entry.
    $document.SaveAs2($destination, 12, $false, '', $false)
    Check-Cancel
} finally {
    Release-ComObject $range
    if ($null -ne $document) {
        try { $document.Close([ref]0) } catch { Write-Warning 'Could not close the temporary Word document.' }
        Release-ComObject $document
    }
    if ($owned) {
        try {
            if ($null -ne $security) { $word.AutomationSecurity = $security }
            if ($null -ne $alerts) { $word.DisplayAlerts = $alerts }
        } catch { Write-Warning 'Could not restore per-instance settings.' }
        if (-not $word.Visible -and $documents.Count -eq 0) {
            $word.Quit([ref]0)
        }
    }
    Release-ComObject $documents
    Release-ComObject $word
}

if ($owned -and -not $processes[0].WaitForExit(12000)) {
    throw 'The temporary instance is still running. No file published.'
}

# Private worker for word_heading.py. Its working folder contains only fresh seed files.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Release-Object($value) {
    if ($null -ne $value) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($value) }
}

function Get-ComIdentity($value) {
    $pointer = [Runtime.InteropServices.Marshal]::GetIUnknownForObject($value)
    try { $pointer.ToInt64() } finally { [void][Runtime.InteropServices.Marshal]::Release($pointer) }
}

function Check-Cancel {
    if ([IO.File]::Exists((Join-Path $stage 'cancel'))) { throw 'Stopped before publication.' }
}

function Check-Process {
    $instances = @([Diagnostics.Process]::GetProcessesByName('WINWORD'))
    try {
        if ($instances.Count -ne 1 -or $instances[0].Id -ne $wordPid -or
            $instances[0].StartTime.ToUniversalTime().Ticks -ne $wordStarted -or $word.Visible) {
            throw 'Word process identity or visibility changed.'
        }
    } finally { foreach ($instance in $instances) { $instance.Dispose() } }
}

function Open-Seed([string]$path) {
    Check-Cancel
    Check-Process
    if ($documents.Count -ne 0) { throw 'The Word instance has another document.' }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ine $request.source_sha256) {
        throw 'The fresh source file has changed.'
    }
    $missing = [Type]::Missing
    # ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False, Visible=False.
    $doc = $documents.Open($path, $false, $true, $false, $missing, $missing, $false,
        $missing, $missing, $missing, $missing, $false)
    # COM collections can be enumerable. Preserve the returned document RCW.
    return ,$doc
}

function Read-Target {
    Check-Cancel
    Check-Process
    if ($documents.Count -ne 1 -or -not $document.ReadOnly -or
        -not [string]::Equals($document.FullName, $boundPath, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The open document is outside the staged scope.'
    }
    $current = $documents.Item(1)
    $paragraphs = $null
    $first = $null
    $second = $null
    $titleRange = $null
    $bodyRange = $null
    try {
        $id = Get-ComIdentity $document
        if ((Get-ComIdentity $current) -ne $id) { throw 'Word document reference changed.' }
        $paragraphs = $document.Paragraphs
        if ($paragraphs.Count -ne 2) { throw 'Unexpected paragraph count.' }
        $first = $paragraphs.Item(1)
        $second = $paragraphs.Item(2)
        $titleRange = $first.Range
        $bodyRange = $second.Range
        if ($titleRange.Text -cne ($request.title + "`r") -or
            $bodyRange.Text -cne ($request.body + "`r") -or $second.OutlineLevel -ne 10) {
            throw 'The source text or body format changed.'
        }
        [pscustomobject]@{ document = $id; path = $boundPath; process = $wordPid
            generation = $wordStarted; start = $titleRange.Start; end = $titleRange.End
            outline = [int]$first.OutlineLevel }
    } finally {
        Release-Object $bodyRange
        Release-Object $titleRange
        Release-Object $second
        Release-Object $first
        Release-Object $paragraphs
        Release-Object $current
    }
}

function Commit-Heading($permit) {
    if ($permit.used) { return 'consumed' }
    $permit.used = $true
    $current = Read-Target
    if ($permit.revoked) { return 'revoked' }
    foreach ($key in 'document', 'path', 'process', 'generation', 'start', 'end', 'outline') {
        if ($current.$key -cne $permit.observed.$key) { return 'stale-document' }
    }
    if ($current.outline -ne 10) { throw 'Heading target is already formatted.' }
    $range = $document.Range($current.start, $current.end)
    try {
        Check-Cancel
        Check-Process
        if ($documents.Count -ne 1 -or $range.Text -cne ($request.title + "`r")) {
            throw 'Target changed at dispatch.'
        }
        # wdStyleHeading1, addressed through this document's Range, without Selection.
        $range.Style = -2
        return 'applied'
    } finally { Release-Object $range }
}

$stage = (Get-Item -LiteralPath (Get-Location).ProviderPath).FullName
$boundPath = Join-Path $stage 'source.docx'
$checked = Join-Path $stage 'export.xml'
$resultFile = Join-Path $stage 'result.json'
$request = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Join-Path $stage 'request.json')))
if ($request.mode -notin 'apply','stop','stale' -or $request.title -isnot [string] -or
    $request.body -isnot [string] -or -not [IO.File]::Exists($boundPath) -or
    [IO.File]::Exists($checked) -or [IO.File]::Exists($resultFile)) { throw 'Invalid stage.' }
$word = $null
$documents = $null
$document = $null
$process = $null
$owned = $false
$security = $null
$alerts = $null
try {
    Check-Cancel
    if (@([Diagnostics.Process]::GetProcessesByName('WINWORD')).Count -ne 0) {
        throw 'Word is already open. Close Word before starting this private session.'
    }
    $launch = [DateTime]::UtcNow
    $word = New-Object -ComObject Word.Application
    $instances = @([Diagnostics.Process]::GetProcessesByName('WINWORD'))
    if ($instances.Count -ne 1 -or $instances[0].StartTime.ToUniversalTime() -lt $launch -or $word.Visible) {
        throw 'Could not establish a fresh hidden Word process.'
    }
    $process = $instances[0]
    $wordPid = $process.Id
    $wordStarted = $process.StartTime.ToUniversalTime().Ticks
    $documents = $word.Documents
    if ($documents.Count -ne 0) { throw 'Word has restored or open documents.' }
    $owned = $true
    $security = $word.AutomationSecurity
    $alerts = $word.DisplayAlerts
    $word.AutomationSecurity = 3
    $word.DisplayAlerts = 0

    $document = Open-Seed $boundPath
    $observed = Read-Target
    if ($observed.outline -ne 10) { throw 'Source has unexpected heading formatting.' }
    $permit = [pscustomobject]@{ observed = $observed; used = $false; revoked = $false }
    if ($request.mode -ceq 'stop') {
        $permit.revoked = $true
    } elseif ($request.mode -ceq 'stale') {
        $document.Close([ref]0)
        Release-Object $document
        $document = $null
        $boundPath = Join-Path $stage 'replacement.docx'
        $document = Open-Seed $boundPath
    }
    $outcome = Commit-Heading $permit
    $wanted = @{ apply = 'applied'; stop = 'revoked'; stale = 'stale-document' }[$request.mode]
    if ($outcome -cne $wanted -or (Commit-Heading $permit) -cne 'consumed') {
        throw 'Unexpected single-use permit outcome.'
    }
    $state = Read-Target
    $expectedLevel = if ($outcome -ceq 'applied') { 1 } else { 10 }
    if ($state.outline -ne $expectedLevel) { throw 'Word outline level readback failed.' }
    Check-Cancel
    # Capture the document and its actual paragraph styles without invoking
    # Word's modal Save As flow on a read-only document.
    if ([IO.File]::Exists($checked)) { throw 'Verification destination already exists.' }
    [IO.File]::WriteAllText($checked, $document.WordOpenXML, [Text.UTF8Encoding]::new($false))
    Check-Cancel
} finally {
    try {
        if ($null -ne $document) {
            try { $document.Close([ref]0) } finally { Release-Object $document }
        }
    } finally {
        try {
            if ($owned) {
                if ($null -ne $security) { $word.AutomationSecurity = $security }
                if ($null -ne $alerts) { $word.DisplayAlerts = $alerts }
                if (-not $word.Visible -and $documents.Count -eq 0) { $word.Quit([ref]0) }
            }
        } finally {
            Release-Object $documents
            Release-Object $word
        }
    }
}

if (-not $process.WaitForExit(12000)) { throw 'The private Word process has not exited. No document published.' }
$process.Dispose()
Check-Cancel
$result = @{ outcome = $outcome; mutations = [int]($outcome -ceq 'applied') } | ConvertTo-Json -Compress
[IO.File]::WriteAllText($resultFile, $result)

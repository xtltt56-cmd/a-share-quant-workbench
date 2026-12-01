[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [ValidateSet('Online', 'Portable', 'Both')][string]$Flavor = 'Both',
    [string]$PythonPackagePath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$sourceMetadata = Get-Content -LiteralPath (Join-Path $repoRoot 'VERSION.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
$payloadItems = @(
    '.env.example',
    'LICENSE',
    'NOTICE',
    'README.md',
    'README_RELEASE_ZH.md',
    'THIRD_PARTY_NOTICES.md',
    'VERSION.json',
    'pyproject.toml',
    'config',
    'constraints',
    'online',
    'scripts',
    'src'
)

function Get-Sha256Hex {
    param([Parameter(Mandatory = $true)][string]$Path)

    $stream = [IO.File]::OpenRead($Path)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-', '').ToLowerInvariant()
    } finally {
        $algorithm.Dispose()
        $stream.Dispose()
    }
}

function New-PayloadStage {
    param([Parameter(Mandatory = $true)][string]$Channel)

    # Keep space for pip's build-isolation paths on Windows.
    $stage = Join-Path $outputRoot ("{0}-{1}" -f $Channel.Substring(0, 1), [Guid]::NewGuid().ToString('N').Substring(0, 12))
    New-Item -ItemType Directory -Path $stage | Out-Null
    foreach ($relative in $payloadItems) {
        $source = Join-Path $repoRoot $relative
        if (-not (Test-Path -LiteralPath $source)) {
            throw "Required release item not found: $relative"
        }
        Copy-Item -LiteralPath $source -Destination $stage -Recurse
    }
    Get-ChildItem -LiteralPath $repoRoot -File -Filter '*.cmd' | Copy-Item -Destination $stage
    Get-ChildItem -LiteralPath $stage -Directory -Recurse -Filter '__pycache__' | Sort-Object FullName -Descending | Remove-Item -Recurse -Force
    # Windows PowerShell 5.1 can ignore -Include when paired with -LiteralPath.
    Get-ChildItem -LiteralPath $stage -File -Recurse |
        Where-Object { $_.Extension -in @('.pyc', '.pyo') } |
        Remove-Item -Force
    $revision = (& git -C $repoRoot rev-parse --verify HEAD 2>$null | Select-Object -First 1)
    if ([string]::IsNullOrWhiteSpace($revision)) {
        $revision = [string]$env:GITHUB_SHA
    }
    if ([string]::IsNullOrWhiteSpace($revision)) {
        $revision = 'unknown'
    }
    $sourceDirty = @(& git -C $repoRoot status --porcelain --untracked-files=normal).Count -gt 0
    $metadata = [ordered]@{
        version = $Version
        channel = $Channel.ToLowerInvariant()
        release_channel = $sourceMetadata.channel
        product_name = $sourceMetadata.product_name
        distribution = 'windows-x64'
        git_commit = $revision.Trim()
        source_dirty = $sourceDirty
        built_at = [DateTimeOffset]::UtcNow.ToString('o')
    }
    [IO.File]::WriteAllText(
        (Join-Path $stage 'VERSION.json'),
        ($metadata | ConvertTo-Json),
        [Text.UTF8Encoding]::new($false)
    )
    return $stage
}

function Compress-Payload {
    param(
        [Parameter(Mandatory = $true)][string]$Stage,
        [Parameter(Mandatory = $true)][string]$Name
    )

    $archive = Join-Path $outputRoot $Name
    if (Test-Path -LiteralPath $archive) {
        Remove-Item -LiteralPath $archive -Force
    }
    # The portable installer creates .runtime locally; never ship that state.
    $payload = @(Get-ChildItem -LiteralPath $Stage -Force | Where-Object {
        $_.Name -notin @('.env', '.runtime')
    })
    Compress-Archive -LiteralPath $payload.FullName -DestinationPath $archive -CompressionLevel Optimal
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $names = @($zip.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        $expectedLaunchers = @(Get-ChildItem -LiteralPath $repoRoot -File -Filter '*.cmd' | ForEach-Object Name)
        foreach ($required in @('VERSION.json', '.env.example', 'README_RELEASE_ZH.md', 'pyproject.toml') + $expectedLaunchers) {
            if ($names -cnotcontains $required) { throw "Missing release archive entry: $required" }
        }
        if ($names -match '^(\.env|\.runtime)(/|$)') { throw 'Private runtime content is present in the release archive.' }
        if ($Name.EndsWith('-Portable.zip') -and $names -cnotcontains 'runtime/python.exe') {
            throw 'Portable archive does not include its Python runtime.'
        }
    } finally {
        $zip.Dispose()
    }
    return $archive
}

$artifacts = @()
if ($Flavor -in @('Online', 'Both')) {
    $onlineStage = New-PayloadStage -Channel 'Online'
    try {
        $artifacts += Compress-Payload -Stage $onlineStage -Name "Stock-Quant-Workbench-v$Version-Windows-x64-Online.zip"
    } finally {
        if (([IO.Path]::GetFullPath($onlineStage)).StartsWith($outputRoot, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $onlineStage -Recurse -Force
        }
    }
}

if ($Flavor -in @('Portable', 'Both')) {
    $portableStage = New-PayloadStage -Channel 'Portable'
    try {
        $installParameters = @{
            NonInteractive = $true
            AllowSystemDrive = $true
            SkipShortcut = $true
            SkipLaunch = $true
        }
        if (-not [string]::IsNullOrWhiteSpace($PythonPackagePath)) {
            $installParameters.PythonPackagePath = $PythonPackagePath
        }
        & (Join-Path $portableStage 'scripts\install_release.ps1') @installParameters
        if ($LASTEXITCODE -ne 0) {
            throw 'Portable runtime installation failed.'
        }
        $cache = Join-Path $portableStage '.runtime\install-cache'
        if (Test-Path -LiteralPath $cache) {
            Remove-Item -LiteralPath $cache -Recurse -Force
        }
        $env:PYTHONPATH = Join-Path $portableStage 'src'
        & (Join-Path $portableStage 'runtime\python.exe') -X utf8 -c 'import a_share_quant; from a_share_quant.workbench.app import create_server; print("portable smoke passed")'
        if ($LASTEXITCODE -ne 0) {
            throw 'Portable import smoke test failed.'
        }
        $artifacts += Compress-Payload -Stage $portableStage -Name "Stock-Quant-Workbench-v$Version-Windows-x64-Portable.zip"
    } finally {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
        if (([IO.Path]::GetFullPath($portableStage)).StartsWith($outputRoot, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $portableStage -Recurse -Force
        }
    }
}

$checksumPath = Join-Path $outputRoot 'SHA256SUMS.txt'
$checksumLines = foreach ($artifact in $artifacts) {
    "{0}  {1}" -f (Get-Sha256Hex -Path $artifact), (Split-Path $artifact -Leaf)
}
[IO.File]::WriteAllLines($checksumPath, $checksumLines, [Text.UTF8Encoding]::new($false))
$artifacts | ForEach-Object { Get-Item -LiteralPath $_ }
Get-Item -LiteralPath $checksumPath

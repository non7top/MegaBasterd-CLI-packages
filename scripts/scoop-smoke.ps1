# Run after `scoop install` of bucket/megabasterd-cli.json on Windows.
$ErrorActionPreference = 'Stop'

$manifest = Get-Content (Join-Path $PSScriptRoot '..\bucket\megabasterd-cli.json') -Raw | ConvertFrom-Json
$repoRoot = Split-Path $PSScriptRoot -Parent

$expectedRoot = [Environment]::GetEnvironmentVariable('MEGABASTERD_PROJECT_ROOT', 'User')
$scoopRoot = scoop prefix megabasterd-cli | Split-Path -Parent | Split-Path -Parent | Split-Path -Parent
$persistDir = Join-Path $scoopRoot 'persist\megabasterd-cli'
if ($expectedRoot -ne $persistDir) {
    throw "Expected User MEGABASTERD_PROJECT_ROOT '$persistDir', got '$expectedRoot'"
}
if (-not (Test-Path -LiteralPath $persistDir -PathType Container)) {
    throw "Persist directory was not created at $persistDir"
}

$expectedBinaryVersion = $manifest.version -replace '^(\d+\.\d+\.\d+)\.\d+$', '$1'
$env:MEGABASTERD_PROJECT_ROOT = $persistDir
foreach ($cmd in @('mb', 'mbcli', 'megabasterd-cli')) {
    $line = (& $cmd --version | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw "$cmd --version exited with $LASTEXITCODE" }
    Write-Host $line
    if ($line -ne "mb $expectedBinaryVersion") {
        throw "Expected 'mb $expectedBinaryVersion', got '$line'"
    }
}

$configPath = (& mb --no-log-file config path | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "mb config path exited with $LASTEXITCODE" }
if (-not $configPath.StartsWith($persistDir, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Config path '$configPath' is not under persist dir '$persistDir'"
}

$prefix = scoop prefix megabasterd-cli
$env:GH_TOKEN = $env:GITHUB_TOKEN
foreach ($exe in @('mb.exe', 'mbcli.exe', 'megabasterd-cli.exe')) {
    $path = Join-Path $prefix $exe
    gh attestation verify $path --repo $env:GITHUB_REPOSITORY
    if ($LASTEXITCODE -ne 0) { throw "gh attestation verify failed for $exe" }
}
python (Join-Path $repoRoot 'scripts\check_provenance.py') $env:GITHUB_REPOSITORY $prefix
if ($LASTEXITCODE -ne 0) { throw "check_provenance.py exited with $LASTEXITCODE" }

scoop uninstall megabasterd-cli
if ($LASTEXITCODE -ne 0) { throw "scoop uninstall exited with $LASTEXITCODE" }

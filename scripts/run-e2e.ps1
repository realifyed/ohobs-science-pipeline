param(
    [Parameter(Mandatory)] [string] $DataRoot,
    [Parameter(Mandatory)] [string] $OutputRoot,
    [string] $ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string] $Python,
    [string] $RealConfig,
    [string] $Wheelhouse,
    [int] $Seed = 1234,
    [int] $Workers = 2,
    [switch] $Offline,
    [switch] $LiveAstrometry,
    [switch] $LiveGaia,
    [switch] $FullResolution,
    [switch] $Resume
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$DataRoot = (Resolve-Path -LiteralPath $DataRoot).Path
$OutputRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputRoot)
if (-not $Python) {
    $candidate = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
    $Python = if (Test-Path -LiteralPath $candidate) { $candidate } else { 'python' }
} elseif (Test-Path -LiteralPath $Python) {
    $Python = (Resolve-Path -LiteralPath $Python).Path
}
$options = @('-m', 'scripts.commissioning_e2e', '--project-root', $ProjectRoot,
    '--data-root', $DataRoot, '--output-root', $OutputRoot, '--seed', $Seed, '--workers', $Workers)
if ($RealConfig) { $options += @('--real-config', (Resolve-Path -LiteralPath $RealConfig).Path) }
if ($Wheelhouse) { $options += @('--wheelhouse', (Resolve-Path -LiteralPath $Wheelhouse).Path) }
if ($Offline) { $options += '--offline' }
if ($LiveAstrometry) { $options += '--live-astrometry' }
if ($LiveGaia) { $options += '--live-gaia' }
if ($FullResolution) { $options += '--full-resolution' }
if ($Resume) { $options += '--resume' }
Push-Location -LiteralPath $ProjectRoot
try {
    & $Python @options
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code

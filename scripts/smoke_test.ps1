param(
    [switch]$Live,
    [switch]$AllowExisting
)
$ErrorActionPreference = 'Stop'
$PluginRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $PluginRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = & (Join-Path $PSScriptRoot 'runtime_path.ps1') -Python
    if (-not (Test-Path -LiteralPath (Join-Path (Split-Path $Python) 'pytest.exe'))) {
        & (Join-Path $PSScriptRoot 'bootstrap.ps1') -WithTestDeps
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}
$env:ORIGIN_LIVE_SMOKE = [int]$Live.IsPresent
$env:ORIGIN_ALLOW_EXISTING = [int]$AllowExisting.IsPresent
& $Python -m pytest -q -rs -m smoke (Join-Path $PluginRoot 'tests\smoke')
exit $LASTEXITCODE

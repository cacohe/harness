param(
    [string]$ReleaseTag,
    [switch]$PrepareOnly,
    [switch]$PackageSigned
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not $IsWindows -or [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'The Harness installer can only be built on Windows x64.'
}

$repository = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $repository
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
if ($PrepareOnly -and $PackageSigned) { throw 'Desktop build stage is invalid.' }
if ($PackageSigned -and -not $ReleaseTag) { throw 'A signed package requires a release tag.' }
$pfxPath = $null
$certificate = $null
$preexistingCertificate = $null
try {

if (-not $PackageSigned) {
npm --prefix desktop/ui ci
if ($LASTEXITCODE -ne 0) { throw 'Desktop renderer install failed.' }
npm --prefix desktop/ui run build
if ($LASTEXITCODE -ne 0) { throw 'Desktop renderer build failed.' }

$built = Join-Path $repository 'desktop/ui/dist'
$checkedIn = Join-Path $repository 'src/desktop/ui_dist'
$builtFiles = @(Get-ChildItem $built -Recurse -File | ForEach-Object { $_.FullName.Substring($built.Length + 1) } | Sort-Object)
$checkedFiles = @(Get-ChildItem $checkedIn -Recurse -File | ForEach-Object { $_.FullName.Substring($checkedIn.Length + 1) } | Sort-Object)
if (Compare-Object $builtFiles $checkedFiles) { throw 'The checked-in desktop renderer is stale.' }
foreach ($relative in $builtFiles) {
    $left = (Get-FileHash (Join-Path $built $relative) -Algorithm SHA256).Hash
    $right = (Get-FileHash (Join-Path $checkedIn $relative) -Algorithm SHA256).Hash
    if ($left -ne $right) { throw "The checked-in desktop renderer is stale: $relative" }
}

uv sync --locked --no-dev
if ($LASTEXITCODE -ne 0) { throw 'Python dependency install failed.' }
$python = Join-Path $repository '.venv/Scripts/python.exe'
uv pip install --python $python 'pyinstaller==6.16.0'
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller install failed.' }

$backendRoot = Join-Path $repository 'desktop/release/backend'
$uiAssets = Join-Path $repository 'src/desktop/ui_dist'
New-Item -ItemType Directory -Force $backendRoot | Out-Null
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --name HarnessBackend --contents-directory . `
    --distpath $backendRoot --workpath (Join-Path $repository 'desktop/release/pyinstaller-work') `
    --specpath (Join-Path $repository 'desktop/release') `
    --paths $repository --collect-all litellm --collect-submodules tiktoken_ext `
    --collect-submodules keyring.backends --collect-submodules uvicorn `
    --exclude-module litellm.proxy --exclude-module litellm.tests --exclude-module pytest `
    --copy-metadata keyring --copy-metadata litellm `
    --add-data "$uiAssets;src/desktop/ui_dist" `
    src/desktop/packaged_main.py
if ($LASTEXITCODE -ne 0) { throw 'Frozen backend build failed.' }

$backend = Join-Path $backendRoot 'HarnessBackend/HarnessBackend.exe'
if (-not (Test-Path $backend)) { throw 'Frozen backend executable is missing.' }
npm --prefix desktop ci
if ($LASTEXITCODE -ne 0) { throw 'Electron dependency install failed.' }
}

if ($PrepareOnly) { return }

$backend = Join-Path 'desktop/release/backend/HarnessBackend' 'HarnessBackend.exe'
if (-not (Test-Path $backend -PathType Leaf)) { throw 'Prepared frozen backend is missing.' }
if ($ReleaseTag) {
    python scripts/check_desktop_release.py $ReleaseTag
    if ($LASTEXITCODE -ne 0) { throw 'Desktop release version mismatch.' }
    if (-not $env:WINDOWS_CODESIGN_PFX_BASE64 -or -not $env:WINDOWS_CODESIGN_PASSWORD -or
        -not $env:WINDOWS_CODESIGN_THUMBPRINT) {
        throw 'Windows release signing credentials are required.'
    }
    $temporaryDirectory = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [IO.Path]::GetTempPath() }
    $pfxPath = Join-Path $temporaryDirectory ("harness-release-signing-$([guid]::NewGuid().ToString('N')).pfx")
    [IO.File]::WriteAllBytes($pfxPath, [Convert]::FromBase64String($env:WINDOWS_CODESIGN_PFX_BASE64))
    $password = ConvertTo-SecureString $env:WINDOWS_CODESIGN_PASSWORD -AsPlainText -Force
    $preexistingCertificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$($env:WINDOWS_CODESIGN_THUMBPRINT)" -ErrorAction SilentlyContinue
    $certificate = @(Import-PfxCertificate -FilePath $pfxPath -CertStoreLocation Cert:\CurrentUser\My -Password $password) |
        Where-Object { $_.Thumbprint -eq $env:WINDOWS_CODESIGN_THUMBPRINT.ToUpperInvariant() } |
        Select-Object -First 1
    if (-not $certificate -or $certificate.Thumbprint -ne $env:WINDOWS_CODESIGN_THUMBPRINT.ToUpperInvariant()) {
        throw 'Windows signing certificate thumbprint mismatch.'
    }
    $env:CSC_LINK = $pfxPath
    $env:CSC_KEY_PASSWORD = $env:WINDOWS_CODESIGN_PASSWORD
    & ./scripts/sign-windows-backend.ps1 -Path $backend -Thumbprint $env:WINDOWS_CODESIGN_THUMBPRINT
}
npm --prefix desktop run build:windows
if ($LASTEXITCODE -ne 0) { throw 'Windows installer build failed.' }

$installerRoot = Join-Path $repository 'desktop/release/installer'
$installers = @(Get-ChildItem $installerRoot -File -Filter 'Harness-Setup-*-x64.exe')
if ($installers.Count -ne 1 -or $installers[0].Length -lt 1000000) {
    throw 'Expected one nonempty x64 installer.'
}
if ($ReleaseTag) {
    & ./scripts/verify-windows-signatures.ps1 -Thumbprint $env:WINDOWS_CODESIGN_THUMBPRINT
}
$hash = (Get-FileHash $installers[0].FullName -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path (Join-Path $installerRoot 'SHA256SUMS.txt') -Value "$hash  $($installers[0].Name)" -Encoding ascii
} finally {
    if ($certificate -and -not $preexistingCertificate) {
        Remove-Item -LiteralPath "Cert:\CurrentUser\My\$($certificate.Thumbprint)" -Force -ErrorAction SilentlyContinue
    }
    if ($pfxPath) { Remove-Item -LiteralPath $pfxPath -Force -ErrorAction SilentlyContinue }
    Remove-Item Env:CSC_LINK -ErrorAction SilentlyContinue
    Remove-Item Env:CSC_KEY_PASSWORD -ErrorAction SilentlyContinue
}

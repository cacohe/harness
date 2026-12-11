param(
    [Parameter(Mandatory = $true)][string]$Thumbprint
)

$ErrorActionPreference = 'Stop'
$installer = @(Get-ChildItem desktop/release/installer -File -Filter 'Harness-Setup-*-x64.exe')
if ($installer.Count -ne 1) { throw 'Expected exactly one Windows installer.' }
$paths = @(
    $installer[0].FullName,
    (Join-Path (Get-Location) 'desktop/release/installer/win-unpacked/Harness.exe'),
    (Join-Path (Get-Location) 'desktop/release/backend/HarnessBackend/HarnessBackend.exe')
)
foreach ($path in $paths) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Signed file is missing: $path" }
    $signature = Get-AuthenticodeSignature -LiteralPath $path
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
        $signature.SignerCertificate.Thumbprint -ne $Thumbprint.ToUpperInvariant()) {
        throw "Signature is missing, invalid, or from the wrong publisher: $path"
    }
    Write-Output "Verified signed file: $path"
}

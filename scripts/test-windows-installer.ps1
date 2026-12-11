param([string]$ExpectedThumbprint)

$ErrorActionPreference = 'Stop'
$installer = @(Get-ChildItem desktop/release/installer -Filter 'Harness-Setup-*-x64.exe')
if ($installer.Count -ne 1 -or $installer[0].Length -lt 1000000) { throw 'Installer missing or empty.' }
$expected = (Get-Content desktop/release/installer/SHA256SUMS.txt).Split(' ')[0]
$actual = (Get-FileHash $installer[0].FullName -Algorithm SHA256).Hash.ToLowerInvariant()
if ($expected -ne $actual) { throw 'Installer checksum mismatch.' }
$python = (Resolve-Path '.venv/Scripts/python.exe').Path
$install = Join-Path $env:RUNNER_TEMP 'HarnessPreviewInstall'
$credentialAccount = '00000000000000000000000000000000'
$env:HARNESS_RELEASE_SMOKE_KEY = [guid]::NewGuid().ToString('N')
$writeCredential = @'
import os
from keyring.backends.Windows import WinVaultKeyring
vault = WinVaultKeyring()
vault.persist = "local machine"
vault.set_password("agent-harness.model", "00000000000000000000000000000000", os.environ["HARNESS_RELEASE_SMOKE_KEY"])
'@
& $python -c $writeCredential
if ($LASTEXITCODE -ne 0) { throw 'Could not create the release smoke credential.' }
$provider = $null
try {
  $portFile = Join-Path $env:RUNNER_TEMP 'harness-release-smoke-port.txt'
  $providerOutput = Join-Path $env:RUNNER_TEMP 'harness-release-smoke-provider.out'
  $providerError = Join-Path $env:RUNNER_TEMP 'harness-release-smoke-provider.err'
  Remove-Item -LiteralPath $portFile -Force -ErrorAction SilentlyContinue
  $provider = Start-Process $python -ArgumentList @(
    'scripts/windows_release_smoke_provider.py',
    '--port-file', $portFile,
    '--requests', '2'
  ) -PassThru -WindowStyle Hidden -RedirectStandardOutput $providerOutput -RedirectStandardError $providerError
  Remove-Item Env:HARNESS_RELEASE_SMOKE_KEY
  for ($attempt = 0; $attempt -lt 100 -and -not (Test-Path $portFile -PathType Leaf); $attempt++) {
    if ($provider.HasExited) {
      if (Test-Path $providerError) { Write-Output (Get-Content $providerError -Raw) }
      throw "Release smoke provider exited early: $($provider.ExitCode)"
    }
    Start-Sleep -Milliseconds 100
  }
  if (-not (Test-Path $portFile -PathType Leaf)) { throw 'Release smoke provider did not publish its port.' }
  $providerPort = [int](Get-Content $portFile -Raw)
  $configDirectory = Join-Path $env:APPDATA 'harness'
  $configPath = Join-Path $configDirectory 'config.toml'
  New-Item -ItemType Directory -Force $configDirectory | Out-Null
  @"
schema_version = 1
profile_id = "default"
data_root = "data"

[server]
port = 8765

[model]
name = "deepseek/deepseek-chat"
api_base = "http://127.0.0.1:$providerPort/v1"
credential = "keyring:agent-harness.model/$credentialAccount"
"@ | Set-Content -LiteralPath $configPath -Encoding utf8NoBOM
  $configBefore = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash

  function Install-Harness([string]$label) {
    $installTimer = [System.Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process $installer[0].FullName -ArgumentList @('/S', "/D=$install") -PassThru
    if (-not $process.WaitForExit(600000)) {
      Stop-Process -Id $process.Id -Force
      throw "$label timed out."
    }
    $installTimer.Stop()
    Write-Output "$label completed in $([math]::Round($installTimer.Elapsed.TotalSeconds, 1)) seconds."
    if ($process.ExitCode -ne 0) { throw "$label failed: $($process.ExitCode)" }
  }

  function Invoke-ReleaseSmoke([string]$label) {
    $env:HARNESS_SELFTEST_REPORT = Join-Path $env:RUNNER_TEMP 'harness-release-smoke.txt'
    $env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
    $env:NO_PROXY = '127.0.0.1,localhost'
    $env:no_proxy = $env:NO_PROXY
    Remove-Item -LiteralPath $env:HARNESS_SELFTEST_REPORT -Force -ErrorAction SilentlyContinue
    $smoke = Start-Process $backend -ArgumentList '--release-smoke-test' -PassThru -WindowStyle Hidden
    if (-not $smoke.WaitForExit(60000)) {
      Stop-Process -Id $smoke.Id -Force
      throw "$label timed out."
    }
    if ($smoke.ExitCode -ne 0) {
      if (Test-Path $env:HARNESS_SELFTEST_REPORT) { Write-Output (Get-Content $env:HARNESS_SELFTEST_REPORT -Raw) }
      throw "$label failed: $($smoke.ExitCode)"
    }
  }

  Install-Harness 'Initial silent install'
  $configAfter = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
  if ($configAfter -ne $configBefore) { throw 'Initial install changed the current user configuration.' }
  $backend = Join-Path $install 'resources/backend/HarnessBackend.exe'
  foreach ($path in @($backend, (Join-Path $install 'Harness.exe'), (Join-Path $install 'resources/app.asar'), (Join-Path $install 'resources/backend/src/desktop/ui_dist/.vite/manifest.json'))) {
    if (-not (Test-Path $path -PathType Leaf)) { throw "Installed file missing: $path" }
  }
    if ($ExpectedThumbprint) {
      foreach ($path in @($backend, (Join-Path $install 'Harness.exe'))) {
        $signature = Get-AuthenticodeSignature -LiteralPath $path
        if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
            $signature.SignerCertificate.Thumbprint -ne $ExpectedThumbprint.ToUpperInvariant()) {
          throw "Installed executable signature is invalid: $path"
        }
      }
    }
  Invoke-ReleaseSmoke 'Initial frozen model smoke test'

  Install-Harness 'Overwrite silent install'
  $configAfter = (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash
  if ($configAfter -ne $configBefore) { throw 'Overwrite install changed the current user configuration.' }
  Invoke-ReleaseSmoke 'Post-overwrite frozen model smoke test'

  if (-not $provider.WaitForExit(10000)) {
    Stop-Process -Id $provider.Id -Force
    throw 'Release smoke provider did not finish after two requests.'
  }
  if ($provider.ExitCode -ne 0) {
    if (Test-Path $providerError) { Write-Output (Get-Content $providerError -Raw) }
    throw "Release smoke provider failed: $($provider.ExitCode)"
  }

  $env:HARNESS_SELFTEST_REPORT = Join-Path $env:RUNNER_TEMP 'harness-self-test.txt'
  $smoke = Start-Process $backend -ArgumentList '--self-test' -PassThru -WindowStyle Hidden
  if (-not $smoke.WaitForExit(60000)) {
    Stop-Process -Id $smoke.Id -Force
    throw 'Frozen backend self-test timed out.'
  }
  if ($smoke.ExitCode -ne 0) {
    if (Test-Path $env:HARNESS_SELFTEST_REPORT) { Write-Output (Get-Content $env:HARNESS_SELFTEST_REPORT -Raw) }
    throw "Frozen backend self-test failed: $($smoke.ExitCode)"
  }
  $shortcut = Join-Path $env:APPDATA 'Microsoft/Windows/Start Menu/Programs/Harness.lnk'
  if (-not (Test-Path $shortcut -PathType Leaf)) { throw 'Start Menu shortcut missing.' }
  $target = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut).TargetPath
  if ($target -ne $backend) { throw "Start Menu target is wrong: $target" }
} finally {
  if ($provider -and -not $provider.HasExited) { Stop-Process -Id $provider.Id -Force }
  $deleteCredential = @'
from keyring.backends.Windows import WinVaultKeyring
from keyring.errors import PasswordDeleteError
vault = WinVaultKeyring()
try:
    vault.delete_password("agent-harness.model", "00000000000000000000000000000000")
except PasswordDeleteError:
    pass
'@
  & $python -c $deleteCredential
  Remove-Item Env:HARNESS_RELEASE_SMOKE_KEY -ErrorAction SilentlyContinue
}

[CmdletBinding()]
param([string]$Python = "", [string]$ISCC = "", [switch]$NoInstaller, [switch]$UsePortableInno)
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $Root
function Invoke-Checked {
    param([string]$Program, [string[]]$Options)
    & $Program @Options
    if ($LASTEXITCODE -ne 0) { throw "Failed ($LASTEXITCODE) $Program $Options" }
}
if (-not $Python) {
    $Python = (& py -3.11 -c "import sys;print(sys.executable)")
}
Invoke-Checked $Python @("-c","import sys,struct;assert sys.version_info[:2]==(3,11) and struct.calcsize('P')==8")
Invoke-Checked $Python @("-m","venv",".venv-build")
$Py = Join-Path $Root ".venv-build\Scripts\python.exe"
Invoke-Checked $Py @("-m","pip","install","--upgrade","pip")
# Keep the CPU target independent of the builder. Do not reuse a locally
# cached native wheel for the pinned llama.cpp source distribution.
if (-not $env:CMAKE_BUILD_PARALLEL_LEVEL) { $env:CMAKE_BUILD_PARALLEL_LEVEL = "4" }
Invoke-Checked $Py @("-m","pip","install","--no-cache-dir","-r","requirements-win311.txt")
Invoke-Checked $Py @("-m","installer.check_cpu")
if ($env:RUNNER_ENVIRONMENT -eq "github-hosted" -and -not $env:AKI_BROWSER) {
    $env:AKI_BROWSER = Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"
    if (-not (Test-Path -LiteralPath $env:AKI_BROWSER)) { throw "Chrome missing on runner" }
}
if ($env:AKI_BROWSER) {
    Invoke-Checked $Py @("-m","pip","install","playwright==1.66.1")
}
Invoke-Checked $Py @("-m","pip","check")
$env:QT_QPA_PLATFORM = "offscreen"
Invoke-Checked $Py @("-m","pytest","-q")
Invoke-Checked $Py @("installer/icon.py")
Invoke-Checked $Py @("installer/freeze.py")
Invoke-Checked $Py @("-m","installer.bundle_voice")
$Report = Join-Path $Root "dist\diagnostics.txt"
$Run = Start-Process -FilePath "$Root\dist\AKI\AKI.exe" -ArgumentList "--self-test `"$Report`" --check-panel --check-builtin" -PassThru
if (-not $Run.WaitForExit(180000)) { $Run.Kill(); throw "Self-test timed out" }
if ($Run.ExitCode -ne 0 -or (Get-Content -LiteralPath $Report -Tail 1) -ne 'PASS') {
    if (Test-Path -LiteralPath $Report) { Get-Content -LiteralPath $Report -Encoding utf8 -Tail 15 }
    throw "EXE self-test failed. See $Report"
}
if ($NoInstaller) { return }
if ($UsePortableInno) {
    $File = Join-Path $Root "build\inno-7.1.1.exe"
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe" -OutFile $File
    if ((Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash -ne '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0') { throw 'Inno Setup SHA-256 mismatch' }
    $Inno = Join-Path $Root "build\Inno"
    $Setup = Start-Process -FilePath $File -ArgumentList "/PORTABLE=1 /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=`"$Inno`"" -Wait -PassThru
    if ($Setup.ExitCode -ne 0) { throw 'Inno Setup installation failed' }
    $ISCC = Join-Path $Inno "ISCC.exe"
}
if (-not $ISCC) {
    $ISCC = @("$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe", "$env:ProgramFiles\Inno Setup 7\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe") | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $ISCC) { throw 'Specify -ISCC path to Inno Setup 7 or use -UsePortableInno for non-commercial use.' }
Invoke-Checked $ISCC @("installer\installer.iss")
$Hash = Get-FileHash -Algorithm SHA256 -LiteralPath "dist\AKI-Setup.exe"
"$($Hash.Hash.ToLower())  AKI-Setup.exe" | Set-Content -Encoding ascii dist\AKI-Setup.exe.sha256
Invoke-Checked $Py @("-m","installer.package")
$InstallerDigest = $Hash.Hash.ToLowerInvariant()
$Expected = "$InstallerDigest  AKI-Setup.exe"
if ((Get-Content -LiteralPath dist\SHA256SUMS.txt) -cnotcontains $Expected) { throw 'Installer SHA-256 mismatch' }
Write-Host "AKI-Setup.exe SHA-256 $InstallerDigest"
if ($env:GITHUB_STEP_SUMMARY) {
    "AKI-Setup.exe SHA-256 **$InstallerDigest**" | Add-Content -Encoding utf8 -LiteralPath $env:GITHUB_STEP_SUMMARY
}
Write-Host "Ready in $Root\dist"

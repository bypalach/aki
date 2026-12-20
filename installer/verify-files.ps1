# Template for AKI-Check.ps1. Fill the list with installer/package.py at build time.
# The generated script only reads the unpacked program directory.
[CmdletBinding()]
param([string]$AppDir = "")
$ErrorActionPreference = "Stop"
Set-StrictMode -Version 3.0
if (-not $AppDir) {
    if (-not $env:LOCALAPPDATA) { throw "Use -AppDir to specify the AKI folder" }
    $AppDir = Join-Path $env:LOCALAPPDATA 'Programs\AKI'
}
$Base = Get-Item -LiteralPath $AppDir -Force
if (-not $Base.PSIsContainer -or $Base.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw "Укажите обычную папку с AKI.exe."
}
$Files = @'
@@FILE_HASHES@@
'@
$Expected = @{}
foreach ($Line in $Files -split '\r?\n') {
    if ($Line -notmatch '^([0-9a-f]{64})  (.+)$') { throw "Некорректный список файлов." }
    if ($Expected.ContainsKey($Matches[2])) { throw "Повтор имени в списке." }
    $Expected.Add($Matches[2], $Matches[1])
}
if (-not $Expected.ContainsKey("AKI.exe")) { throw "В списке нет AKI.exe." }
$Total = $Expected.Count
$Folders = New-Object System.Collections.Stack
$Folders.Push($Base)
$Problems = New-Object 'System.Collections.Generic.List[string]'
$Hash = [Security.Cryptography.SHA256]::Create()
try {
    while ($Folders.Count) {
        $Directory = $Folders.Pop()
        foreach ($Item in $Directory.EnumerateFileSystemInfos()) {
            $Name = $Item.FullName.Substring($Base.FullName.TrimEnd('\','/').Length + 1).Replace('\','/')
            if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                $Problems.Add("Ссылка пропущена  $Name")
                continue
            }
            if ($Item.Attributes -band [IO.FileAttributes]::Directory) {
                if ($Name -match '^(_internal|docs|examples|licenses|offline)(/|$)') { $Folders.Push($Item) }
                continue
            }
            if (-not $Expected.ContainsKey($Name)) {
                if ($Name -match '(^_internal/|\.(exe|dll|pyd|pyz|bat|cmd)$)' -and $Name -notmatch '^unins[0-9]{3}\.exe$') {
                    $Problems.Add("Дополнительный файл  $Name")
                }
                continue
            }
            $File = $Item.OpenRead()
            try { $Actual = [BitConverter]::ToString($Hash.ComputeHash($File)).Replace('-','') }
            finally { $File.Dispose() }
            if ($Actual -ne $Expected[$Name]) { $Problems.Add("Содержимое изменилось  $Name") }
            $Expected.Remove($Name)
        }
    }
}
finally { $Hash.Dispose() }
foreach ($Name in $Expected.Keys) { $Problems.Add("Файл отсутствует  $Name") }
if ($Problems.Count) {
    $Problems | Select-Object -First 15 | ForEach-Object { Write-Warning $_ }
    throw ("Расхождений в папке AKI — " + $Problems.Count)
}
Write-Output ("PASS  AKI  @@VERSION@@  •  SHA-256  •  файлов проверено — " + $Total)

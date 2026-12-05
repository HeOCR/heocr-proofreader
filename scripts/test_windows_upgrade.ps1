# Install a published version, then the new one over it: one app must be left, the new one, and the user's books stay.
param(
    [Parameter(Mandatory)][string]$Previous,
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][string]$Version
)
$ErrorActionPreference = "Stop"
if ($env:RUNNER_ENVIRONMENT -ne "github-hosted") { throw "Run this check on a disposable GitHub-hosted Windows runner" }

function Invoke-Msi([string]$Action, [string]$File, [string]$Log) {
    $result = Start-Process msiexec.exe -ArgumentList "$Action `"$File`" /qn /norestart /l*v `"$Log`"" -Wait -PassThru
    if ($result.ExitCode -ne 0) { Get-Content -Tail 40 -LiteralPath $Log; throw "msiexec $Action returned $($result.ExitCode)" }
}

function Get-Installed {
    $keys = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
    @(Get-ItemProperty $keys -ErrorAction SilentlyContinue | Where-Object DisplayName -eq "HeOCR Proofreader")
}

function Get-AppVersion {
    $files = @("$env:LOCALAPPDATA\Programs", $env:ProgramFiles | Where-Object { Test-Path $_ } |
        ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File -Filter "__init__.py" -ErrorAction SilentlyContinue } |
        Where-Object { $_.Directory.Name -eq "heocr_proofreader" })
    @($files | ForEach-Object { if ((Get-Content -Raw -LiteralPath $_.FullName) -match '__version__ = "([^"]+)"') { $Matches[1] } })
}

$book = Join-Path $env:LOCALAPPDATA "HeOCR Proofreader\upgrade check"
New-Item -ItemType Directory -Path $book -Force | Out-Null
Set-Content -LiteralPath (Join-Path $book "book.json") -Value "{}"
Invoke-Msi "/i" $Previous "upgrade-1.log"
$before = @(Get-Installed)  # PowerShell makes a single value of a list with one entry.
"Before: $(($before | ForEach-Object { $_.DisplayVersion }) -join ', '), the app says $((Get-AppVersion) -join ', ')"
if ($before.Count -ne 1) { throw "Expected one installed app, found $($before.Count)" }
Invoke-Msi "/i" $Installer "upgrade-2.log"
$after = @(Get-Installed)
$found = @(Get-AppVersion)
"After: $(($after | ForEach-Object { $_.DisplayVersion }) -join ', '), the app says $($found -join ', ')"
if ($after.Count -ne 1) { throw "Expected one installed app after the upgrade, found $($after.Count)" }
if ($found.Count -ne 1 -or $found[0] -ne $Version) { throw "Expected only $Version, found: $($found -join ', ')" }
if (!(Test-Path -LiteralPath (Join-Path $book "book.json"))) { throw "The upgrade removed the user's folder" }
Invoke-Msi "/x" $Installer "upgrade-3.log"
if (Get-Installed) { throw "Uninstall left an entry" }
Remove-Item -LiteralPath $book -Recurse

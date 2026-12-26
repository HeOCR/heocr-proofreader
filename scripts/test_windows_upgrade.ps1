# Install a published version, then the new one over it, or after removing it: one app must be left, the new one, and the user's
# books stay, in the library's list too.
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

# The other way people update: remove the old version by hand, then install the new one. The books must be in the list.
function New-Book([string]$Library, [string]$Title) {
    $env:PYTHONPATH = "src"
    $env:PYTHONUTF8 = "1"
    python -c "import sys; from heocr_proofreader.store import Store; Store.create(sys.argv[1], sys.argv[2])" $Library $Title
    if ($LASTEXITCODE -ne 0) { throw "Could not make a book in $Library" }
}

function Get-Listed([string]$When) {
    $exe = @(Get-ChildItem -LiteralPath "$env:LOCALAPPDATA\Programs" -Filter "HeOCR Proofreader.exe" -File -Recurse)
    if ($exe.Count -ne 1) { throw "Expected one executable, found $($exe.Count)" }
    $report = Join-Path $env:RUNNER_TEMP "library-check.json"
    Remove-Item -LiteralPath $report -ErrorAction SilentlyContinue
    $env:HEOCR_PROOFREADER_WINDOW_CHECK = $report  # the hidden window, with the person's own settings and folders
    try {
        $app = Start-Process $exe[0].FullName -PassThru
        if (!$app.WaitForExit(180000)) { Stop-Process -Id $app.Id; throw "The app did not answer ($When)" }
    } finally { Remove-Item Env:HEOCR_PROOFREADER_WINDOW_CHECK }
    $found = Get-Content -Raw -Encoding utf8 -LiteralPath $report | ConvertFrom-Json
    if (!$found.ok) { throw "The window did not load ($When): $($found.problem)" }
    Write-Host "$When, the library lists: $($found.page.titles -join ', ')"
    @($found.page.titles)
}

function Assert-Listed([string]$When, [string]$Title) {
    $titles = @(Get-Listed $When)
    if ($titles.Count -ne 1 -or $titles[0] -ne $Title) { throw "$When, expected only '$Title', found: $($titles -join ', ')" }
}

$documents = Join-Path $env:USERPROFILE "Documents\HeOCR Proofreader"
$chosen = Join-Path $env:USERPROFILE "ספרים שלי"
$settings = Join-Path $env:LOCALAPPDATA "HeOCR Proofreader\settings.json"
if ((Test-Path -LiteralPath $documents) -or (Test-Path -LiteralPath $settings)) { throw "The runner already has books or settings" }
try {
    Invoke-Msi "/i" $Previous "remove-1.log"
    New-Book $documents "ספר במסמכים"
    Invoke-Msi "/x" $Previous "remove-2.log"
    if (Get-Installed) { throw "Removing the old version left an entry" }
    Invoke-Msi "/i" $Installer "remove-3.log"
    Assert-Listed "After removing the old version and installing the new one" "ספר במסמכים"

    # The same for someone who keeps the books in a folder of their choice.
    Invoke-Msi "/x" $Installer "remove-4.log"
    Invoke-Msi "/i" $Previous "remove-5.log"
    New-Book $chosen "ספר בתיקייה אחרת"
    New-Item -ItemType Directory -Path (Split-Path $settings) -Force | Out-Null
    @{ library = $chosen } | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $settings
    Invoke-Msi "/x" $Previous "remove-6.log"
    Invoke-Msi "/i" $Installer "remove-7.log"
    Assert-Listed "With a folder of their choice" "ספר בתיקייה אחרת"

    # Settings deleted by hand: back to the books in Documents, and the others are still on the disk.
    Remove-Item -LiteralPath $settings
    Assert-Listed "After the settings were deleted" "ספר במסמכים"
    if (!(Test-Path -LiteralPath (Join-Path $chosen "ספר בתיקייה אחרת.heocrbook\book.json"))) { throw "A book is gone" }
    Invoke-Msi "/x" $Installer "remove-8.log"
    if (!(Test-Path -LiteralPath (Join-Path $documents "ספר במסמכים.heocrbook\book.json"))) { throw "Uninstall removed a book" }
} finally {
    foreach ($folder in $documents, $chosen) { if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse } }
}

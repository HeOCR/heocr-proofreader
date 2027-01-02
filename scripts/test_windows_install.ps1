param(
    [Parameter(Mandatory)][string]$Installer,
    [switch]$AsUser
)
$ErrorActionPreference = "Stop"
$Installer = (Resolve-Path -LiteralPath $Installer).Path
$root = Split-Path -Parent $Installer

function Invoke-Msi([string]$Action, [string]$Log) {
    $result = Start-Process msiexec.exe -ArgumentList "$Action `"$Installer`" /qn /norestart /l*v `"$Log`"" -Wait -PassThru
    if ($result.ExitCode -ne 0) {
        Get-Content -Tail 40 -LiteralPath $Log
        throw "msiexec $Action returned $($result.ExitCode)"
    }
}

if ($AsUser) {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw "The test account is an administrator"
        }
        if ($identity.Name -notmatch '[\u0590-\u05ff]') { throw "Expected the Hebrew test account" }
        $output = Join-Path $root "report"
        $profile = [Environment]::GetFolderPath("UserProfile")
        if ($profile -notmatch '[֐-׿]') { throw "Expected a Hebrew user profile, got $profile" }
        $fixture = Join-Path $profile "ספר בדיקה עם רווחים"
        New-Item -ItemType Directory -Path $fixture | Out-Null
        # The library the walk chooses. A chosen folder that is missing is reported, not created.
        New-Item -ItemType Directory -Path (Join-Path $fixture "books") | Out-Null
        Copy-Item (Join-Path $root "scans") $fixture -Recurse
        $env:HEOCR_PROOFREADER_HOME = Join-Path $fixture "preferences"
        $env:HEOCR_PROOFREADER_WINDOW_CHECK = Join-Path $output "walk.json"
        $env:HEOCR_PROOFREADER_INSTALL_TEST = $fixture
        $localData = Join-Path $profile "AppData/Local"
        $programs = Join-Path $localData "Programs"
        Invoke-Msi "/i" (Join-Path $output "install.log")
        try {
            $exe = @(Get-ChildItem -LiteralPath $programs -Filter "HeOCR Proofreader.exe" -File -Recurse)
            if ($exe.Count -ne 1) { throw "Expected one executable in the user's Programs folder" }
            $temporary = Join-Path $fixture "temporary"
            New-Item -ItemType Directory -Path $temporary | Out-Null
            $appEnvironment = @{
                USERPROFILE = $profile
                LOCALAPPDATA = $localData
                APPDATA = Join-Path $profile "AppData/Roaming"
                TEMP = $temporary
                TMP = $temporary
            }
            $app = Start-Process $exe[0].FullName -Environment $appEnvironment -PassThru
            if (!$app.WaitForExit(900000)) {
                Stop-Process -Id $app.Id
                throw "The installed app walk timed out"
            }
            if (!(Test-Path -LiteralPath $env:HEOCR_PROOFREADER_WINDOW_CHECK)) {
                throw "No installed app report (exit $($app.ExitCode))"
            }
            if ($app.ExitCode -ne 0) { throw "The installed app walk failed" }
        } finally {
            Invoke-Msi "/x" (Join-Path $output "uninstall.log")
        }
        if (Test-Path -LiteralPath $exe[0].FullName) { throw "Uninstall left its executable behind" }
        if (!(Test-Path -LiteralPath (Join-Path $fixture "יצוא לבדיקה.docx"))) {
            throw "Uninstall removed the saved document"
        }
        $os = Get-CimInstance Win32_OperatingSystem
        @{
            os = $os.Caption
            build = $os.BuildNumber
            runnerMemoryBytes = [int64]$os.TotalVisibleMemorySize * 1024
            standardUser = $true
            hebrewUser = $true
            hebrewPathsWithSpaces = $true
            installedPerUser = $true
            uninstalled = $true
        } | ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $output "windows.json")
        exit 0
    } catch {
        $_ | Out-String | Set-Content -Encoding utf8 (Join-Path $root "report/error.txt")
        exit 1
    }
}

if ($env:RUNNER_ENVIRONMENT -ne "github-hosted") {
    throw "Run this installer check on a disposable GitHub-hosted Windows runner"
}

# The Server runner blocks unmanaged MSI installation for standard users by default.
# Set the client policy for this test only. The child remains a standard user.
$policy = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Installer"
$previous = Get-ItemPropertyValue -Path $policy -Name DisableMSI -ErrorAction SilentlyContinue
$policyChanged = $false
$name = "מגיה-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
$password = ConvertTo-SecureString ("Aa1!" + [guid]::NewGuid().ToString("N")) -AsPlainText -Force
$user = New-LocalUser -Name $name -Password $password
$work = Join-Path $env:PUBLIC ("HeOCR installer test " + $name)
$reports = "build/windows-install-test"
try {
    if (!(Test-Path $policy)) { New-Item -Path $policy -Force | Out-Null }
    New-ItemProperty -Path $policy -Name DisableMSI -PropertyType DWord -Value 0 -Force | Out-Null
    $policyChanged = $true
    $group = Get-LocalGroup -SID "S-1-5-32-545"
    if (!(Get-LocalGroupMember $group.Name | Where-Object SID -eq $user.SID)) {
        Add-LocalGroupMember -Group $group.Name -Member $user
    }
    New-Item -ItemType Directory -Path (Join-Path $work "report"), $reports | Out-Null
    icacls $work /grant "*$($user.SID.Value):(OI)(CI)M" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Unable to grant access to test inputs" }
    $staged = Join-Path $work "מתקין לבדיקה.msi"
    Copy-Item -LiteralPath $Installer -Destination $staged
    Copy-Item -LiteralPath $PSCommandPath -Destination $work
    Copy-Item -LiteralPath "tests/madeup/scans" -Destination $work -Recurse
    $child = Join-Path $work (Split-Path -Leaf $PSCommandPath)
    $credential = [pscredential]::new("$env:COMPUTERNAME\$name", $password)
    $powershell = (Get-Command pwsh).Source
    $process = Start-Process $powershell -Credential $credential -LoadUserProfile -WorkingDirectory $work `
        -ArgumentList "-NoLogo -NoProfile -NonInteractive -File `"$child`" -Installer `"$staged`" -AsUser" `
        -Wait -PassThru
    Copy-Item "$work/report/*" $reports
    Get-ChildItem $reports -Include *.json,error.txt -Recurse | ForEach-Object { Get-Content $_.FullName }
    if ($process.ExitCode -ne 0) { throw "Standard-user installation test failed" }
    if (!(Test-Path "$reports/windows.json")) { throw "No standard-user installation report" }
} finally {
    if ($policyChanged) {
        if ($null -eq $previous) { Remove-ItemProperty -Path $policy -Name DisableMSI }
        else { Set-ItemProperty -Path $policy -Name DisableMSI -Value $previous }
    }
    Remove-LocalUser -SID $user.SID
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse }
}

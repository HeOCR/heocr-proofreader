# One-shot Windows 11 client QA of the content served by the private draft.
$ErrorActionPreference = 'Stop'
$expectedName = 'HeOCR-Proofreader-0.1.0-beta.3-windows-x64.msi'
$expectedHash = 'e3456ac008529d35613a9296f979fee9370525b90005582673e56dec56c406c0'
$work = Join-Path $env:RUNNER_TEMP 'proofreader-consumer'
$report = Join-Path $work 'report'
$download = Join-Path $work 'downloads'
New-Item -ItemType Directory -Path $report, $download | Out-Null
$os = Get-CimInstance Win32_OperatingSystem
$run = [ordered]@{
    os = $os.Caption
    build = $os.BuildNumber
    architecture = $os.OSArchitecture
    session = (Get-Process -Id $PID).SessionId
    downloadMethod = 'Draft asset HTTPS download and Windows Internet zone marking'
    smartScreen = $false
    attachmentWarning = $false
    installerOpened = $false
    dialogLabels = @()
}

function Save-Report {
    $run | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 "$report\consumer.json"
}

try {
    if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $os.ProductType -ne 1 -or $run.session -eq 0) {
        throw 'Expected a fresh interactive GitHub-hosted Windows client image'
    }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $policy = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\System'
    $previous = Get-ItemProperty $policy -ErrorAction SilentlyContinue
    $run.previousSmartScreenPolicy = $previous.EnableSmartScreen
    if (!$previous.EnableSmartScreen) {
        # Exercise Warn on this disposable VM if the image did not set a SmartScreen policy.
        if (!(Test-Path $policy)) { New-Item -Path $policy -Force | Out-Null }
        New-ItemProperty $policy -Name EnableSmartScreen -PropertyType DWord -Value 1 -Force | Out-Null
        New-ItemProperty $policy -Name ShellSmartScreenLevel -PropertyType String -Value Warn -Force | Out-Null
    }
    $run.smartScreenPolicy = (Get-ItemProperty $policy).EnableSmartScreen
    $run.shellSmartScreenLevel = (Get-ItemProperty $policy).ShellSmartScreenLevel
    Save-Report

    $urlFile = Join-Path $env:RUNNER_TEMP 'proofreader-asset-url.txt'
    $url = [IO.File]::ReadAllText($urlFile)
    Remove-Item -LiteralPath $urlFile
    $curlConfig = Join-Path $work 'download.cfg'
    [IO.File]::WriteAllText($curlConfig, ('url = "' + $url + '"'))
    $msi = Join-Path $download $expectedName
    try {
        & curl.exe --disable --fail --silent --show-error --location --max-time 150 --proto '=https' --proto-redir '=https' --output "$msi" --config "$curlConfig"
        if ($LASTEXITCODE -ne 0) { throw 'The draft HTTPS download did not complete' }
    } finally {
        Remove-Item -LiteralPath $curlConfig
    }
    $run.sha256 = (Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($run.sha256 -ne $expectedHash) { throw 'Downloaded MSI SHA-256 differs from the approved file' }
    $run.signature = (Get-AuthenticodeSignature -LiteralPath $msi).Status.ToString()
    if ($run.signature -ne 'NotSigned') { throw 'Expected the approved unsigned MSI' }
    Set-Content -Encoding Ascii -LiteralPath $msi -Stream Zone.Identifier -Value '[ZoneTransfer]', 'ZoneId=3'
    $zone = Get-Content -LiteralPath $msi -Stream Zone.Identifier
    $run.internetZone = [bool]($zone -match '^ZoneId=3$')
    if (!$run.internetZone) { throw 'Cannot set the Internet zone for the installer' }
    Save-Report
    Write-Host 'Verified the downloaded unsigned MSI and its Internet zone mark.'

    $observer = Join-Path $PSScriptRoot 'qa_windows_trust.ps1'
    $reportPath = Join-Path $report 'consumer.json'
    $powershell = Join-Path $PSHOME 'powershell.exe'
    $action = New-ScheduledTaskAction -Execute $powershell -Argument "-NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File `"$observer`" -Msi `"$msi`" -ReportPath `"$reportPath`""
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $task = 'HeOCRProofreaderTrust-' + [guid]::NewGuid().ToString('N')
    Register-ScheduledTask -TaskName $task -Action $action -Principal $principal | Out-Null
    try {
        Start-ScheduledTask -TaskName $task
        $until = (Get-Date).AddSeconds(185)
        while (!(Test-Path "$report\observer-done.txt") -and (Get-Date) -lt $until) { Start-Sleep -Seconds 1 }
        $run = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
        if (!(Test-Path "$report\observer-done.txt")) {
            $taskResult = (Get-ScheduledTaskInfo -TaskName $task).LastTaskResult
            throw "Interactive trust observer did not finish (task result $taskResult)"
        }
        if (!$run.installerOpened) { throw 'Windows did not open the MSI wizard through its normal trust path' }
    } finally {
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
    }
} finally {
    Save-Report
    Get-Content -LiteralPath "$report\consumer.json"
}

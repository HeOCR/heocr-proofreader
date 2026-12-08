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

function Child-Windows {
    [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
        [System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition)
}

function Dialog-Controls($window) {
    $window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
}

function Invoke-Label($controls, [string]$label) {
    foreach ($control in $controls) {
        if ($control.Current.Name -notmatch $label -or !$control.Current.IsEnabled) { continue }
        $pattern = $null
        if ($control.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
            $pattern.Invoke()
            return $true
        }
    }
    return $false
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

    # Call Explorer asynchronously, so the observer can see the shell's trust dialog.
    $launch = Join-Path $work 'open-installer.ps1'
    $quotedMSI = "'" + $msi.Replace("'", "''") + "'"
    [IO.File]::WriteAllText($launch, "(New-Object -ComObject Shell.Application).ShellExecute($quotedMSI, '', '', 'open', 1)")
    Start-Process "$PSHOME\powershell.exe" -WindowStyle Hidden -ArgumentList "-NoProfile -File `"$launch`""
    $until = (Get-Date).AddSeconds(75)
    while ((Get-Date) -lt $until -and !$run.installerOpened) {
        foreach ($window in (Child-Windows)) {
            $title = $window.Current.Name
            $owner = Get-Process -Id $window.Current.ProcessId -ErrorAction SilentlyContinue
            if ($owner.ProcessName -ne 'smartscreen' -and $title -notmatch 'SmartScreen|Windows protected your PC|Open File - Security Warning|HeOCR Proofreader') { continue }
            $controls = Dialog-Controls $window
            $labels = @($controls | ForEach-Object { $_.Current.Name } | Where-Object { $_ -and $_ -match 'SmartScreen|Windows protected your PC|unrecognized|Unknown Publisher|Run anyway|More info|Do not run|Setup Wizard|HeOCR Proofreader' })
            $run.dialogLabels = @($run.dialogLabels + @($title) + $labels | Where-Object { $_ } | Select-Object -Unique)
            if ($owner.ProcessName -eq 'smartscreen' -or $title -match 'SmartScreen|Windows protected your PC') {
                if ($title -match 'Windows protected your PC' -or $labels -match 'Windows protected your PC|unrecognized|Run anyway') {
                    $run.smartScreen = $true
                    Save-Report
                    if (Invoke-Label $controls '^Run anyway$') { continue }
                    [void](Invoke-Label $controls '^More info$')
                }
            } elseif ($title -match 'Open File - Security Warning') {
                $run.attachmentWarning = $true
                Save-Report
                [void](Invoke-Label $controls '^(&)?Run$')
            } elseif ($owner.ProcessName -eq 'msiexec' -and $title -match 'HeOCR Proofreader') {
                $run.installerOpened = $true
                [void](Invoke-Label $controls '^(&)?Cancel$')
            }
        }
        Start-Sleep -Milliseconds 550
    }
    foreach ($window in (Child-Windows)) {
        if ($window.Current.Name -match 'Windows Installer|HeOCR Proofreader') {
            [void](Invoke-Label (Dialog-Controls $window) '^(&)?Yes$')
        }
    }
    if (!$run.installerOpened) { throw 'Windows did not open the MSI wizard through its normal trust path' }
} finally {
    Save-Report
    Get-Content -LiteralPath "$report\consumer.json"
}

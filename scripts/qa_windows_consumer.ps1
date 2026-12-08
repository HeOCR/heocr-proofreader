# One-shot Windows 11 client QA. Use Edge's normal downloads and Windows' normal trust UI.
$ErrorActionPreference = 'Stop'
$expectedName = 'HeOCR-Proofreader-0.1.0-beta.3-windows-x64.msi'
$expectedHash = 'e3456ac008529d35613a9296f979fee9370525b90005582673e56dec56c406c0'
$work = Join-Path $env:RUNNER_TEMP 'proofreader-consumer'
$download = Join-Path $work 'downloads'
$report = Join-Path $work 'report'
$profile = Join-Path $work 'edge'
New-Item -ItemType Directory -Path $report, $download, "$profile\Default" | Out-Null
$os = Get-CimInstance Win32_OperatingSystem
$run = [ordered]@{
    os = $os.Caption
    build = $os.BuildNumber
    architecture = $os.OSArchitecture
    session = (Get-Process -Id $PID).SessionId
    explorerSessions = @((Get-Process explorer -ErrorAction SilentlyContinue).SessionId)
    smartScreenPolicy = (Get-ItemProperty 'HKLM:\Software\Policies\Microsoft\Windows\System' -ErrorAction SilentlyContinue).EnableSmartScreen
    smartScreenSetting = (Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Explorer' -ErrorAction SilentlyContinue).SmartScreenEnabled
    smartScreen = $false
    attachmentWarning = $false
    edgeWarning = @()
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
        try {
            $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            return $true
        } catch [System.InvalidOperationException] { continue }
    }
    return $false
}

try {
    if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $os.ProductType -ne 1) {
        throw 'Expected a fresh hosted Windows client image'
    }
    if ($run.session -eq 0) { throw 'The runner has no interactive Windows session' }
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $urlFile = Join-Path $env:RUNNER_TEMP 'proofreader-asset-url.txt'
    $url = [IO.File]::ReadAllText($urlFile)
    Remove-Item -LiteralPath $urlFile
    $settings = @{ download = @{ default_directory = $download; prompt_for_download = $false; directory_upgrade = $true } }
    [IO.File]::WriteAllText("$profile\Default\Preferences", ($settings | ConvertTo-Json -Depth 4))
    $edgeBin = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
    if (!(Test-Path $edgeBin)) { $edgeBin = Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe' }
    $edgeArgs = @('--no-first-run', '--no-default-browser-check', "--user-data-dir=`"$profile`"", "`"$url`"")
    $edge = Start-Process $edgeBin -ArgumentList $edgeArgs -PassThru
    $msi = Join-Path $download $expectedName
    $until = (Get-Date).AddSeconds(55)
    $inspectAt = (Get-Date).AddSeconds(18)
    $openedDownloads = $false
    while (!(Test-Path -LiteralPath $msi) -and (Get-Date) -lt $until) {
        if ((Get-Date) -ge $inspectAt) {
            if (!$openedDownloads) {
                Start-Process $edgeBin -ArgumentList @("--user-data-dir=`"$profile`"", 'edge://downloads/all')
                $openedDownloads = $true
            }
            foreach ($window in (Child-Windows)) {
                if ($window.Current.Name -notmatch 'Downloads.*Microsoft Edge') { continue }
                $controls = Dialog-Controls $window
                $labels = @($controls | ForEach-Object { $_.Current.Name } | Where-Object { $_ })
                if (!($labels -match [regex]::Escape($expectedName))) { continue }
                $warning = @($labels -match 'isn.?t commonly downloaded|make sure you trust|keep anyway')
                if (!$warning) { continue }
                $run.edgeWarning = @($run.edgeWarning + $warning | Select-Object -Unique)
                Save-Report
                if (Invoke-Label $controls '^Keep anyway$') { continue }
                [void](Invoke-Label $controls '^Keep$')
            }
        }
        Start-Sleep -Seconds 2
    }
    if (Test-Path -LiteralPath $msi) {
        $run.downloadMethod = 'Edge download'
        $edge.CloseMainWindow() | Out-Null
    } else {
        $edge.CloseMainWindow() | Out-Null
        $run.downloadMethod = 'Draft HTTPS download with explicit Internet zone marking'
        $fallback = Join-Path $work $expectedName
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $fallback -TimeoutSec 90
        } catch {
            throw 'The authenticated HTTPS download did not complete'
        }
        Move-Item -LiteralPath $fallback -Destination $msi
        Set-Content -Encoding Ascii -LiteralPath $msi -Stream Zone.Identifier -Value '[ZoneTransfer]', 'ZoneId=3'
    }
    $run.sha256 = (Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($run.sha256 -ne $expectedHash) { throw 'Downloaded MSI SHA-256 differs from the approved file' }
    $run.signature = (Get-AuthenticodeSignature -LiteralPath $msi).Status.ToString()
    if ($run.signature -ne 'NotSigned') { throw 'Expected the approved unsigned MSI' }
    $zone = Get-Content -LiteralPath $msi -Stream Zone.Identifier -ErrorAction SilentlyContinue
    $run.internetZone = [bool]($zone -match '^ZoneId=3$')
    if (!$run.internetZone) { throw 'Edge did not apply the Internet zone marking' }
    Save-Report
    Write-Host "Downloaded and verified the unsigned Internet-marked installer via $($run.downloadMethod)"
    # ShellExecute can wait for the trust dialog. A separate launcher keeps this observer running.
    $launch = Join-Path $work 'open-installer.ps1'
    $quotedMSI = "'" + $msi.Replace("'", "''") + "'"
    [IO.File]::WriteAllText($launch, "Start-Process -FilePath $quotedMSI")
    Start-Process "$PSHOME\powershell.exe" -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$launch`""
    $until = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $until -and !$run.installerOpened) {
        foreach ($window in (Child-Windows)) {
            $title = $window.Current.Name
            $owner = Get-Process -Id $window.Current.ProcessId -ErrorAction SilentlyContinue
            if ($owner.ProcessName -ne 'smartscreen' -and $title -notmatch 'SmartScreen|Windows protected your PC|Open File - Security Warning|HeOCR Proofreader') { continue }
            $controls = Dialog-Controls $window
            $labels = @($controls | ForEach-Object { $_.Current.Name } | Where-Object { $_ -and $_ -match 'SmartScreen|Windows protected your PC|unrecognized|Unknown Publisher|Run anyway|More info|Do not run|Setup Wizard|HeOCR Proofreader' })
            $run.dialogLabels = @($run.dialogLabels + @($title) + $labels | Where-Object { $_ } | Select-Object -Unique)
            if ($owner.ProcessName -eq 'smartscreen' -or $title -match 'SmartScreen|Windows protected your PC') {
                if ($labels -match 'Windows protected your PC|unrecognized|Run anyway') {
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
                Save-Report
                [void](Invoke-Label $controls '^(&)?Cancel$')
            }
        }
        Start-Sleep -Milliseconds 500
    }
    if (!$run.installerOpened) { throw 'Windows did not open the MSI wizard through its normal trust path' }
    foreach ($window in (Child-Windows)) {
        if ($window.Current.Name -match 'Windows Installer|HeOCR Proofreader') {
            [void](Invoke-Label (Dialog-Controls $window) '^(&)?Yes$')
        }
    }
} finally {
    Save-Report
    Get-Content -LiteralPath "$report\consumer.json"
}

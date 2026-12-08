param([Parameter(Mandatory)][string]$Msi, [Parameter(Mandatory)][string]$ReportPath)
$ErrorActionPreference = 'Stop'
$report = Split-Path -Parent $ReportPath
$run = Get-Content -LiteralPath $ReportPath -Raw | ConvertFrom-Json
$run | Add-Member -NotePropertyName deviceSetup -NotePropertyValue @() -Force
$run | Add-Member -NotePropertyName desktopWindows -NotePropertyValue @() -Force
$run | Add-Member -NotePropertyName interactiveObserverSession -NotePropertyValue (Get-Process -Id $PID).SessionId -Force
$run | Add-Member -NotePropertyName observerUserInteractive -NotePropertyValue ([Environment]::UserInteractive) -Force
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing

function Save-Report {
    $run | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 -LiteralPath $ReportPath
}

function Save-Screen([string]$name) {
    try {
        $screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bitmap = New-Object Drawing.Bitmap $screen.Width,$screen.Height
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.CopyFromScreen($screen.Location, [Drawing.Point]::Empty, $screen.Size)
            $bitmap.Save((Join-Path $report $name), [Drawing.Imaging.ImageFormat]::Png)
        } finally {
            $graphics.Dispose()
            $bitmap.Dispose()
        }
    } catch {
        $run | Add-Member -NotePropertyName screenshotStatus -NotePropertyValue 'Desktop capture unavailable' -Force
    }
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
        if ($control.TryGetCurrentPattern([System.Windows.Automation.LegacyIAccessiblePattern]::Pattern, [ref]$pattern)) {
            $pattern.DoDefaultAction()
            return $true
        }
    }
    return $false
}

# The Windows 11 hosted image can start at the device privacy wizard. Complete
# the normal wizard with optional privacy toggles off before invoking Explorer.
function Complete-DeviceSetup {
    $until = (Get-Date).AddSeconds(55)
    do {
        $setup = @((Child-Windows) | Where-Object { $_.Current.Name -eq 'Microsoft account' })
        if (!$setup) { return }
        foreach ($window in $setup) {
            $controls = Dialog-Controls $window
            $names = @($controls | ForEach-Object { $_.Current.Name } | Where-Object { $_ })
            $run.deviceSetup = @($run.deviceSetup + ($names -match 'privacy settings|Location|Inking|typing|Diagnostic data|Tailored|Advertising|Next|Accept|Skip|Not now|No thanks') | Select-Object -Unique)
            Save-Report
            if ($names -match 'privacy settings for your device') {
                foreach ($control in $controls) {
                    $toggle = $null
                    if ($control.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$toggle) -and
                        $toggle.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On) {
                        $toggle.Toggle()
                    }
                }
                if (Invoke-Label $controls '^Accept$') { continue }
                [void](Invoke-Label $controls '^Next$')
            } else {
                [void](Invoke-Label $controls '^(Skip for now|Not now|No thanks|Remind me later|Continue with limited setup)$')
            }
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $until)
    Save-Screen 'device-setup-blocked.png'
    throw 'The Windows first-run device setup still covers the desktop'
}

try {
    Complete-DeviceSetup
    $quotedMSI = "'" + $msi.Replace("'", "''") + "'"
    $command = "(New-Object -ComObject Shell.Application).ShellExecute($quotedMSI, '', '', 'open', 1)"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    Start-Process "$PSHOME\powershell.exe" -WindowStyle Hidden -ArgumentList "-NoProfile -EncodedCommand $encoded"
    $started = Get-Date
    $snapshotAt = $started.AddSeconds(8)
    $until = $started.AddSeconds(70)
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
        if ($snapshotAt -and (Get-Date) -gt $snapshotAt) {
            $snapshotAt = $null
            Save-Screen 'trust-desktop.png'
            $run.desktopWindows = @((Child-Windows) | ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -Unique)
        }
        Start-Sleep -Milliseconds 550
    }
    foreach ($window in (Child-Windows)) {
        if ($window.Current.Name -match 'Windows Installer|HeOCR Proofreader') {
            [void](Invoke-Label (Dialog-Controls $window) '^(&)?Yes$')
        }
    }
    if (!$run.installerOpened) { Save-Screen 'trust-timeout.png' }
} catch {
    $run | Add-Member -NotePropertyName observerError -NotePropertyValue $_.Exception.Message -Force
} finally {
    Save-Report
    Set-Content -LiteralPath (Join-Path $report 'observer-done.txt') -Value 'done'
}

param([Parameter(Mandatory)][string]$Msi, [Parameter(Mandatory)][string]$ReportPath)
$ErrorActionPreference = 'Stop'
$report = Split-Path -Parent $ReportPath
$run = Get-Content -LiteralPath $ReportPath -Raw | ConvertFrom-Json
$run | Add-Member -NotePropertyName smartScreenContinued -NotePropertyValue $false -Force
$run | Add-Member -NotePropertyName deviceSetup -NotePropertyValue @() -Force
$run | Add-Member -NotePropertyName desktopWindows -NotePropertyValue @() -Force
$run | Add-Member -NotePropertyName interactiveObserverSession -NotePropertyValue (Get-Process -Id $PID).SessionId -Force
$run | Add-Member -NotePropertyName observerUserInteractive -NotePropertyValue ([Environment]::UserInteractive) -Force
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
public static class ConsumerTestMouse {
    [DllImport("user32.dll")] public static extern System.IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void mouse_event(int flags, int x, int y, int data, System.UIntPtr extra);
    public static void Click(int x, int y) {
        if (!SetCursorPos(x, y)) return;
        mouse_event(2, 0, 0, 0, System.UIntPtr.Zero);
        System.Threading.Thread.Sleep(45);
        mouse_event(4, 0, 0, 0, System.UIntPtr.Zero);
    }
}
'@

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
        $point = New-Object Windows.Point
        if ($control.TryGetClickablePoint([ref]$point)) {
            [ConsumerTestMouse]::Click([int]$point.X, [int]$point.Y)
            return $true
        }
    }
    return $false
}

function Is-SetupBlue($color) {
    return ($color.R -lt 30 -and $color.G -gt 80 -and $color.G -lt 145 -and $color.B -gt 170)
}

function Click-DevicePrivacyPage {
    $screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    if ($screen.Width -ne 1024 -or $screen.Height -ne 768) { return $false }
    $bitmap = New-Object Drawing.Bitmap 1024,768
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    try {
        $graphics.CopyFromScreen($screen.Location, [Drawing.Point]::Empty, $screen.Size)
        # The Cloud Experience Host's web content has no accessibility children on this runner.
        # Match the privacy heading and the fixed primary button before any mouse input.
        $heading = @(550,118,694,118,814,118,874,118,622,122,874,122,706,126,862,126,550,154)
        for ($i = 0; $i -lt $heading.Count; $i += 2) {
            $pixel = $bitmap.GetPixel($heading[$i], $heading[$i + 1])
            if ($pixel.R -gt 65 -or $pixel.G -gt 65 -or $pixel.B -gt 65) { return $false }
        }
        $button = $bitmap.GetPixel(900, 656)
        if ($button.R -gt 30 -or $button.B -lt 105 -or $button.B -lt ($button.G + 45)) { return $false }
        $switches = @()
        $start = 0
        for ($y = 250; $y -lt 625; $y++) {
            $blue = (Is-SetupBlue ($bitmap.GetPixel(556, $y))) -and (Is-SetupBlue ($bitmap.GetPixel(569, $y)))
            if ($blue -and !$start) { $start = $y }
            if ($blue -or !$start) { continue }
            if (($y - $start) -ge 10 -and ($y - $start) -le 20) { $switches += [int](($y + $start) / 2) }
            $start = 0
        }
        if ($switches.Count -gt 4) { return $false }
        if ($switches.Count) {
            [ConsumerTestMouse]::Click(569, $switches[0])
        } else {
            [ConsumerTestMouse]::Click(872, 656)
        }
        return $true
    } finally {
        $graphics.Dispose()
        $bitmap.Dispose()
    }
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
            } elseif (Click-DevicePrivacyPage) {
                $run.deviceSetup = @($run.deviceSetup + 'Completed a matched Windows device privacy page with visible optional switches off')
                Save-Report
            } else {
                [void](Invoke-Label $controls '^(Skip for now|Not now|No thanks|Remind me later|Continue with limited setup)$')
            }
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $until)
    Save-Screen 'device-setup-blocked.png'
    throw 'The Windows first-run device setup still covers the desktop'
}

function Open-VisualSmartScreen {
    if ($run.smartScreenContinued) { return }
    $screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    if ($screen.Width -ne 1024 -or $screen.Height -ne 768) { return }
    $bitmap = New-Object Drawing.Bitmap 1024,768
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    try {
        $graphics.CopyFromScreen($screen.Location, [Drawing.Point]::Empty, $screen.Size)
        $blue = $bitmap.GetPixel(280, 470)
        if ($blue.R -gt 20 -or $blue.G -lt 85 -or $blue.G -gt 120 -or $blue.B -lt 175) { return }
        $title = @(327,124,327,130,387,132,447,134,591,134,489,136,327,140,273,142,423,142,459,144)
        for ($i = 0; $i -lt $title.Count; $i += 2) {
            $pixel = $bitmap.GetPixel($title[$i], $title[$i + 1])
            if ($pixel.R -lt 205 -or $pixel.G -lt 205 -or $pixel.B -lt 205) { return }
        }
        $run.smartScreen = $true
        $run.dialogLabels = @($run.dialogLabels + 'Windows protected your PC' + 'Microsoft Defender SmartScreen' | Select-Object -Unique)
        $part = $bitmap.Clone([Drawing.Rectangle]::new(246, 94, 532, 500), $bitmap.PixelFormat)
        try {
            if (!(Test-Path "$report\smartscreen.png")) {
                $part.Save("$report\smartscreen.png", [Drawing.Imaging.ImageFormat]::Png)
                Save-Report
                [ConsumerTestMouse]::Click(299, 223)
                return
            }
            # More info exposes a second light button to the left of Don't run.
            $buttons = @()
            $start = 0
            for ($x = 510; $x -lt 765; $x++) {
                $color = $bitmap.GetPixel($x, 537)
                $light = $color.R -gt 205 -and $color.G -gt 205 -and $color.B -gt 205
                if ($light -and !$start) { $start = $x }
                if ($light -or !$start) { continue }
                if (($x - $start) -ge 65 -and ($x - $start) -le 125) { $buttons += [int](($x + $start) / 2) }
                $start = 0
            }
            if ($buttons.Count -eq 2) {
                $part.Save("$report\smartscreen-more-info.png", [Drawing.Imaging.ImageFormat]::Png)
                [ConsumerTestMouse]::Click($buttons[0], 550)
                $run.smartScreenContinued = $true
                Save-Report
            }
        } finally {
            $part.Dispose()
        }
    } finally {
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}

function Open-DownloadedInstaller {
    [Windows.Forms.SendKeys]::SendWait('{ESC}')
    $select = '/select,"' + $msi + '"'
    Start-Process (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList $select
    $file = [regex]::Escape([IO.Path]::GetFileNameWithoutExtension($msi))
    $until = (Get-Date).AddSeconds(24)
    while ((Get-Date) -lt $until) {
        foreach ($window in (Child-Windows)) {
            $owner = Get-Process -Id $window.Current.ProcessId -ErrorAction SilentlyContinue
            if ($owner.ProcessName -ne 'explorer' -or $window.Current.Name -notmatch '^downloads') { continue }
            $controls = Dialog-Controls $window
            foreach ($control in $controls) {
                if ($control.Current.Name -notmatch "^$file(?:\.msi)?$") { continue }
                $pattern = $null
                if ($control.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
                    $pattern.Invoke()
                    return
                }
                if ([ConsumerTestMouse]::GetForegroundWindow().ToInt64() -eq $window.Current.NativeWindowHandle) {
                    if ($control.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
                        $pattern.Select()
                        [Windows.Forms.SendKeys]::SendWait('{ENTER}')
                        return
                    }
                }
            }
        }
        Start-Sleep -Milliseconds 600
    }
    Save-Screen 'explorer-launch-blocked.png'
    throw 'Explorer did not expose the selected release MSI'
}

try {
    Complete-DeviceSetup
    Open-DownloadedInstaller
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
        if (!$run.installerOpened) { Open-VisualSmartScreen }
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

# Wait for the maintainer's signature of a file this run built, attach it, and check the result.
# scripts/sign_windows.py puts it on the branch signing/RUN-ATTEMPT. The branch needs no trust of its own: a
# signature that is not ours, or was made for other bytes, fails the check. No key or login is ever on this machine.
param([Parameter(Mandatory)][string]$File, [Parameter(Mandatory)][ValidateSet('exe', 'msi')][string]$Kind,
      [Parameter(Mandatory)][string]$Signer, [int]$Minutes = 90)
$ErrorActionPreference = 'Stop'
$jsign = Join-Path $env:RUNNER_TEMP 'jsign.jar'
if (!(Test-Path -LiteralPath $jsign)) {
    Invoke-WebRequest 'https://github.com/ebourg/jsign/releases/download/7.7/jsign-7.7.jar' -OutFile $jsign
}
if ((Get-FileHash -LiteralPath $jsign -Algorithm SHA256).Hash -ne '61045bff112a523422fc0a8aa90b45c3606666608ad07b180809adc25dea4db1') {
    throw 'Unexpected jsign download'
}
$java = Join-Path $(if ($env:JAVA_HOME_21_X64) { $env:JAVA_HOME_21_X64 } else { $env:JAVA_HOME }) 'bin/java'
$branch = "signing/$env:GITHUB_RUN_ID-$env:GITHUB_RUN_ATTEMPT"
$file = (Resolve-Path -LiteralPath $File).Path
Write-Output "::notice title=Waiting for the $Kind signature::python3 scripts/sign_windows.py $env:GITHUB_RUN_ID"
$until = (Get-Date).AddMinutes($Minutes)
$content = $null
while (!$content) {
    # "Not found" is the normal answer until the signature arrives; other failures are retried until the time is up.
    $content = gh api "repos/$env:GITHUB_REPOSITORY/contents/$Kind.sig?ref=$branch" --jq .content 2>$null
    if ($LASTEXITCODE -ne 0) { $content = $null }
    if (!$content) {
        if ((Get-Date) -gt $until) { throw "No signature for the $Kind arrived in $Minutes minutes" }
        Start-Sleep -Seconds 10
    }
}
$global:LASTEXITCODE = 0
[IO.File]::WriteAllBytes("$file.sig", [Convert]::FromBase64String(($content -join '')))
& $java -jar $jsign --detached $file
if ($LASTEXITCODE -ne 0) { throw "The signature could not be attached to $file" }
Remove-Item -LiteralPath "$file.sig"
$thumbprint = & "$PSScriptRoot/check_windows_signature.ps1" -File $file -Signer $Signer
Write-Output "Signed: $file ($thumbprint)"

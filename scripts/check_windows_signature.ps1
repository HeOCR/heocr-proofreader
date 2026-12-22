# Accept a file only with a valid signature, by the expected signer, with a timestamp. Returns the
# certificate's thumbprint. Without a timestamp the signature would stop being valid when the certificate expires.
param([Parameter(Mandatory)][string]$File, [Parameter(Mandatory)][string]$Signer)
$ErrorActionPreference = 'Stop'
$sig = Get-AuthenticodeSignature -LiteralPath $File
if ($sig.Status -ne 'Valid' -or !$sig.SignerCertificate.Thumbprint) {
    throw "Missing or invalid Authenticode signature on ${File}: $($sig.Status)"
}
$name = $sig.SignerCertificate.GetNameInfo('SimpleName', $false)
if ($name -cne $Signer) { throw "Unexpected signer of ${File}: '$name'" }
if (!$sig.TimeStamperCertificate) { throw "The signature on $File has no timestamp" }
return $sig.SignerCertificate.Thumbprint

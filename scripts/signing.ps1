# Authenticode signing of the exe and the installer with the project's own (self-signed) certificate.
#
#   scripts\signing.ps1 -New -Keys <folder>   once, on the owner's machine: makes mozok_codesign.p12 + .p12.pass there
#   scripts\signing.ps1 -Upload -Keys <folder> hands both to GitHub as repository secrets (needs gh, signed in)
#   scripts\signing.ps1 -Setup                in CI: takes the certificate from MOZOK_CODESIGN_P12 (base64) and
#                                             MOZOK_CODESIGN_P12_PASS and writes the Tauri config that signs with it
#   scripts\signing.ps1 -Setup -Throwaway     the same with a certificate made on the spot (to test the packaging)
#   scripts\signing.ps1 -Install <setup.exe>  in CI: installs it silently and checks all three signed files
#
# No certificate: nothing is signed, the build goes on as before. Nothing secret is printed.
# A self-signed certificate does not stop the SmartScreen warning: it only lets people see that two installers
# come from the same hands and that a file was not changed on the way.
param([switch]$New, [switch]$Upload, [string]$Keys, [switch]$Setup, [switch]$Throwaway, [string]$Install, [string[]]$Check)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$conf = Join-Path $root "app\src-tauri\target\signing.conf.json"

function New-MozokCertificate([int]$Years) {
    New-SelfSignedCertificate -Type CodeSigningCert -Subject "CN=Mozok (self-signed), O=V-Plum" -KeyAlgorithm RSA -KeyLength 3072 `
        -HashAlgorithm SHA256 -KeyExportPolicy Exportable -CertStoreLocation Cert:\CurrentUser\My -NotAfter (Get-Date).AddYears($Years)
}

if ($New) {
    if (-not $Keys -or -not (Test-Path $Keys -PathType Container)) { throw "-Keys: an existing folder outside the repository" }
    $p12 = Join-Path $Keys "mozok_codesign.p12"
    if ((Test-Path $p12) -or (Test-Path "$p12.pass")) { throw "$p12 already exists: a new certificate would replace the known one" }
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create(); $rng.GetBytes($bytes); $rng.Dispose()
    $pass = [Convert]::ToBase64String($bytes)
    $cert = New-MozokCertificate 10
    try {
        Export-PfxCertificate -Cert $cert -FilePath $p12 -Password (ConvertTo-SecureString $pass -AsPlainText -Force) | Out-Null
        [IO.File]::WriteAllText("$p12.pass", $pass)
    } finally {
        Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)" -DeleteKey
        Remove-Item "Cert:\CurrentUser\CA\$($cert.Thumbprint)" -ErrorAction SilentlyContinue      # Windows leaves a public copy there
    }
    "Certificate: $p12"
    "SHA-1 thumbprint (public, goes to the README): $($cert.Thumbprint)"
}

if ($Upload) {
    $p12 = Join-Path $Keys "mozok_codesign.p12"
    [Convert]::ToBase64String([IO.File]::ReadAllBytes($p12)) | gh secret set MOZOK_CODESIGN_P12 --repo V-Plum/mozok
    if ($LASTEXITCODE) { throw "gh did not take the certificate" }
    [IO.File]::ReadAllText("$p12.pass") | gh secret set MOZOK_CODESIGN_P12_PASS --repo V-Plum/mozok
    if ($LASTEXITCODE) { throw "gh did not take the password" }
}

if (($Setup -or $Install) -and -not $env:GITHUB_ACTIONS) { throw "only for CI: it leaves a certificate or an installed Mozok on the machine" }

if ($Setup) {
    if (Test-Path $conf) { Remove-Item $conf }
    if ($Throwaway) {
        $cert = New-MozokCertificate 1
    } elseif ($env:MOZOK_CODESIGN_P12) {
        $file = Join-Path ([IO.Path]::GetTempPath()) ("mozok-" + [Guid]::NewGuid() + ".p12")
        try {
            [IO.File]::WriteAllBytes($file, [Convert]::FromBase64String($env:MOZOK_CODESIGN_P12))
            $cert = Import-PfxCertificate -FilePath $file -CertStoreLocation Cert:\CurrentUser\My `
                -Password (ConvertTo-SecureString $env:MOZOK_CODESIGN_P12_PASS -AsPlainText -Force)
        } finally { if (Test-Path $file) { Remove-Item $file -Force } }
    }
    $arg = ""
    if ($cert) {
        New-Item -ItemType Directory -Force (Split-Path $conf) | Out-Null
        $json = @{ bundle = @{ windows = @{ certificateThumbprint = $cert.Thumbprint; digestAlgorithm = "sha256"
                                            timestampUrl = "http://timestamp.digicert.com"; tsp = $true } } } | ConvertTo-Json -Depth 5
        [IO.File]::WriteAllText($conf, $json)          # no BOM: Tauri would not read it
        $arg = "--config src-tauri/target/signing.conf.json"
        "Signing with $($cert.Thumbprint)"
    } else {
        "::warning::No code signing certificate: the exe and the installer will not be signed"
    }
    if ($env:GITHUB_OUTPUT) { [IO.File]::AppendAllText($env:GITHUB_OUTPUT, "args=$arg`n") }
}

if ($Install) {
    $file = @(Get-ChildItem $Install -File)
    if ($file.Count -ne 1) { throw "expected one installer, found $($file.Count): $Install" }
    $p = Start-Process $file[0].FullName -ArgumentList /S -PassThru
    if (-not $p.WaitForExit(300000)) { throw "the installer is still running after 5 minutes" }
    if ($p.ExitCode) { throw "the installer failed: $($p.ExitCode)" }
    # uninstall.exe too: NSIS ignores a failure to sign it, so a green build proves nothing about it
    $dir = Join-Path $env:LOCALAPPDATA "Mozok"
    if (Test-Path $conf) { $Check = $file[0].FullName, (Join-Path $dir "mozok.exe"), (Join-Path $dir "uninstall.exe") }
}

if ($Check) {
    $want = (Get-Content $conf -Raw | ConvertFrom-Json).bundle.windows.certificateThumbprint
    foreach ($mask in $Check) {
        $files = @(Get-ChildItem $mask -File)
        if (-not $files) { throw "nothing to check: $mask" }
        foreach ($f in $files) {
            $s = Get-AuthenticodeSignature $f.FullName
            # The certificate is not trusted by Windows, so the status is never Valid; HashMismatch means a changed file
            if (-not $s.SignerCertificate -or $s.SignerCertificate.Thumbprint -ne $want) { throw "not signed with ${want}: $($f.Name)" }
            if ($s.Status -in "HashMismatch", "NotSigned") { throw "$($f.Name): $($s.Status)" }
            if (-not $s.TimeStamperCertificate) { throw "no timestamp: $($f.Name)" }
            "$($f.Name): signed, timestamped"
        }
    }
}

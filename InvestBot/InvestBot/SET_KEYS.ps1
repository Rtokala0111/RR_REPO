# ArthaVriddhi: type your private keys into .env without Notepad.
# Press Enter on any question to keep the value already saved. Nothing is shown on screen or sent anywhere.
$envFile = Join-Path $PSScriptRoot ".env"
$lines = [System.Collections.Generic.List[string]](Get-Content $envFile)

function Set-Key($key, $value) {
    $i = $lines.FindIndex({ param($l) $l -match "^$key=" })
    if ($i -ge 0) { $lines[$i] = "$key=$value" } else { $lines.Add("$key=$value") }
}
function Read-Secret($prompt) {
    $s = Read-Host -Prompt $prompt -AsSecureString
    [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}

$ask = @(
    @("EMAIL_APP_PASSWORD", "Gmail app password (16 letters)", $true),
    @("STATEMENT_PAN",      "PAN (e.g. ABCDE1234F)",           $true),
    @("CAS_PASSWORD",       "CAMS CAS password",               $true),
    @("WHATSAPP_PHONE",     "WhatsApp number with country code, no + (e.g. 9198...)", $false),
    @("CALLMEBOT_APIKEY",   "CallMeBot API key",               $true),
    @("ACCESS_PIN",         "Phone access PIN, 6+ digits (Enter to skip)", $true)
)
foreach ($a in $ask) {
    $v = if ($a[2]) { Read-Secret $a[1] } else { Read-Host -Prompt $a[1] }
    $v = $v.Trim()
    if ($a[0] -eq "STATEMENT_PAN") { $v = $v.ToUpper() }
    if ($a[0] -eq "EMAIL_APP_PASSWORD") {
        $v = $v -replace '\s', ''
        if ($v -and $v.Length -ne 16) {
            Write-Host "  That is $($v.Length) characters. A Gmail APP password is exactly 16 letters (not your normal Gmail password)." -ForegroundColor Yellow
            Write-Host "  Create one at myaccount.google.com/apppasswords. Skipped for now." -ForegroundColor Yellow
            continue
        }
    }
    if ($a[0] -eq "WHATSAPP_PHONE") { $v = $v -replace '[^\d]', '' }
    if ($v) {
        Set-Key $a[0] $v
        [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))  # save after every answer
        Write-Host "  saved $($a[0])" -ForegroundColor Green
    }
}
$remote = Read-Host "Allow phone access away from home (REMOTE_ACCESS)? y/N"
if ($remote -match '^[yY]') { Set-Key "REMOTE_ACCESS" "1" }

[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))
Write-Host "`nDone. .env updated. Go back to Claude and say 'saved'." -ForegroundColor Cyan

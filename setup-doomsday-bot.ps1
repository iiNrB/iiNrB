<#
Sets up the Avengers: Doomsday ticket-alert bot on this PC.

Run this from the folder that contains the doomsday-bot\ directory
(e.g. right after cloning this repo). It copies the bot into
Desktop\doomsday-bot, creates a virtualenv, installs dependencies,
installs the Playwright browser, creates config.toml from the example,
and asks for your Gmail app password.
#>

$ErrorActionPreference = "Stop"

$dest = Join-Path $env:USERPROFILE "Desktop\doomsday-bot"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$source = Join-Path $here "doomsday-bot"

if (-not (Test-Path $dest)) {
    New-Item -ItemType Directory -Path $dest | Out-Null
    Write-Host "Created $dest"
}

if (Test-Path $source) {
    Copy-Item -Path (Join-Path $source "*") -Destination $dest -Recurse -Force
    Write-Host "Copied bot files into $dest"
} else {
    Write-Host "No doomsday-bot\ folder next to this script -- copy it into $dest yourself, then re-run."
    exit 1
}

Set-Location $dest

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
& ".venv\Scripts\Activate.ps1"

pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium

if (-not (Test-Path "config.toml")) {
    Copy-Item "config.example.toml" "config.toml"
    Write-Host "Created config.toml from the example -- edit it now: movie hall, date, time window, and the Star Cineplex URLs."
}

if (-not $env:BOT_EMAIL_USER) {
    $env:BOT_EMAIL_USER = Read-Host "Gmail address to send alerts FROM"
}
if (-not $env:BOT_EMAIL_PASS) {
    $secure = Read-Host "Gmail app password (16 chars, from Google Account > Security > App passwords)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $env:BOT_EMAIL_PASS = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

Write-Host ""
Write-Host "Setup done. BOT_EMAIL_USER/BOT_EMAIL_PASS are set for this PowerShell session only --"
Write-Host "set them again next time you open a new window, or store them as permanent env vars yourself."
Write-Host ""
Write-Host "From $dest, with the venv active, now run:"
Write-Host "  python -m doomsday_bot test-email"
Write-Host "  python -m doomsday_bot inspect"
Write-Host "  python -m doomsday_bot run"

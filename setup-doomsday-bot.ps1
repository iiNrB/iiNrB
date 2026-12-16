<#
Sets up the Avengers: Doomsday ticket-alert bot on this PC.

Run this from the folder that contains the doomsday-bot\ directory
(e.g. right after cloning this repo). It copies the bot into
Desktop\doomsday-bot, creates a virtualenv, installs dependencies,
installs the Playwright browser, creates config.toml from the example,
and asks for your Gmail app password (kept in Windows Credential Manager).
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

Write-Host ""
Write-Host "Type your Gmail login. It is kept in Windows Credential Manager, not in a file."
python -m doomsday_bot set-password

Write-Host ""
Write-Host "Setup done. Next, from $dest with the venv active:"
Write-Host "  python -m doomsday_bot test-email"
Write-Host "  python -m doomsday_bot shows"
Write-Host "  powershell -ExecutionPolicy Bypass -File install-autostart.ps1"
Write-Host "Then load chrome-helper\ in Chrome once (see README.md)."

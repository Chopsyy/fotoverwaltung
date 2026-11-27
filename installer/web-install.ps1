# Installs or updates the Fotoverwaltung directly from the latest GitHub release.
# Usage (Windows+R or PowerShell):
#   powershell -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/Chopsyy/fotoverwaltung/main/installer/web-install.ps1 | iex"
param(
    [string]$Target,
    [switch]$CpuOnly,
    [switch]$NoShortcut,
    [switch]$NoPause
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$url = 'https://github.com/Chopsyy/fotoverwaltung/releases/latest/download/Fotoverwaltung.zip'
$tmp = Join-Path $env:TEMP 'fotoverwaltung-setup'
$code = 1
try {
    Write-Host 'Lade die neueste Version der Fotoverwaltung herunter ...' -ForegroundColor Cyan
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    New-Item -ItemType Directory $tmp | Out-Null
    $zip = Join-Path $tmp 'Fotoverwaltung.zip'
    Invoke-WebRequest $url -OutFile $zip -UseBasicParsing
    Expand-Archive $zip $tmp -Force
    $installer = Join-Path $tmp 'Fotoverwaltung\installer\install.ps1'
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $installer)
    if ($Target) { $arguments += @('-Target', $Target) }
    if ($CpuOnly) { $arguments += '-CpuOnly' }
    if ($NoShortcut) { $arguments += '-NoShortcut' }
    $ErrorActionPreference = 'Continue'
    & powershell @arguments
    $code = $LASTEXITCODE
}
catch {
    Write-Host ''
    Write-Host 'Der Download hat nicht geklappt:' -ForegroundColor Red
    Write-Host $_ -ForegroundColor Red
    Write-Host 'Bitte die Internetverbindung prüfen und es noch einmal versuchen.'
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if (-not $NoPause) {
    Write-Host ''
    Read-Host 'Zum Schließen Enter drücken' | Out-Null
}

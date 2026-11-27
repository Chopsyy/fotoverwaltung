param(
    [string]$Target = (Join-Path $env:LOCALAPPDATA 'Fotoverwaltung'),
    [switch]$CpuOnly,
    [switch]$NoShortcut
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = '3.12.10'
$Source = Split-Path $PSScriptRoot -Parent
$App = Join-Path $Target 'app'
$PyDir = Join-Path $Target 'python'
$Py = Join-Path $PyDir 'python.exe'
$PyW = Join-Path $PyDir 'pythonw.exe'

function Step($n, $text) {
    Write-Host ''
    Write-Host "Schritt $n von 5: $text" -ForegroundColor Cyan
}

function Run($exe, [string[]]$arguments) {
    # Warnings on stderr must not abort the installation; only the exit code counts.
    $ErrorActionPreference = 'Continue'
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Befehl fehlgeschlagen: $exe $($arguments -join ' ')" }
}

New-Item -ItemType Directory -Force $Target | Out-Null
Start-Transcript -Path (Join-Path $Target 'installation.log') -Append | Out-Null

try {
    Write-Host '==============================================' -ForegroundColor Green
    Write-Host '   Fotoverwaltung wird installiert' -ForegroundColor Green
    Write-Host '==============================================' -ForegroundColor Green
    Write-Host 'Das dauert beim ersten Mal etwa 10 bis 30 Minuten.'
    Write-Host 'Bitte lass dieses Fenster offen und den Computer mit dem Internet verbunden.'

    Step 1 'Programm kopieren'
    New-Item -ItemType Directory -Force $App | Out-Null
    robocopy $Source $App /E /XD .git .venv data models dist tests .claude __pycache__ .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw 'Die Programmdateien konnten nicht kopiert werden.' }
    Get-ChildItem $App -Recurse -File | Unblock-File

    Step 2 'Python einrichten'
    if (-not (Test-Path $Py)) {
        $zip = Join-Path $env:TEMP "python-$PythonVersion.zip"
        $tmp = Join-Path $Target 'python-download'
        Invoke-WebRequest "https://www.nuget.org/api/v2/package/python/$PythonVersion" -OutFile $zip -UseBasicParsing
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
        Expand-Archive $zip $tmp -Force
        Move-Item (Join-Path $tmp 'tools') $PyDir
        Remove-Item $tmp -Recurse -Force
        Remove-Item $zip -Force
    }
    Write-Host 'Python ist bereit.'

    Step 3 'Zusatzprogramme herunterladen und installieren (das dauert am längsten)'
    $pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location')
    $hasNvidia = [bool](Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' })
    if ($hasNvidia -and -not $CpuOnly) {
        Write-Host 'NVIDIA-Grafikkarte gefunden - die Bildanalyse wird damit schneller.'
        $torchIndex = 'https://download.pytorch.org/whl/cu128'
    } else {
        $torchIndex = 'https://download.pytorch.org/whl/cpu'
    }
    Run $Py ($pipArgs + @('torch', '--index-url', $torchIndex))
    Run $Py ($pipArgs + @('-r', (Join-Path $App 'requirements.txt')))

    Step 4 'Gesichtserkennung und Bildsuche vorbereiten'
    Push-Location $App
    try { Run $Py @('-m', 'imagesorter', '--prepare') } finally { Pop-Location }

    Step 5 'Verknüpfung auf dem Desktop anlegen'
    if (-not $NoShortcut) {
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
            $lnk = $shell.CreateShortcut((Join-Path $folder 'Fotoverwaltung.lnk'))
            $lnk.TargetPath = $PyW
            $lnk.Arguments = '-m imagesorter'
            $lnk.WorkingDirectory = $App
            $lnk.IconLocation = Join-Path $App 'imagesorter\static\icon.ico'
            $lnk.Description = 'Fotoverwaltung starten'
            $lnk.Save()
        }
    }

    Write-Host ''
    Write-Host '==============================================' -ForegroundColor Green
    Write-Host '   Fertig!' -ForegroundColor Green
    Write-Host '==============================================' -ForegroundColor Green
    Write-Host 'Auf dem Desktop gibt es jetzt das Symbol "Fotoverwaltung".'
    Write-Host 'Einfach doppelklicken, um die App zu starten.'
    Write-Host 'Dieses Fenster kannst du jetzt schließen.'
}
catch {
    Write-Host ''
    Write-Host 'Leider ist bei der Installation ein Fehler aufgetreten:' -ForegroundColor Red
    Write-Host $_ -ForegroundColor Red
    Write-Host ''
    Write-Host 'Prüfe bitte die Internetverbindung und starte "Installieren" noch einmal.'
    Write-Host "Falls es wieder nicht klappt: Die Datei $Target\installation.log hilft bei der Fehlersuche."
    Stop-Transcript | Out-Null
    exit 1
}
Stop-Transcript | Out-Null

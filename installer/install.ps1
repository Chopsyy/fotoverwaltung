param(
    [string]$Target = (Join-Path $env:LOCALAPPDATA 'Fotoverwaltung'),
    [switch]$CpuOnly,
    [switch]$NoShortcut,
    [string]$GpuIndex = 'https://download.pytorch.org/whl/cu128'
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
    TryRun $exe $arguments
    if (-not $script:LastRunOk) { throw "Befehl fehlgeschlagen: $exe $($arguments -join ' ')" }
}

function TryRun($exe, [string[]]$arguments) {
    # Output goes straight to the window; the result is reported via $script:LastRunOk.
    # Warnings on stderr must not abort the installation; only the exit code counts.
    $ErrorActionPreference = 'Continue'
    & $exe @arguments
    $script:LastRunOk = ($LASTEXITCODE -eq 0)
}

function FreeGB($path) {
    $drive = (Get-Item $path).PSDrive
    return [math]::Round((Get-PSDrive $drive.Name).Free / 1GB, 1)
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
    $pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location',
                 '--no-cache-dir', '--timeout', '60', '--retries', '10')
    $cpuIndex = 'https://download.pytorch.org/whl/cpu'
    $free = FreeGB $Target
    Write-Host "Freier Speicherplatz: $free GB"
    if ($free -lt 4) {
        throw "Auf dem Laufwerk sind nur noch $free GB frei. Bitte mindestens 5 GB freimachen (z. B. Papierkorb leeren) und dann noch einmal installieren."
    }
    $hasNvidia = [bool](Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' })
    $torchOk = $false
    if ($hasNvidia -and -not $CpuOnly) {
        if ($free -lt 10) {
            Write-Host "Für die schnelle Grafikkarten-Version ist zu wenig Platz frei - es wird die normale Version installiert."
        } else {
            Write-Host 'NVIDIA-Grafikkarte gefunden - die Bildanalyse wird damit schneller.'
            TryRun $Py ($pipArgs + @('torch', '--index-url', $GpuIndex))
            $torchOk = $script:LastRunOk
            if (-not $torchOk) {
                Write-Host ''
                Write-Host 'Die Grafikkarten-Version hat nicht geklappt. Kein Problem - es wird die normale Version installiert.' -ForegroundColor Yellow
                Write-Host 'Die App funktioniert damit genauso, die erste Bildanalyse dauert nur etwas länger.' -ForegroundColor Yellow
            }
        }
    }
    if (-not $torchOk) {
        Run $Py ($pipArgs + @('torch', '--index-url', $cpuIndex))
    }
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

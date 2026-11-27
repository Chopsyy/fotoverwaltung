param(
    [string]$Target,
    [switch]$CpuOnly,
    [switch]$NoShortcut,
    [string]$GpuIndex = 'https://download.pytorch.org/whl/cu128'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = '3.12.10'
$Source = Split-Path $PSScriptRoot -Parent
$DefaultLocation = Join-Path $env:LOCALAPPDATA 'Fotoverwaltung'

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

function Get-Drives {
    Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
        $letter = $_.DeviceID.TrimEnd(':')
        $bus = ''
        try { $bus = (Get-Partition -DriveLetter $letter -ErrorAction Stop | Get-Disk -ErrorAction Stop).BusType } catch {}
        $label = $_.VolumeName
        if ("$($letter):" -eq $env:SystemDrive) { $label = 'Windows' }
        [pscustomobject]@{
            Letter   = $letter
            Label    = $label
            FreeGB   = [math]::Round($_.FreeSpace / 1GB, 1)
            External = ("$bus" -eq 'USB')
        }
    } | Sort-Object External, @{ Expression = 'FreeGB'; Descending = $true }
}

function Get-LocationFor($letter) {
    # On the Windows drive keep the app inside the user profile; elsewhere use X:\Fotoverwaltung.
    if ("$($letter):" -eq $env:SystemDrive) { return $DefaultLocation }
    return "$($letter):\Fotoverwaltung"
}

function Find-Installations {
    $candidates = @($DefaultLocation) + @(Get-Drives | ForEach-Object { "$($_.Letter):\Fotoverwaltung" })
    $candidates | Select-Object -Unique | Where-Object {
        (Test-Path (Join-Path $_ 'python\python.exe')) -or (Test-Path (Join-Path $_ 'app\imagesorter'))
    }
}

function Select-Location {
    $drives = @(Get-Drives)
    if ($drives.Count -eq 1) { return Get-LocationFor $drives[0].Letter }
    $recommended = @($drives | Where-Object { -not $_.External })[0]
    if (-not $recommended) { $recommended = $drives[0] }
    Write-Host ''
    Write-Host 'Wo soll die Fotoverwaltung installiert werden?' -ForegroundColor Cyan
    Write-Host 'Benötigt werden etwa 5 GB (mit NVIDIA-Grafikkarte etwa 10 GB).'
    Write-Host 'Deine Fotos bleiben, wo sie sind - hier geht es nur um das Programm.'
    Write-Host ''
    for ($i = 0; $i -lt $drives.Count; $i++) {
        $d = $drives[$i]
        $name = if ($d.Label) { " ($($d.Label))" } else { '' }
        $hint = if ($d -eq $recommended) { '   (empfohlen)' } elseif ($d.External) { '   (externe Festplatte - nicht empfohlen)' } else { '' }
        Write-Host ("  [{0}] Laufwerk {1}:{2} - {3} GB frei{4}" -f ($i + 1), $d.Letter, $name, $d.FreeGB, $hint)
    }
    $default = [array]::IndexOf($drives, $recommended) + 1
    while ($true) {
        Write-Host ''
        $answer = Read-Host "Nummer eingeben und Enter drücken (nur Enter = $default)"
        if (-not $answer) { $answer = "$default" }
        $n = 0
        if ([int]::TryParse($answer.Trim(), [ref]$n) -and $n -ge 1 -and $n -le $drives.Count) {
            return Get-LocationFor $drives[$n - 1].Letter
        }
        Write-Host "Bitte eine Zahl von 1 bis $($drives.Count) eingeben." -ForegroundColor Yellow
    }
}

Write-Host '==============================================' -ForegroundColor Green
Write-Host '   Fotoverwaltung wird installiert' -ForegroundColor Green
Write-Host '==============================================' -ForegroundColor Green

$Leftovers = @()
if (-not $Target) {
    $found = @(Find-Installations)
    $inUse = @($found | Where-Object { Test-Path (Join-Path $_ 'app\data\library.db') })
    if ($inUse.Count -gt 0) {
        # An installation that is already in use is updated in place.
        $Target = $inUse[0]
        Write-Host "Bestehende Installation gefunden: $Target - sie wird aktualisiert, deine Daten bleiben erhalten."
    } else {
        $Target = Select-Location
        $Leftovers = @($found | Where-Object { $_ -ne $Target })
    }
}

$App = Join-Path $Target 'app'
$PyDir = Join-Path $Target 'python'
$Py = Join-Path $PyDir 'python.exe'
$PyW = Join-Path $PyDir 'pythonw.exe'
$TmpDir = Join-Path $Target 'tmp'

try {
    New-Item -ItemType Directory -Force $Target | Out-Null
} catch {
    Write-Host "Auf $Target kann nicht geschrieben werden. Bitte ein anderes Laufwerk wählen." -ForegroundColor Red
    exit 1
}
Start-Transcript -Path (Join-Path $Target 'installation.log') -Append | Out-Null

# Downloads and unpacking happen on the chosen drive, not in the Temp folder on C:.
New-Item -ItemType Directory -Force $TmpDir | Out-Null
$env:TEMP = $TmpDir
$env:TMP = $TmpDir

try {
    Write-Host ''
    Write-Host "Installationsort: $Target"
    Write-Host 'Das dauert beim ersten Mal etwa 10 bis 30 Minuten.'
    Write-Host 'Bitte lass dieses Fenster offen und den Computer mit dem Internet verbunden.'

    foreach ($old in $Leftovers) {
        Write-Host "Entferne eine unvollständige frühere Installation in $old ..."
        Remove-Item $old -Recurse -Force -ErrorAction SilentlyContinue
    }

    Step 1 'Programm kopieren'
    New-Item -ItemType Directory -Force $App | Out-Null
    robocopy $Source $App /E /XD .git .venv data models dist tests .claude __pycache__ .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw 'Die Programmdateien konnten nicht kopiert werden.' }
    Get-ChildItem $App -Recurse -File | Unblock-File

    Step 2 'Python einrichten'
    if (-not (Test-Path $Py)) {
        $zip = Join-Path $TmpDir "python-$PythonVersion.zip"
        $unpack = Join-Path $TmpDir 'python-download'
        Invoke-WebRequest "https://www.nuget.org/api/v2/package/python/$PythonVersion" -OutFile $zip -UseBasicParsing
        if (Test-Path $unpack) { Remove-Item $unpack -Recurse -Force }
        Expand-Archive $zip $unpack -Force
        Move-Item (Join-Path $unpack 'tools') $PyDir
        Remove-Item $unpack -Recurse -Force
        Remove-Item $zip -Force
    }
    Write-Host 'Python ist bereit.'

    Step 3 'Zusatzprogramme herunterladen und installieren (das dauert am längsten)'
    $pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location',
                 '--no-cache-dir', '--timeout', '60', '--retries', '10')
    $cpuIndex = 'https://download.pytorch.org/whl/cpu'
    $free = FreeGB $Target
    Write-Host "Freier Speicherplatz auf diesem Laufwerk: $free GB"
    if ($free -lt 4) {
        throw "Auf dem Laufwerk sind nur noch $free GB frei. Bitte mindestens 5 GB freimachen (z. B. Papierkorb leeren) oder bei der Installation ein anderes Laufwerk wählen."
    }
    $hasNvidia = [bool](Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' })
    $torchOk = $false
    if ($hasNvidia -and -not $CpuOnly) {
        if ($free -lt 10) {
            Write-Host 'Für die schnelle Grafikkarten-Version ist zu wenig Platz frei - es wird die normale Version installiert.'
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
    Write-Host 'Prüfe bitte die Internetverbindung und starte die Installation noch einmal.'
    Write-Host "Falls es wieder nicht klappt: Die Datei $Target\installation.log hilft bei der Fehlersuche."
    Remove-Item $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
    Stop-Transcript | Out-Null
    exit 1
}
Remove-Item $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
Stop-Transcript | Out-Null

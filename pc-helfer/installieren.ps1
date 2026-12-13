# Richtet den PC-Helfer ein: Python-Umgebung, GPU-Pakete, Autostart. Nur ASCII, Windows PowerShell 5.1.
$ErrorActionPreference = "Stop"
function Test-Erfolg($was) { if ($LASTEXITCODE -ne 0) { throw "$was ist fehlgeschlagen" } }

if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { throw "Keine NVIDIA-Grafikkarte bzw. kein Treiber gefunden." }
$ziel = Join-Path $env:LOCALAPPDATA "KurrentleserHelfer"
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -like "*KurrentleserHelfer*helfer.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
New-Item -ItemType Directory -Force $ziel | Out-Null
foreach ($f in "helfer.py", "lokal.py", "requirements.txt", "verbindung.json", "deinstallieren.bat") {
    Copy-Item (Join-Path $PSScriptRoot $f) $ziel -Force
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installiere uv (verwaltet Python) ..."
    winget install --id astral-sh.uv -e
    Test-Erfolg "Die Installation von uv"
    $env:Path += ";$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
$python = Join-Path $ziel ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { uv venv (Join-Path $ziel ".venv") --python 3.12; Test-Erfolg "Die Python-Umgebung" }
Write-Host "Lade die GPU-Pakete (einige GB, nur beim ersten Mal) ..."
uv pip install --python $python -r (Join-Path $ziel "requirements.txt") --index-strategy unsafe-best-match
Test-Erfolg "Die Paketinstallation"
Write-Host "Lade das Lesemodell und pruefe die Grafikkarte ..."
Push-Location $ziel
& $python -c "import lokal; lokal.lade('19')"
Pop-Location
Test-Erfolg "Das Laden des Modells"

$pythonw = Join-Path $ziel ".venv\Scripts\pythonw.exe"
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Startup")) "KurrentleserHelfer.lnk"))
$link.TargetPath = $pythonw
$link.Arguments = '"' + (Join-Path $ziel "helfer.py") + '"'
$link.WorkingDirectory = $ziel
$link.Save()
Start-Process $pythonw -ArgumentList ('"' + (Join-Path $ziel "helfer.py") + '"') -WorkingDirectory $ziel
Write-Host "Fertig. Der Helfer laeuft und startet kuenftig mit Windows. Protokoll: $ziel\helfer.log"

# Installa il ponte per le schede audio in questa cartella (.venv) e, se vuoi, lo accende insieme a Windows.
# Scarica da PyPI: sounddevice (1 MB, con dentro PortAudio e ASIO), cffi e pycparser. Nessun driver, nessun permesso di amministratore.
#   .\installa.ps1              installa e accende
#   .\installa.ps1 -Avvio       in piu' lo accende a ogni accesso a Windows
#   .\installa.ps1 -Togli       spegne e toglie (le registrazioni non ancora mandate restano)
param([switch]$Avvio, [switch]$Togli, [string]$Studio = 'http://127.0.0.1:28484')
$ErrorActionPreference = 'Stop'
$qui = $PSScriptRoot; $py = Join-Path $qui '.venv\Scripts\python.exe'; $pyw = Join-Path $qui '.venv\Scripts\pythonw.exe'
$collegamento = Join-Path ([Environment]::GetFolderPath('Startup')) 'Ponte audio mixer.lnk'
function Spegni { Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.Contains((Join-Path $qui 'ponte.py')) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force } }

# con 'Stop' la prima versione che manca fermerebbe tutto: qui no
function Trova { $ErrorActionPreference = 'SilentlyContinue'; '3.13', '3.12', '3.14', '3.11' | Where-Object { $global:LASTEXITCODE = 1; & py "-$_" -c 'import sys' 2>$null; $LASTEXITCODE -eq 0 } | Select-Object -First 1 }

Spegni
if ($Togli) {
  if (Test-Path $collegamento) { Remove-Item $collegamento }
  if (Test-Path (Join-Path $qui '.venv')) { Remove-Item (Join-Path $qui '.venv') -Recurse -Force }
  Write-Host 'Ponte tolto.'; return
}
# un ambiente a meta' (interrotto, o col Python di prima ormai tolto) si rifa' da capo, come in installa.sh
function Sano { $ErrorActionPreference = 'SilentlyContinue'; $global:LASTEXITCODE = 1; if (Test-Path $py) { & $py -m pip --version *> $null }; $global:LASTEXITCODE -eq 0 }
if (-not (Sano)) {
  if (Test-Path (Join-Path $qui '.venv')) { Remove-Item (Join-Path $qui '.venv') -Recurse -Force }
  $base = Trova
  if (-not $base) { throw 'Serve Python 3.11, 3.12, 3.13 o 3.14: si installa da python.org, poi rilancia.' }
  & py "-$base" -m venv (Join-Path $qui '.venv'); if ($LASTEXITCODE) { throw 'ambiente Python non creato' }
}
& $py -m pip install --disable-pip-version-check --quiet --only-binary :all: --require-hashes -r (Join-Path $qui 'requirements.txt'); if ($LASTEXITCODE) { throw 'installazione non riuscita' }
Write-Host 'Schede trovate:'; & $py (Join-Path $qui 'ponte.py') --elenco
$argomenti = '"{0}" --studio {1}' -f (Join-Path $qui 'ponte.py'), $Studio
if ($Avvio) { $l = (New-Object -ComObject WScript.Shell).CreateShortcut($collegamento); $l.TargetPath = $pyw; $l.Arguments = $argomenti; $l.WorkingDirectory = $qui; $l.Save() }
Start-Process $pyw -ArgumentList $argomenti -WorkingDirectory $qui
Write-Host 'Ponte acceso: apri la pagina Registra.'

# Start the IELTS notifier on Windows: FastAPI backend (port 8000) + React dashboard (port 5173).
# Run it with run.bat (double-click). First run checks Python / Node / Chrome (offers to install them
# with winget) and installs the Python and npm packages - again automatically whenever
# requirements.txt or package.json change. Close the window or press Ctrl+C to stop.
# Windows PowerShell 5.1 compatible, ASCII only.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root 'backend\.venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$env:PYTHONUTF8 = '1'             # UTF-8 files + console output (names like Setif, arrows in logs)
$env:PYTHONIOENCODING = 'utf-8'

function Say($m)  { Write-Host "> $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host "X $m" -ForegroundColor Red; Read-Host 'Press Enter to close'; exit 1 }
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Offer-Install($what, $wingetId, $url) {
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    $a = Read-Host "$what is missing. Install it now with winget? [y/N]"
    if ($a -eq 'y' -or $a -eq 'Y') {
      winget install --id $wingetId -e --accept-source-agreements --accept-package-agreements
      Refresh-Path
      return
    }
  }
  Fail "$what is needed: install it from $url and run run.bat again."
}

# ---------- 1. tools ----------
function Find-Python {
  # 'py' launcher first; plain 'python' may be the Microsoft Store stub, so test that it really runs.
  foreach ($c in @(@('py', '-3'), @('python'))) {
    if (Get-Command $c[0] -ErrorAction SilentlyContinue) {
      $args2 = @($c[1..($c.Length)] | Where-Object { $_ }) + @('-c', 'import sys; sys.exit(sys.version_info < (3, 9))')
      & $c[0] @args2 2>$null
      if ($LASTEXITCODE -eq 0) { return ,$c }
    }
  }
  return $null
}

if (-not (Test-Path $VenvPy)) {
  $py = Find-Python
  if (-not $py) {
    Offer-Install 'Python 3.9+' 'Python.Python.3.12' 'https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH")'
    $py = Find-Python
    if (-not $py) { Fail 'Python was installed: close this window and run run.bat again.' }
  }
}

function Node-Ok {
  if (-not (Get-Command node -ErrorAction SilentlyContinue)) { return $false }
  node -e "process.exit(+process.versions.node.split('.')[0] < 18 ? 1 : 0)" 2>$null
  return ($LASTEXITCODE -eq 0)
}
if (-not (Node-Ok)) {
  Offer-Install 'Node.js 18+' 'OpenJS.NodeJS.LTS' 'https://nodejs.org (LTS)'
  if (-not (Node-Ok)) { Fail 'Node.js was installed: close this window and run run.bat again.' }
}

$chromePaths = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                 "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                 "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe")
if (-not ($chromePaths | Where-Object { $_ -and (Test-Path $_) })) {
  Offer-Install 'Google Chrome' 'Google.Chrome' 'https://www.google.com/chrome/'
}

# ---------- 2. packages ----------
if (-not (Test-Path $VenvPy)) {
  Say 'Creating the Python environment (backend\.venv)...'
  $venvArgs = @($py[1..($py.Length)] | Where-Object { $_ }) + @('-m', 'venv', $Venv)
  & $py[0] @venvArgs
  if ($LASTEXITCODE -ne 0) { Fail 'Could not create the Python environment.' }
}
$reqHash = (Get-FileHash (Join-Path $Root 'backend\requirements.txt')).Hash
$reqStamp = Join-Path $Venv '.installed'
if (-not (Test-Path $reqStamp) -or (Get-Content $reqStamp -Raw).Trim() -ne $reqHash) {
  Say 'Installing the Python packages...'
  & $VenvPy -m pip install -q --upgrade pip
  & $VenvPy -m pip install -q -r (Join-Path $Root 'backend\requirements.txt')
  if ($LASTEXITCODE -ne 0) { Fail 'pip install failed (see above).' }
  Set-Content $reqStamp $reqHash
}

$front = Join-Path $Root 'frontend'
$pkgHash = (Get-FileHash (Join-Path $front 'package.json')).Hash
$pkgStamp = Join-Path $front 'node_modules\.installed'
if (-not (Test-Path $pkgStamp) -or (Get-Content $pkgStamp -Raw).Trim() -ne $pkgHash) {
  Say 'Installing the dashboard packages (npm)...'
  Push-Location $front
  cmd /c npm install --no-audit --no-fund
  $code = $LASTEXITCODE
  Pop-Location
  if ($code -ne 0) { Fail 'npm install failed (see above).' }
  Set-Content $pkgStamp $pkgHash
}

# ---------- 3. start ----------
$back = Start-Process -FilePath $VenvPy -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' `
          -WorkingDirectory (Join-Path $Root 'backend') -NoNewWindow -PassThru
$dash = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', 'npx vite --host 127.0.0.1 --port 5173 --strictPort' `
          -WorkingDirectory $front -NoNewWindow -PassThru
try {
  Start-Sleep -Seconds 4
  Write-Host ''
  Write-Host '  IELTS notifier running ->  http://localhost:5173' -ForegroundColor Green
  Write-Host '  (API docs: http://127.0.0.1:8000/docs)   Ctrl+C or close this window to stop.'
  Write-Host ''
  if (-not $env:NO_BROWSER) { Start-Process 'http://localhost:5173' }
  while (-not $back.HasExited -and -not $dash.HasExited) { Start-Sleep -Seconds 1 }
  Write-Host 'One part stopped - shutting down.'
} finally {
  foreach ($p in @($back, $dash)) {
    if ($p -and -not $p.HasExited) { taskkill /T /F /PID $p.Id 2>$null | Out-Null }
  }
}

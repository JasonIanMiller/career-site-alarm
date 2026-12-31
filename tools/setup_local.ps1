<#
Creates the alarm's local data folder, its Python environment, and your config file. No
network and no packages: the alarm uses only Python's standard library.

  powershell -ExecutionPolicy Bypass -File .\tools\setup_local.ps1

Safe to run again: it never replaces your config. After a Python upgrade, run it again to
repoint the environment. It uses the newest Python the "py" launcher finds; to choose
another, add  -Python C:\path\to\python.exe
#>
[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$data   = Join-Path $env:LOCALAPPDATA 'career-site-alarm'
$venv   = Join-Path $data 'venv'
$config = Join-Path $data 'site_alarm.toml'

if (-not $Python) {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw 'Python was not found. Install Python 3.15 or later from python.org, then run this again.'
    }
    # With no Python yet, "py" would download one by itself. Installing Python is your choice.
    $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
    $Python = & py -3 -c 'import sys; print(sys.executable)' | Select-Object -Last 1
    if ($LASTEXITCODE -ne 0 -or -not $Python) {
        throw 'Python was not found. Install Python 3.15 or later from python.org, then run this again.'
    }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
& $Python -c 'import sys; sys.exit(sys.version_info < (3, 15))'
if ($LASTEXITCODE -ne 0) { throw "Python 3.15 or later is needed. This one is older: $Python" }

New-Item -ItemType Directory -Force -Path $data | Out-Null
if (Test-Path -LiteralPath $venv) { & $Python -m venv --without-pip --upgrade $venv }
else { & $Python -m venv --without-pip $venv }
if ($LASTEXITCODE -ne 0) { throw 'The Python environment could not be created' }

foreach ($name in 'python.exe', 'pythonw.exe') {
    $path = Join-Path $venv "Scripts\$name"
    if (-not (Test-Path -LiteralPath $path)) { throw "Missing after setup: $path" }
}
& (Join-Path $venv 'Scripts\python.exe') --version

if (Test-Path -LiteralPath $config) { Write-Host "Your config was kept: $config" }
else {
    Copy-Item -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'site_alarm.example.toml') -Destination $config
    Write-Host "Edit your config next: $config"
}
Write-Host 'SETUP DONE'

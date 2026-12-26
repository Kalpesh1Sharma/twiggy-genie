$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (!(Test-Path ".venv\Scripts\python.exe")) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE) { throw "Install Python 3.12 with the Python launcher." }
}
$python = ".venv\Scripts\python.exe"
& $python -m pip install -r requirements.lock
if ($LASTEXITCODE) { throw "Dependency installation failed." }
& $python -m genie.serve

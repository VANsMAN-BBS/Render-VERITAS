$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "launcher\launch.py") --mode production
exit $LASTEXITCODE

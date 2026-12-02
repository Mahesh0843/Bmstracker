# Runs the tracker on this PC. Usage:  .\run.ps1 [--once | --dump | --test-alert]
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Z_]+)=(.*)$') { Set-Item "env:$($Matches[1])" $Matches[2].Trim() }
}
$env:DATA_DIR = Join-Path $PSScriptRoot "data"
$py = "$env:USERPROFILE\anaconda3\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
& $py tracker.py @args

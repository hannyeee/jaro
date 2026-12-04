param(
    [string]$Manifest,
    [datetime]$At = (Get-Date -Hour 9 -Minute 0 -Second 0),
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (!$Manifest) { $Manifest = Join-Path $PSScriptRoot 'sources.example.json' }
if (!$Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$manifestPath = (Resolve-Path -LiteralPath $Manifest).Path
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$collector = Join-Path $PSScriptRoot 'collect.py'
$arguments = '-B "{0}" download "{1}"' -f $collector, $manifestPath
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument $arguments -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'KingsejongFontCrawlerDaily' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Collect fonts from the approved Kingsejong manifest' -Force

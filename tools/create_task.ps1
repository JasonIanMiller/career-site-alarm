<#
Registers the career-site-alarm scheduled task.

  powershell -ExecutionPolicy Bypass -File .\tools\create_task.ps1            shows the exact task; creates nothing
  powershell -ExecutionPolicy Bypass -File .\tools\create_task.ps1 -Create    registers it, turned on

It never asks for or stores a password: the task runs as you, only while you're
signed in. It won't change a task that already exists. To undo it:
  Unregister-ScheduledTask -TaskName career-site-alarm
#>
[CmdletBinding()]
param([switch]$Create)

$ErrorActionPreference = 'Stop'
$taskName = 'career-site-alarm'
$project  = Split-Path -Parent $PSScriptRoot
$pythonw  = Join-Path $env:LOCALAPPDATA 'career-site-alarm\venv\Scripts\pythonw.exe'
$user     = [Security.Principal.WindowsIdentity]::GetCurrent().Name

if (-not (Test-Path -LiteralPath $pythonw)) { throw "pythonw.exe not found at $pythonw. Run setup_local.ps1 first." }

# Each trigger starts at its next time to come, so registering never counts as a missed check.
# These are the times in sitealarm\schedule.py. Change them in both places.
function Get-NextStart([int]$Hour, [int]$Minute) {
    $start = (Get-Date).Date.AddHours($Hour).AddMinutes($Minute)
    if ($start -le (Get-Date)) { $start = $start.AddDays(1) }
    $start.ToString('yyyy-MM-ddTHH:mm:ss')
}

$values = @{
    '{USER}'       = $user
    '{PYTHONW}'    = $pythonw
    '{PROJECT}'    = $project
    '{START_0845}' = Get-NextStart 8 45
    '{START_1230}' = Get-NextStart 12 30
    '{START_1600}' = Get-NextStart 16 0
}
$xml = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'task.xml') -Raw -Encoding UTF8
foreach ($name in $values.Keys) {
    $xml = $xml.Replace($name, [Security.SecurityElement]::Escape($values[$name]))
}
[void][xml]$xml    # stops here if the result isn't valid XML

Write-Host "Task name: $taskName"
Write-Host $xml

# Windows checks the definition here. Flag 1 is TASK_VALIDATE_ONLY: nothing is registered.
$service = New-Object -ComObject Schedule.Service
$service.Connect()
[void]$service.GetFolder('\').RegisterTask($taskName, $xml, 1, $null, $null, 3)
Write-Host "`nWindows accepts this definition."

if (-not $Create) {
    Write-Host "`nNothing was created. Add -Create to register it, turned on."
    return
}
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw "Task '$taskName' already exists; not changing it."
}
Register-ScheduledTask -TaskName $taskName -Xml $xml | Out-Null
$task = Get-ScheduledTask -TaskName $taskName
$next = ($task | Get-ScheduledTaskInfo).NextRunTime
Write-Host "Registered '$taskName'. State: $($task.State). Next run: $next"

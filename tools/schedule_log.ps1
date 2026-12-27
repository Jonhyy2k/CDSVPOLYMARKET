# Makes Windows run the daily log at 21:30 and 23:00, for this user only and without a window.
# The 23:00 run stores nothing if the first one worked. If the computer was off, the log runs when it is next on.
#
#   powershell -ExecutionPolicy Bypass -File tools\schedule_log.ps1            set it up, or update it
#   powershell -ExecutionPolicy Bypass -File tools\schedule_log.ps1 -Check     show what would be set up, change nothing
#   powershell -ExecutionPolicy Bypass -File tools\schedule_log.ps1 -Remove    stop it
param([switch]$Check, [switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'cdspoly daily log'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\pythonw.exe'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Output "Removed the scheduled task '$name'. What was logged so far is kept."
    exit 0
}
if (-not (Test-Path -LiteralPath $python)) { throw "Not found: $python. Set up the project first; see README.md." }

$action = New-ScheduledTaskAction -Execute $python -Argument '-m cdspoly.cli log' -WorkingDirectory $project
$triggers = @((New-ScheduledTaskTrigger -Daily -At '21:30'), (New-ScheduledTaskTrigger -Daily -At '23:00'))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$who = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$task = New-ScheduledTask -Action $action -Trigger $triggers -Settings $settings -Principal $who -Description 'Stores the day''s Polymarket quotes and CDS odds for the confirmed markets. Read-only.'

if ($Check) {
    Write-Output "Would run daily at 21:30 and 23:00: `"$python`" $($action.Arguments)"
    Write-Output "In: $project"
    exit 0
}
Register-ScheduledTask -TaskName $name -InputObject $task -Force | Out-Null
Write-Output "Set up '$name'. Next run: $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"

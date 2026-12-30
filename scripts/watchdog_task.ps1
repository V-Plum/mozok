# Mozok watchdog task (AH-177): the only Windows task the product needs.
# Starts Mozok at logon and every 5 minutes if it is not running. After a deliberate
# "Quit" from the tray Mozok leaves a marker, and "--watchdog" starts do nothing until
# the next Windows boot.
#   watchdog_task.ps1            show the task state
#   watchdog_task.ps1 -Install   create or replace the task
#   watchdog_task.ps1 -Remove    delete the task
param([switch]$Install, [switch]$Remove)

$Name = 'Mozok'
$Exe = Join-Path $env:LOCALAPPDATA 'Mozok\mozok.exe'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
    "removed: $Name"
    return
}
if ($Install) {
    if (-not (Test-Path $Exe)) { throw "Mozok is not installed: $Exe" }
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $action = New-ScheduledTaskAction -Execute $Exe -Argument '--hidden --watchdog'
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $user
    $every = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $logon, $every -Settings $settings `
        -Principal $principal -Description 'Keeps Mozok running: start at logon, restart after a crash.' -Force | Out-Null
    "installed: $Name -> $Exe --hidden --watchdog"
}
$t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
if ($t) { "{0}: {1}; triggers: {2}" -f $Name, $t.State, $t.Triggers.Count } else { "$Name task is not installed" }

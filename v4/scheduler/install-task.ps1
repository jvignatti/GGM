<#
Registers the Windows scheduled task "GGM update": `<python> -m ggm update --trigger schedule`,
working directory = the v4 folder, hourly 07:00 to 17:00, Monday to Friday, local time; output appended
to data\runs\schedule.out.
Run it as the Windows account that stored the GEARS credentials in the keyring.
  -PythonPath          python.exe to use (default: the one behind the `py` launcher)
  -GgmPath             the v4 folder (default: parent of this script's folder)
  -RunWhetherLoggedOn  run even when nobody is logged on (asks for the account password)
#>
param(
    [string]$PythonPath,
    [string]$GgmPath,
    [switch]$RunWhetherLoggedOn,
    [string]$TaskName = 'GGM update'
)
$ErrorActionPreference = 'Stop'

if (-not $GgmPath) { $GgmPath = Split-Path -Parent $PSScriptRoot }
$GgmPath = (Resolve-Path -LiteralPath $GgmPath).Path
if (-not (Test-Path -LiteralPath (Join-Path $GgmPath 'ggm\__main__.py'))) {
    throw "Not a GGM folder (ggm\__main__.py not found): $GgmPath"
}
if (-not $PythonPath) {
    $launcher = (Get-Command py).Source
    $PythonPath = ((& $launcher -c 'import sys;print(sys.executable)') | Select-Object -First 1).Trim()
}
if (-not (Test-Path -LiteralPath $PythonPath)) { throw "python.exe not found: $PythonPath" }

# through cmd so console output is kept in data\runs\schedule.out (run records hold state and errors)
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -WorkingDirectory $GgmPath `
    -Argument "/c `"(if not exist data\runs mkdir data\runs) & `"$PythonPath`" -m ggm update --trigger schedule >> data\runs\schedule.out 2>&1`""

# Mon-Fri 07:00; the hourly repetition is copied from a temporary -Once trigger (the standard workaround)
$days = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '07:00'
$repeat = New-ScheduledTaskTrigger -Once -At '07:00' -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Hours 10 -Minutes 1)   # 10 h 1 min so the 17:00 start is included
$trigger.Repetition = $repeat.Repetition

$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 50) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$me = "$env:USERDOMAIN\$env:USERNAME"
if ($RunWhetherLoggedOn) {
    $cred = Get-Credential -UserName $me -Message 'Password of the account that runs the GGM update task'
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force | Out-Null
} else {
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Force | Out-Null
}
"Registered '$TaskName' for ${me}: ${PythonPath} -m ggm update --trigger schedule (in $GgmPath)"

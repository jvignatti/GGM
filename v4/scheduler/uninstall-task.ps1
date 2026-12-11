<# Removes the scheduled task "GGM update". #>
param([string]$TaskName = 'GGM update')
$ErrorActionPreference = 'Stop'
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    "Removed '$TaskName'."
} else {
    "No task named '$TaskName'."
}

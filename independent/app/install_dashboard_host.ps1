param([Parameter(Mandatory=$true)][string]$BundleRoot,
      [Parameter(Mandatory=$true)][string]$TaskName)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$resolvedBundle=(Resolve-Path -LiteralPath $BundleRoot).Path
$hostConfig=Get-Content -LiteralPath (Join-Path $resolvedBundle 'config\session.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$hostUser=$hostConfig.dashboard_user
$pythonPath=Join-Path $resolvedBundle 'runtime\python\Scripts\pythonw.exe'
$runnerPath=Join-Path $resolvedBundle 'app\runner.py'
$arguments='-E -s -X utf8 "'+$runnerPath+'" overlay-watch'
$existing=Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if($existing -and $existing.State -eq 'Running'){
    if($existing.Actions.Execute -ne $pythonPath -or $existing.Actions.Arguments -ne $arguments){throw '状态任务正在运行但指向其他目录，未接管'}
    exit 0
}
$action=New-ScheduledTaskAction -Execute $pythonPath -Argument $arguments -WorkingDirectory $resolvedBundle
$principal=New-ScheduledTaskPrincipal -UserId $hostUser -LogonType Interactive -RunLevel Highest
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $hostUser
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description '独立值守只读状态窗口：显示在主用户，不启动游戏' -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

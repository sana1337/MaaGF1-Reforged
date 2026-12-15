param([Parameter(Mandatory=$true)][string]$BundleRoot,
      [Parameter(Mandatory=$true)][string]$TaskName,
      [Parameter(Mandatory=$true)][string]$GameUser)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$resolvedBundle=(Resolve-Path -LiteralPath $BundleRoot).Path
$pythonPath=Join-Path $resolvedBundle 'runtime\python\Scripts\pythonw.exe'
$runnerPath=Join-Path $resolvedBundle 'app\runner.py'
$action=New-ScheduledTaskAction -Execute $pythonPath -Argument ('-E -s -X utf8 "'+$runnerPath+'" worker') -WorkingDirectory $resolvedBundle
$principal=New-ScheduledTaskPrincipal -UserId $GameUser -LogonType Interactive -RunLevel Highest
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$existing=Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if($existing -and $existing.State -eq 'Running'){throw '目标值守任务已经运行'}
Register-ScheduledTask -TaskName $TaskName -Action $action -Principal $principal -Settings $settings -Description '少女前线独立值守：仅接收显式启动请求，无自动触发器' -Force | Out-Null
& (Join-Path $PSScriptRoot 'install_dashboard_host.ps1') -BundleRoot $resolvedBundle -TaskName ($TaskName+'-Dashboard')
Start-ScheduledTask -TaskName $TaskName

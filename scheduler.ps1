# Задачи планировщика Windows для JobRadar.
# Запуск: powershell -ExecutionPolicy Bypass -File scheduler.ps1          создать или обновить
#         powershell -ExecutionPolicy Bypass -File scheduler.ps1 -Remove  удалить
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $exe) { throw "Не найден pythonw.exe: установи Python и отметь Add to PATH" }
Get-ScheduledTask -TaskName "JobRadar*" -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
if ($Remove) { Write-Host "Задачи JobRadar удалены"; exit 0 }
$opts = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan)
# Панель при входе в Windows: обходит компании в фоне и слушает Telegram
Register-ScheduledTask -TaskName "JobRadar panel" -Settings $opts -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) `
  -Action (New-ScheduledTaskAction -Execute $exe -Argument "cli.py serve --no-browser" -WorkingDirectory $dir) -Description "JobRadar: панель" | Out-Null
# Полный прогон раз в день. Отклики уходят, только если это включено в разделе «Профиль»
Register-ScheduledTask -TaskName "JobRadar daily" -Settings $opts -Trigger (New-ScheduledTaskTrigger -Daily -At "10:00") `
  -Action (New-ScheduledTaskAction -Execute $exe -Argument "cli.py daily" -WorkingDirectory $dir) -Description "JobRadar: ежедневный прогон" | Out-Null
Write-Host "Готово: панель при входе в Windows, прогон каждый день в 10:00"

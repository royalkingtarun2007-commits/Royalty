' Silent stopper for ROYALTY Sovereign AI Service
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "powershell -NoProfile -WindowStyle Hidden -Command ""Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python' -and ($_.CommandLine -match 'royalty_service\.py|web_app\.py|wake_hud\.py') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }""", 0, True

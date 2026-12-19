' Silent launcher for ROYALTY Sovereign AI Service
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\royal\OneDrive\Desktop\project unknown"
WshShell.Run """C:\Users\royal\AppData\Local\Programs\Python\Python311\pythonw.exe"" ""C:\Users\royal\OneDrive\Desktop\project unknown\royalty_service.py""", 0, False

' 双击此文件启动 AI 信息助手（后台无窗口运行）
' 也可以配合开机自启使用

Dim shell, pythonExe, scriptPath
Set shell = CreateObject("WScript.Shell")

' 获取本脚本所在目录
scriptPath = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
pythonExe = "python"

' 无窗口运行 main.py
shell.Run pythonExe & " """ & scriptPath & "\main.py""", 0, False

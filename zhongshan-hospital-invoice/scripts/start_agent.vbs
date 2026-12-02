' 在独立桌面（child_session）内启动 cua_agent.py。
'
' 用法：用电脑操作工具的 open_app 打开本文件，并把 Python 解释器路径和 agent 脚本路径作为参数：
'   open_app "<本文件>" "<python.exe 路径>" "<scripts 目录>"
' 若未传参数，则使用下面的默认值，请按本机情况修改 PYTHON 默认值。
'
' 说明：open_app 对 .vbs 可靠可用；.bat / cmd.exe /c 在独立桌面里不稳定，不要用。

Dim py, scriptDir, sh, cmd, env
If WScript.Arguments.Count >= 2 Then
    py = WScript.Arguments(0)
    scriptDir = WScript.Arguments(1)
Else
    py = "python.exe"
    scriptDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
End If

Set sh = CreateObject("WScript.Shell")
Set env = sh.Environment("Process")
If env("ZS_CUA_DIR") = "" Then env("ZS_CUA_DIR") = "C:\Temp"

cmd = """" & py & """ """ & scriptDir & "\cua_agent.py"""
sh.Run cmd, 0, False   ' 0 = 隐藏窗口；False = 不等待

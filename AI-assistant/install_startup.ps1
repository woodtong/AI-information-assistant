# 注册 AI 信息助手为开机自启 (以管理员身份运行)
# 使用方法: 右键 -> 以 PowerShell 运行

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = (Get-Command python).Source
$MainScript = Join-Path $ScriptDir "main.py"

if (-not (Test-Path $MainScript)) {
    Write-Host "❌ 找不到 main.py: $MainScript" -ForegroundColor Red
    exit 1
}

# 注册到 HKCU 启动项（不需要管理员权限）
$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$TaskName = "AIAssistant"

try {
    # 创建 VBS 脚本以无窗口方式运行
    $VbsContent = @"
CreateObject("WScript.Shell").Run "$PythonExe `"$MainScript`"", 0, False
"@
    $VbsPath = Join-Path $ScriptDir "start_assistant.vbs"
    Set-Content -Path $VbsPath -Value $VbsContent -Encoding UTF8

    # 写注册表
    Set-ItemProperty -Path $RegPath -Name $TaskName -Value $VbsPath

    Write-Host "✅ 开机自启已注册成功！" -ForegroundColor Green
    Write-Host "   VBS 启动脚本: $VbsPath"
    Write-Host "   注册表路径: $RegPath\$TaskName"
    Write-Host ""
    Write-Host "📌 下次开机将自动启动 AI 信息助手（后台运行）" -ForegroundColor Cyan
    Write-Host "📌 如果要立即启动，请运行: python `"$MainScript`"" -ForegroundColor Cyan
} catch {
    Write-Host "❌ 注册失败: $_" -ForegroundColor Red
}

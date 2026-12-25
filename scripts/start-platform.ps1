# 舊入口，保留給既有文件：一律轉給 start.ps1（參數照傳）。
#   .\scripts\start-platform.ps1 [-Install] [-DryRun] [-NoBrowser] ...
& (Join-Path $PSScriptRoot "start.ps1") @args
exit $LASTEXITCODE

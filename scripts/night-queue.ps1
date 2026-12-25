# 夜間佇列（19:00 之後才跑）：實驗 1 重跑、權重微調、精確度探針、預測器重訓、library_run、一致性檢查。
# 每個階段有時間上限，失敗也會繼續下一個；紀錄在 data\night\<日期>\，最後寫 summary.md。
#   .\scripts\night-queue.ps1 -DryRun            # 只列出會跑什麼（白天可以用）
#   .\scripts\night-queue.ps1                    # 全部跑
#   .\scripts\night-queue.ps1 -Only c,d,f        # 只跑某幾個階段
#   .\scripts\night-queue.ps1 -Budget a=480      # 改某階段的時間上限（分鐘）
#   .\scripts\night-queue.ps1 -NotBefore 19:00   # 等到這個時間才開始
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string[]]$Only = @(),
    [string[]]$Budget = @(),
    [switch]$Force,
    [string]$NotBefore = ""
)

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "還沒有 .venv。先執行 .\scripts\start.ps1 -Install"; exit 1 }
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$argv = @("-m", "cellgen_platform.flywheel", "night")
if ($DryRun) { $argv += "--dry-run" }
if ($Force) { $argv += "--force" }
if ($Only.Count -gt 0) { $argv += @("--only", ($Only -join ",")) }
foreach ($b in $Budget) { $argv += @("--budget", $b) }

if ($NotBefore -and -not $DryRun) {
    $start = [datetime]::ParseExact($NotBefore, "HH:mm", $null)
    while ((Get-Date) -lt $start) {
        Write-Host ("等到 {0:HH:mm} 才開始（現在 {1:HH:mm}）" -f $start, (Get-Date))
        Start-Sleep -Seconds 300
    }
}

Push-Location (Join-Path $root "services\platform")
try {
    & $py @argv
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code

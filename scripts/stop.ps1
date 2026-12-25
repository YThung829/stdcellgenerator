# 停止 start.ps1 啟動的 API 與網頁。只停 .run\*.pid 記下的程序（pid 與啟動時間都要對得上），
# 別人開的程式（例如另一個 5173 的 app、手動開的 API）不會被動到。
#   .\scripts\stop.ps1            # 停止
#   .\scripts\stop.ps1 -DryRun    # 只列出會停哪些
[CmdletBinding()]
param([switch]$DryRun)

$root = Split-Path -Parent $PSScriptRoot
$runDir = Join-Path $root ".run"
if (-not (Test-Path $runDir)) {
    Write-Host "沒有 .run 資料夾：start.ps1 沒有啟動過任何程序"
    exit 0
}

$files = @(Get-ChildItem -Path $runDir -Filter "*.pid" -ErrorAction SilentlyContinue)
if ($files.Count -eq 0) {
    Write-Host "沒有記錄中的程序"
    exit 0
}

foreach ($f in $files) {
    $name = $f.BaseName
    $lines = @(Get-Content $f.FullName)
    $procId = [int]$lines[0]
    $stamp = $null
    if ($lines.Count -gt 1) { $stamp = $lines[1].Trim() }
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($null -eq $p) {
        Write-Host "  $name（pid $procId）已經不在了"
        if (-not $DryRun) { Remove-Item $f.FullName -Force -Confirm:$false }
        continue
    }
    $same = $true
    if ($stamp) {
        try {
            $started = [datetime]::Parse($stamp, $null, [System.Globalization.DateTimeStyles]::RoundtripKind)
            $same = [math]::Abs(($p.StartTime - $started.ToLocalTime()).TotalSeconds) -lt 2
        } catch { $same = $true }
    }
    if (-not $same) {
        Write-Host "  $name：pid $procId 現在是別的程式（啟動時間不同），不動它" -ForegroundColor Yellow
        if (-not $DryRun) { Remove-Item $f.FullName -Force -Confirm:$false }
        continue
    }
    if ($DryRun) {
        Write-Host "  [dry-run] 會停止 $name（pid $procId，$($p.ProcessName)）及它的子程序" -ForegroundColor Cyan
        continue
    }
    # /T：連子程序一起停（npm -> node -> vite、uvicorn -> 求解器）
    & taskkill.exe /T /F /PID $procId | Out-Null
    Remove-Item $f.FullName -Force -Confirm:$false
    Write-Host "  已停止 $name（pid $procId）" -ForegroundColor Green
}

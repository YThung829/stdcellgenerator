# 建立權重層（QLoRA 微調）用的 GPU 訓練環境 .venv-train，套件清單由權重層維護：
#   services\platform\cellgen_platform\weights\requirements-train.txt
#   .\scripts\setup-train-env.ps1            # 建立／更新
#   .\scripts\setup-train-env.ps1 -DryRun    # 只列出會做什麼
#   .\scripts\setup-train-env.ps1 -Path D:\kns-core\.venv-train   # 換位置（或沿用 KNS 的環境）
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$Path = "",
    [string]$Python = "3.11"
)

# Not "Stop": uv and pip write ordinary messages to stderr; every step checks its exit code.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Path) { $Path = Join-Path $root ".venv-train" }
$req = Join-Path $root "services\platform\cellgen_platform\weights\requirements-train.txt"
$py = Join-Path $Path "Scripts\python.exe"

if (-not (Test-Path $req)) {
    Write-Host "找不到 $req（權重層還沒寫好這個檔），先不建立" -ForegroundColor Yellow
    exit 1
}
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) { Write-Host ("  [OK]  GPU：" + ((& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader) -join "; ")) }
else { Write-Host "  [!!]  找不到 nvidia-smi：沒有 NVIDIA GPU 也能建環境，但不能訓練" -ForegroundColor Yellow }

$uv = Get-Command uv -ErrorAction SilentlyContinue
$steps = @()
if (-not (Test-Path $py)) {
    if ($uv) { $steps += ,@("建立 $Path（uv venv --python $Python）", { & uv venv --python $Python $Path }) }
    else { $steps += ,@("建立 $Path（py -$Python -m venv）", { & py "-$Python" -m venv $Path }) }
}
if ($uv) { $steps += ,@("安裝 $req", { & uv pip install --python $py -r $req }) }
else { $steps += ,@("安裝 $req", { & $py -m pip install -r $req }) }
$steps += ,@("檢查 torch 與 CUDA", { & $py -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())" })

foreach ($s in $steps) {
    if ($DryRun) { Write-Host "  [dry-run] $($s[0])" -ForegroundColor Cyan; continue }
    Write-Host "  -> $($s[0])"
    & $s[1]
    if ($LASTEXITCODE) { Write-Host "失敗：$($s[0])" -ForegroundColor Red; exit 1 }
}
if (-not $DryRun) {
    Write-Host "完成。平台會自動找 $Path；放在別處時設定 CELLGEN_WEIGHTS_TRAIN_PYTHON=$py" -ForegroundColor Green
}

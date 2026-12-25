# 一鍵啟動：檢查環境 -> (可選)安裝 -> 啟動 API 與網頁 -> 等健康檢查 -> 打開瀏覽器
#
# 用法（在 repo 根目錄的 PowerShell）:
#   .\scripts\start.ps1              # 啟動
#   .\scripts\start.ps1 -Install     # 第一次：建 .venv、裝套件、npm install，再啟動
#   .\scripts\start.ps1 -DryRun      # 只列出會做什麼，不真的做
#   .\scripts\start.ps1 -NoWeb -ApiPort 8001 -NoBrowser   # 只開 API（測試用）
# 停止：.\scripts\stop.ps1（只停這個腳本啟動的程序）
[CmdletBinding()]
param(
    [switch]$Install,
    [switch]$DryRun,
    [switch]$NoBrowser,
    [switch]$NoWeb,
    [int]$ApiPort = 8000,
    [int]$WebPort = 5180,
    [int]$TimeoutSec = 180
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$runDir = Join-Path $root ".run"
$venv = Join-Path $root ".venv"
$py = Join-Path $venv "Scripts\python.exe"
$env:PYTHONUTF8 = "1"          # 中文 Windows 是 cp950；引擎的輸出要用 UTF-8 讀
$env:PYTHONIOENCODING = "utf-8"
# uv 裝的 Python 放在 repo 裡（.python），不放 %APPDATA%：那裡的檔案可能只有某個 app 看得到，
# 換一個終端機就變成「No Python」
$env:UV_PYTHON_INSTALL_DIR = Join-Path $root ".python"

function Say([string]$msg) { Write-Host $msg }
function Ok([string]$msg) { Write-Host "  [OK]  $msg" -ForegroundColor Green }
function Warn([string]$msg) { Write-Host "  [!!]  $msg" -ForegroundColor Yellow }
function Bad([string]$msg) { Write-Host "  [XX]  $msg" -ForegroundColor Red }

function Step([string]$desc, [scriptblock]$action) {
    if ($DryRun) {
        Write-Host "  [dry-run] $desc" -ForegroundColor Cyan
        return $null
    }
    Say "  -> $desc"
    # uv, npm and pip write ordinary messages to stderr. With "Stop", Windows PowerShell 5.1 turns
    # the first one into an error when the output is redirected. Real failures are the exit codes
    # checked in $action, and `throw` still stops the script.
    $ErrorActionPreference = "Continue"
    return & $action
}

function Test-Port([int]$port) {
    try {
        $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
        return ($null -ne $c)
    } catch {
        return $false
    }
}

function Get-Ready([int]$port) {
    try {
        # Windows PowerShell 5.1 decodes JSON without a charset as Latin-1: read the bytes as UTF-8.
        $r = Invoke-WebRequest -Uri "http://localhost:$port/api/platform/health/ready" -TimeoutSec 5 -UseBasicParsing
        $text = [System.Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
        return ($text | ConvertFrom-Json)
    } catch {
        $script:lastError = $_.Exception.Message
        return $null
    }
}
$script:lastError = ""

Set-Location $root
Say ""
Say "=== 1. 檢查環境 ==="

# Python 3.11 venv
$hasVenv = Test-Path $py
if ($hasVenv) {
    $ver = ""
    try { $ver = "$(& $py -c "import sys; print('%d.%d' % sys.version_info[:2])")".Trim() } catch { }
    if (-not $ver) {
        $hasVenv = $false
        if ($Install) { Warn ".venv 壞了（找不到它的 Python），等一下會重建" }
        else { Bad ".venv 壞了（找不到它的 Python）。重建：.\scripts\start.ps1 -Install" }
    }
    elseif ([version]$ver -ge [version]"3.11") { Ok "Python $ver（.venv）" }
    else { Bad "Python 版本是 $ver，需要 3.11 以上。重建：.\scripts\start.ps1 -Install"; $hasVenv = $false }
} else {
    if ($Install) { Warn "還沒有 .venv，等一下會建立" } else { Bad "還沒有 .venv。請加 -Install：.\scripts\start.ps1 -Install" }
}

# Node
$node = Get-Command node -ErrorAction SilentlyContinue
if ($node) { Ok ("Node " + (& node --version)) }
elseif (-not $NoWeb) { Bad "沒有 Node.js。請到 https://nodejs.org 安裝 LTS 版" }

# Ollama + model
$model = $env:CELLGEN_AGENT_MODEL
if (-not $model) { $model = "qwen3:8b" }
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
try {
    $tags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2
    $names = @($tags.models | ForEach-Object { $_.name })
    if ($names -contains $model -or $names -contains "$model`:latest") { Ok "Ollama 開著，模型 $model 已下載" }
    else { Warn "Ollama 開著，但沒有模型 $model。執行：ollama pull $model（AI 功能才需要）" }
} catch {
    if ($ollama) { Warn "Ollama 沒開。執行：ollama serve（AI 功能才需要，求解不需要）" }
    else { Warn "沒有裝 Ollama（AI 功能才需要）。到 https://ollama.com 下載" }
}

# Install
if ($Install) {
    Say ""
    Say "=== 2. 安裝 ==="
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $hasVenv) {
        if ($uv) {
            Step "建立 .venv（uv venv --python 3.11）" { & uv venv --clear --python 3.11 $venv; if ($LASTEXITCODE) { throw "uv venv 失敗" } }
        } else {
            Step "建立 .venv（py -3.11 -m venv）" { & py -3.11 -m venv --clear $venv; if ($LASTEXITCODE) { throw "需要 Python 3.11：到 python.org 安裝，或先裝 uv" } }
        }
    }
    $pkgs = @("-e", "engine[dev,mcp]", "-e", "services/api[dev]", "-e", "services/worker", "-e", "services/platform[dev,mcp,analytics]")
    if ($uv) {
        Step "安裝 Python 套件（uv pip install -e engine services/api services/worker services/platform）" {
            & uv pip install --python $py @pkgs; if ($LASTEXITCODE) { throw "pip install 失敗" } }
    } else {
        Step "安裝 Python 套件（pip install -e engine services/api services/worker services/platform）" {
            & $py -m pip install @pkgs; if ($LASTEXITCODE) { throw "pip install 失敗" } }
    }
    if (-not $NoWeb) {
        Step "安裝網頁套件（npm --prefix apps/web install）" {
            & npm.cmd --prefix apps/web install; if ($LASTEXITCODE) { throw "npm install 失敗" } }
    }
} elseif (-not $hasVenv -and -not $DryRun) {
    exit 1
}

Say ""
Say "=== 3. 啟動 ==="
Step "建立 .run/ 放 pid 與 log" {
    New-Item -ItemType Directory -Force $runDir | Out-Null
    Set-Content -Path (Join-Path $runDir ".gitignore") -Value "*" -Encoding ascii
}

function Start-Tracked([string]$name, [string]$exe, [string[]]$argv) {
    $log = Join-Path $runDir "$name.log"
    $err = Join-Path $runDir "$name.err.log"
    $p = Start-Process -FilePath $exe -ArgumentList $argv -WorkingDirectory $root -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $log -RedirectStandardError $err
    # pid + start time: stop.ps1 kills only this exact process, never a reused pid
    $stamp = $p.StartTime.ToString("o")
    Set-Content -Path (Join-Path $runDir "$name.pid") -Value "$($p.Id)`n$stamp" -Encoding ascii
    Ok "$name 已啟動（pid $($p.Id)，log 在 .run\$name.log）"
}

# 換了 port：網頁要知道 API 在哪，API 也要允許那個網頁來呼叫
if ($ApiPort -ne 8000) { $env:VITE_API_BASE = "http://localhost:$ApiPort" }
if ($WebPort -ne 5180) { $env:CELLGEN_CORS_ORIGINS = "http://localhost:$WebPort,http://127.0.0.1:$WebPort" }

$apiArgs = @("-X", "utf8", "-m", "uvicorn", "cellgen_api.main:app", "--port", "$ApiPort", "--app-dir", "services/api")
if (Test-Port $ApiPort) {
    Warn "port $ApiPort 已經有程式在用；如果是本平台的 API 就直接用它（不重開）"
} else {
    Step "啟動 API：python $($apiArgs -join ' ')" { Start-Tracked "api" $py $apiArgs }
}

if (-not $NoWeb) {
    $webArgs = @("/c", "npm", "--prefix", "apps/web", "run", "dev", "--", "--port", "$WebPort", "--strictPort")
    if (Test-Port $WebPort) {
        Warn "port $WebPort 已經有程式在用；如果是本平台的網頁就直接用它"
    } else {
        Step "啟動網頁：npm --prefix apps/web run dev -- --port $WebPort --strictPort" {
            Start-Tracked "web" $env:ComSpec $webArgs }
    }
}

Say ""
Say "=== 4. 等健康檢查 http://localhost:$ApiPort/api/platform/health/ready ==="
if ($DryRun) {
    Write-Host "  [dry-run] 每 2 秒查一次，最多 $TimeoutSec 秒" -ForegroundColor Cyan
} else {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $ready = $null
    while ((Get-Date) -lt $deadline) {
        $ready = Get-Ready $ApiPort
        if ($ready -and $ready.ready) { break }
        Start-Sleep -Seconds 2
    }
    if ($null -eq $ready) {
        if ($script:lastError -match "503") { Bad "API 開了，但平台沒有啟動成功。看 .run\api.err.log" }
        else { Bad "API 在 $TimeoutSec 秒內沒有回應（$($script:lastError)）。看 .run\api.err.log" }
        exit 1
    }
    foreach ($prop in $ready.components.PSObject.Properties) {
        $c = $prop.Value
        if ($c.ok) { Ok ("{0,-12} {1}" -f $prop.Name, $c.message) }
        elseif ($c.required) { Bad ("{0,-12} {1}  -> {2}" -f $prop.Name, $c.message, $c.fix) }
        else { Warn ("{0,-12} {1}  -> {2}" -f $prop.Name, $c.message, $c.fix) }
    }
    if (-not $ready.ready) { Bad "還不能用：$($ready.summary)"; exit 1 }
    Ok "平台可以用了"
}

Say ""
if ($NoWeb) {
    Say "API   http://localhost:$ApiPort/docs"
} else {
    Say "網頁  http://localhost:$WebPort/"
    Say "API   http://localhost:$ApiPort/docs"
    if (-not $NoBrowser) {
        Step "打開瀏覽器 http://localhost:$WebPort/" { Start-Process "http://localhost:$WebPort/" }
    }
}
Say "停止：.\scripts\stop.ps1"

# AG-UI demo: watch every step of a run as a live event stream (SSE).
#
# Usage (PowerShell, repo root, platform running):
#   .\examples\agents\agui-demo.ps1                       # one-click solve of INV_X1, no LLM needed
#   .\examples\agents\agui-demo.ps1 -Mode agent           # the local agent (needs Ollama + qwen3:8b)
#   .\examples\agents\agui-demo.ps1 -Cell NAND2_X1 -Raw   # print the raw "data: {...}" lines
#
# This is the same stream station 3 of the web UI shows.
# Protocol details: docs/agent-protocols.md (section 3).
[CmdletBinding()]
param(
    [string]$Api = "http://localhost:8000",
    [string]$Cell = "INV_X1",
    [string]$Preset = "FinFET_4T_SH",
    [ValidateSet("solve", "agent")] [string]$Mode = "solve",
    [int]$TimeLimit = 30,
    [string]$Task = "排這顆 cell",
    [switch]$Raw
)
$ErrorActionPreference = "Stop"

$run = [guid]::NewGuid().ToString("N").Substring(0, 8)
$input_ = @{
    threadId = "t-$run"; runId = "r-$run"
    state = @{ cell = $Cell; preset = $Preset; time_limit = $TimeLimit }
    messages = @(@{ id = "m1"; role = "user"; content = $Task })
    tools = @(); context = @(); forwardedProps = @{ mode = $Mode }
}
$body = [System.Text.Encoding]::UTF8.GetBytes(($input_ | ConvertTo-Json -Depth 10))

$req = [System.Net.HttpWebRequest]::Create("$Api/api/platform/agui")
$req.Method = "POST"
$req.ContentType = "application/json; charset=utf-8"
$req.Accept = "text/event-stream"
$req.Timeout = 900000
$req.ReadWriteTimeout = 900000
$s = $req.GetRequestStream(); $s.Write($body, 0, $body.Length); $s.Close()
$resp = $req.GetResponse()
$reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)

Write-Host ("AG-UI：{0} / {1}，模式 {2}" -f $Cell, $Preset, $Mode) -ForegroundColor Cyan
while (-not $reader.EndOfStream) {
    $line = $reader.ReadLine()
    if (-not $line.StartsWith("data: ")) { continue }
    if ($Raw) { Write-Host $line; continue }
    $e = $line.Substring(6) | ConvertFrom-Json
    switch ($e.type) {
        "RUN_STARTED"         { Write-Host ">> 開始" -ForegroundColor Cyan }
        "STATE_SNAPSHOT"      { Write-Host ("  狀態：episode {0}，{1}，最佳分數 {2}" -f $e.snapshot.episode_id, $e.snapshot.status, $e.snapshot.best_objective) }
        "STEP_STARTED"        { Write-Host ("— {0}" -f $e.stepName) -ForegroundColor DarkGray }
        "TEXT_MESSAGE_CONTENT" { Write-Host -NoNewline $e.delta }
        "TEXT_MESSAGE_END"    { Write-Host "" }
        "TOOL_CALL_START"     { Write-Host ("  [工具] {0}" -f $e.toolCallName) -ForegroundColor Yellow }
        "TOOL_CALL_RESULT"    {
            $r = $e.content | ConvertFrom-Json
            if ($r.status) { Write-Host ("     → {0}，分數 {1}，通過驗證 {2}" -f $r.status, $r.objective, $r.verifier_pass) }
            elseif ($r.refused) { Write-Host ("     → 被擋下：{0}" -f $r.nudge) -ForegroundColor Yellow }
        }
        "CUSTOM"              { if ($e.name -eq "briefing") { Write-Host ("  [簡報] 這一輪給 AI 看的知識條目：{0}" -f (($e.value.shown_entry_ids) -join ", ")) } }
        "RUN_FINISHED"        {
            $r = $e.result
            Write-Host ("== 結束：{0}，最佳分數 {1}，通過驗證 {2}" -f $r.outcome, $r.best_objective, $r.verified) -ForegroundColor Green
            if ($r.checks) { Write-Host ("  三個檢查：求解={0} 結構={1} 邏輯LVS={2}" -f $r.checks.solver, $r.checks.structure, $r.checks.lvs) }
            foreach ($f in $r.files) { Write-Host ("  檔案 {0,-8} {1}{2}" -f $f.kind, $(if ($f.url -match "^https?://") { "" } else { $Api }), $f.url) }
        }
        "RUN_ERROR"           { Write-Host ("XX 錯誤 {0}：{1}" -f $e.code, $e.message) -ForegroundColor Red }
    }
}
$reader.Close(); $resp.Close()

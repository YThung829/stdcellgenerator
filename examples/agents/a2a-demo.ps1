# A2A demo: another agent hands this platform a "lay out this cell" task.
#
# Usage (PowerShell, repo root, platform running):
#   .\examples\agents\a2a-demo.ps1                                  # INV_X1 on FinFET_4T_SH
#   .\examples\agents\a2a-demo.ps1 -Cell NAND2_X1
#   .\examples\agents\a2a-demo.ps1 -NetlistFile examples\try-me\4-ao21-new.cdl
#   .\examples\agents\a2a-demo.ps1 -Text "route INV_X1 on FinFET_4T_SH"
#
# A2A callers count as cloud callers: they never see confidential designs.
# A netlist you send here is not confidential, but if the platform already has
# the same netlist marked confidential, the task is rejected.
# Protocol details: docs/agent-protocols.md (section 2).
[CmdletBinding()]
param(
    [string]$Api = "http://localhost:8000",
    [string]$Cell = "INV_X1",
    [string]$Preset = "FinFET_4T_SH",
    [string]$NetlistFile = "",
    [string]$Text = "",
    [ValidateSet("solve", "agent")] [string]$Mode = "solve",
    [int]$TimeLimit = 30
)
$ErrorActionPreference = "Stop"
$a2a = "$Api/api/platform/a2a"

# WebClient with UTF-8 both ways: Windows PowerShell 5.1's Invoke-RestMethod
# would decode the Chinese text in the replies as Latin-1.
function New-Client {
    $wc = New-Object System.Net.WebClient
    $wc.Encoding = [System.Text.Encoding]::UTF8
    $wc.Headers["Content-Type"] = "application/json; charset=utf-8"
    return $wc
}
function Get-Json([string]$uri) { return (New-Client).DownloadString($uri) | ConvertFrom-Json }
function Invoke-Rpc([string]$method, $params, [int]$id = 1) {
    $body = @{ jsonrpc = "2.0"; id = $id; method = $method; params = $params } | ConvertTo-Json -Depth 20
    $r = (New-Client).UploadString($a2a, "POST", $body) | ConvertFrom-Json
    if ($r.error) { throw "A2A error $($r.error.code): $($r.error.message)" }
    return $r.result
}

Write-Host "1) 拿 agent card" -ForegroundColor Cyan
$card = Get-Json "$Api/.well-known/agent-card.json"
Write-Host ("   {0}：{1}" -f $card.name, $card.description)
foreach ($s in $card.skills) { Write-Host ("   - 技能 {0}：{1}" -f $s.id, $s.name) }

Write-Host "2) 送任務（不等，之後用 tasks/get 查）" -ForegroundColor Cyan
if ($Text) {
    $part = @{ kind = "text"; text = $Text }
} else {
    $data = @{ skill = "layout-cell"; preset = $Preset; mode = $Mode; time_limit = $TimeLimit }
    if ($NetlistFile) {
        $data.netlist_text = [System.IO.File]::ReadAllText((Resolve-Path $NetlistFile), [System.Text.Encoding]::UTF8)
    } else {
        $data.cell = $Cell
    }
    $part = @{ kind = "data"; data = $data }
}
$msg = @{ role = "user"; messageId = ("m-" + [guid]::NewGuid().ToString("N").Substring(0, 8)); kind = "message"; parts = @($part) }
$task = Invoke-Rpc "message/send" @{ message = $msg; configuration = @{ blocking = $false } }
Write-Host ("   任務 {0}，狀態 {1}" -f $task.id, $task.status.state)

Write-Host "3) 等它做完" -ForegroundColor Cyan
$done = @("completed", "failed", "canceled", "rejected")
$n = 2
while ($done -notcontains $task.status.state) {
    Start-Sleep -Seconds 1
    $task = Invoke-Rpc "tasks/get" @{ id = $task.id } $n
    $n++
    Write-Host ("   ... {0}" -f $task.status.state)
}

if ($task.status.state -ne "completed") {
    $why = ""
    if ($task.status.message) { $why = ($task.status.message.parts | ForEach-Object { $_.text }) -join " " }
    Write-Host ("任務沒有完成：{0} {1}" -f $task.status.state, $why) -ForegroundColor Yellow
    exit 1
}

$summary = ($task.artifacts | Where-Object { $_.name -eq "summary" }).parts[0].data
$files = ($task.artifacts | Where-Object { $_.name -eq "files" }).parts[0].data
Write-Host "4) 結果" -ForegroundColor Cyan
Write-Host ("   episode   {0}" -f $summary.episode_id)
Write-Host ("   cell      {0} / {1}" -f $summary.cell, $summary.preset)
Write-Host ("   通過驗證  {0}" -f $summary.verified)
Write-Host ("   分數      {0}" -f $summary.objective)
Write-Host ("   三個檢查  求解={0}  結構={1}  邏輯LVS={2}" -f $summary.checks.solver, $summary.checks.structure, $summary.checks.lvs)
if ($files) {
    foreach ($f in $files.files) { Write-Host ("   檔案      {0,-8} {1}{2}" -f $f.kind, $(if ($f.url -match "^https?://") { "" } else { $Api }), $f.url) }
}

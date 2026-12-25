# 給 Agent 用的範例

三種接法，都走同一個 Action API。完整說明：[docs/agent-protocols.md](../../docs/agent-protocols.md)。

*English: ready-to-run examples for the three agent protocols. Start the platform first
(`.\scripts\start.ps1`).*

| 檔案 | 協定 | 做什麼 |
|---|---|---|
| [`mcp-config.json`](mcp-config.json) | MCP | 給 Claude Code（`.mcp.json`）等工具型 agent。操作者是 `cloud_model`：看不到機密設計 |
| [`opencode.json`](opencode.json) | MCP | 給 opencode 接**本機**模型。操作者是 `local_model` |
| [`a2a-demo.ps1`](a2a-demo.ps1) | A2A | 別的 agent 丟一個「排這顆 cell」的任務過來，等它做完，印出結果 |
| [`agui-demo.ps1`](agui-demo.ps1) | AG-UI | 即時看每一步（和網頁第 3 站同一個事件流） |

> 路徑 `D:/STDcellgenerator` 換成你自己的 repo 位置。

## 1. MCP（Claude Code）

```powershell
claude mcp add cellgen-platform -e CELLGEN_API_URL=http://localhost:8000 -- D:/STDcellgenerator/.venv/Scripts/python.exe -m cellgen_platform.mcp_server
```

然後對 agent 說：「用 cellgen-platform 的 `layout_cell` 排 NAND2_X1，製程 FinFET_4T_SH」。

## 2. A2A

```powershell
.\examples\agents\a2a-demo.ps1                                   # 排 INV_X1
.\examples\agents\a2a-demo.ps1 -Cell NAND2_X1
.\examples\agents\a2a-demo.ps1 -Text "route INV_X1 on FinFET_4T_SH"
.\examples\agents\a2a-demo.ps1 -NetlistFile examples\try-me\4-ao21-new.cdl
```

2026-12-25 實測（節錄；另開一個資料夾的平台，port 8011）：

```text
2) 送任務（不等，之後用 tasks/get 查）
   任務 task_43cbf8d88a77，狀態 working
3) 等它做完
   ... completed
4) 結果
   cell      INV_X1 / FinFET_4T_SH
   通過驗證  True
   分數      1021.0
   三個檢查  求解=True  結構=True  邏輯LVS=True
```

**機密保護：** 如果平台裡已經有一份同樣內容、標成機密的電路，A2A 任務會被拒絕：

```text
3) 等它做完
   ... rejected
任務沒有完成：rejected 這份電路是機密，雲端呼叫者不能使用（confidential netlist）
```

## 3. AG-UI

```powershell
.\examples\agents\agui-demo.ps1                     # 一鍵求解，不需要 AI 模型
.\examples\agents\agui-demo.ps1 -Mode agent         # 本機 AI（要 Ollama + qwen3:8b）
.\examples\agents\agui-demo.ps1 -Raw                # 看原始的 data: {...} 事件
```

2026-12-25 實測（節錄）：

```text
AG-UI：NAND2_X1 / FinFET_4T_SH，模式 solve
>> 開始
— turn 1
  [工具] solve_full
     → OPTIMAL，分數 3040.0，通過驗證 True
— turn 2
  [工具] finish
== 結束：success，最佳分數 3040.0，通過驗證 True
  三個檢查：求解=True 結構=True 邏輯LVS=True
```

兩個腳本都在 Windows PowerShell 5.1 實測過。用 `-Api http://localhost:8001` 換 API 位置。

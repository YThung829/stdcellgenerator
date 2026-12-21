# Knowledge-Native Systems（知識原生系統）

一套讓應用「越用越強」的系統設計框架：每一次使用都留下有型別、經過獨立驗證的經驗，經驗流入多層知識（顯式條目、隱式預測器、模型權重），再回到下一次操作。

大部分系統的做法是把 agent 接到既有應用上（agent-attached）。這份框架要的是另一件事：**應用本身從設計上就是一台知識收集器**，人和 agent 走同一條路、由驗證器判對錯、學到的東西有歸因、由證據升級。

## 給誰用

主要讀者是 **coding agent**。把這個資料夾交給它，它就能：

1. 理解一個既有系統（入口、狀態、檢查、記錄、使用情境）
2. 為它設計資料飛輪（task、動作、驗證器、分數、知識層）
3. 做差距分析，排出不會破壞既有情境的分階段改造計畫
4. 分階段實作並驗收

也支援從零開始蓋一個新系統。

## 檔案

| 檔案 | 內容 |
|---|---|
| [`SKILL.md`](SKILL.md) | coding agent 的操作流程（入口，從這裡開始） |
| [`SPEC.md`](SPEC.md) | 設計規範：十條原則、元件契約、不變式、符合等級 L0–L4、反模式 |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | 架構說明：分層、資料模型、流程、三種轉速、從零與改造的順序 |
| [`templates/`](templates/) | 每個階段的產出範本 |
| [`reference/cellgenerator.md`](reference/cellgenerator.md) | 參考實作的元件對照、落地做法、踩過的坑、已知差距 |

## 怎麼用

**在 Claude Code 裡**：把這個資料夾複製到目標 repo 的 `.claude/skills/knowledge-native/`，然後說：

```
用 knowledge-native 分析這個系統，先做到階段 1
```

**其他 coding agent**：把整個資料夾放進目標 repo，請它先讀 `SKILL.md` 並照流程做。

每個階段結束，agent 會停下來請你確認產出，才進下一階段。

## 狀態

版本 0.1。參考實作是本 repo 的 CellGenerator 平台（`services/platform/`），目前達到 L3，L4 部分完成。

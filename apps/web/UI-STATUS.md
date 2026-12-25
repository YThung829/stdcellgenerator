# UI status (guided stations, v2)

Updated 2026-12-25 16:20. Dev server: http://localhost:5180 (API http://localhost:8000, data copy `data/platform-dev`).

## Done

- **Landing 「從這裡開始」** (`#/start`, default): six numbered station cards with 完成／你在這裡／還沒開始,
  「第一次用？跟著做」 tour mode, 「繼續：第 N 站」, current-work summary, advanced tools below.
- **Same frame on every station** (`src/guide/StationFrame.tsx`): stepper 「第 N 站／共 6 站」, title,
  three boxes 要做什麼／要看什麼／東西在哪 (with 「指給我看」 that scrolls to and frames the thing to look at),
  「唸給我聽」 (Web Speech, zh-TW voice when present). The sticky bottom bar holds 上一站, one line that says
  what to press now, the station's one action button, and 下一站; when the station is done the line becomes
  「完成！」 and 下一站 takes the colour and the keyboard focus. Prerequisites missing
  → plain notice with a button to the station that is needed.
- **Station 1 放電路**: 4 sample cells (INV_X1 suggested) or upload .cdl/.sp/.spice (drag or button);
  「這是客戶設計（不外流）」 checkbox (default on for uploads); 「讀到了什麼」 shows source, cell count,
  transistor count, and a cell picker when the file has several cells.
- **Station 2 選製程**: 3 common process cards + 「顯示更多製程」 (6 harder ones), one plain line each.
- **Station 3 開始排版**: 「AI 幫我做」 / 「一鍵求解」 / 「我自己來」. Live view over AG-UI (`POST /agui`,
  own fetch + SSE parser, no extra package); every event becomes a plain sentence (tool names mapped to
  words, briefing → 「AI 先讀了系統給的提示：N 條建議…」). Falls back to REST (create episode + act
  solve_full, or /agent/runs polling) if AG-UI is missing. Run state lives outside React, so leaving the
  page does not lose it; choosing another cell or process drops the old run. 「一鍵求解」 opens the episode as
  operator `human` first and passes its id to AG-UI. No layout found → 「不是你做錯了」 with three ways on, and
  the station does not count as done. 「我自己來」 opens the Workbench on a new episode, with a bar that leads
  back to station 3, where the button is then 「我做完了」.
- **Station 4 看結果**: engine PNG (falls back to the SVG LayoutView), three checks 求解／結構／邏輯 LVS each
  with icon + colour + word and a plain reason, area / wirelength / vias / score vs the best record
  (`/bridge/best-known`, fallback: scan of episodes), 「這是什麼？」 on every term, 「我看完了」.
- **Station 5 拿檔案**: `GET /episodes/{id}/files` list (PNG, layout JSON, .res, .var, .log; GDS/LEF shown
  grey as 「這次沒有」), client-made HTML report (large type, picture inside), 「全部下載」 = one .zip with
  every file and the report (`src/guide/zip.ts`, no package), folder path with copy buttons.
- **Station 6 教系統**: 好／不好 + one line → Action API `finish` (operator human) while the episode is open
  (AG-UI solve runs with `finish:false` so the person closes it), else `/episodes/{id}/note`.
  「系統學到了什麼」: entries the AI saw/cited (`/knowledge/attribution` + briefing ids), entries updated by
  this episode, predictor version used, and the precision gate: how many entries passed (0 today, 「這是正常的」),
  how many are collecting evidence, and what the closest one still needs. 「回到起點，再做一顆」.
- **系統狀態** (`#/status`): calm rotating flywheel (pause button, off with prefers-reduced-motion or the
  動畫 setting; 立即執行 / 暫停自動執行 call `/flywheel/tick`, `/pause`, `/resume`) with live counts from `/flywheel/status` + `/stats`; health checklist from `/health/ready`
  with fix hints; recent promotions; table of F1–F13 with numbers, last/next run.
- **給 Agent 用** (`#/agents`): live A2A card with copy, A2A / MCP / AG-UI / REST snippets with copy buttons.
- **Reading settings** (top right 「閱讀設定」): text size 標準／大／特大, spacing 標準／加寬, animation on/off,
  saved in localStorage.
- **Advanced pages kept** (`#/knowledge`, `#/training`, `#/experiment`, `#/develop`, `#/workbench[/ep]`,
  `#/episodes`) under 「進階工具」, with a back bar. The dev zone only boots a sandbox when opened, then stays
  mounted. Added: fine-tuning panel on 訓練 (`/weights`), 待辦 tab in 開發區 (`/devzone/backlog`, copy
  `suggestion`), predictor panel now shows the active version and the train gate decision.
- Tokens: cream paper `#faf6ee`, text `#2f2b26` (12.6:1), deep clay primary `#9a3f22` (white text 6.8:1),
  body 19px, lead 23px, h1 34px, line height 1.7, Atkinson Hyperlegible + Noto Sans TC / JhengHei.
- The old pages are shown at 1.35× and follow the reader's text size (`.studio` in `index.css`); their inks are darker.
- Contrast scan (4.5:1) on all 16 pages: 0 failures; a planted 2.0:1 element was found by the same scan. Focus ring 3px blue, skip link, aria-current on
  stepper/nav, live regions for run progress and copy.

## Review fixes (UI-REVIEW.md)

| Item | State |
|---|---|
| P0-1 action off the screen | Fixed: the action lives in the bottom bar on stations 3, 4, 5, 6 |
| P0-2 narrow windows, 200% zoom | Fixed: compact bar and stepper, 「選單」 button, bar not sticky under 560 px height |
| P1-1 help note clipped | Fixed: native popover in the top layer, Esc returns focus |
| P1-2 focus lost after a press | Fixed: focus goes to 下一站, the live view, or 「系統學到了什麼」 |
| P1-3 bar covers the focused item | Fixed: `scroll-padding` |
| P1-4 tour clears work silently | Fixed: asks first; stations 1 and 2 say a finished run must be solved again |
| P1-5 same words on station and button | Fixed: the button is 「啟動」 |
| P1-6 全部下載 is not everything | Fixed: one .zip, HTML report |
| P1-7 advanced pages small and pale | Fixed: zoom, inks, Workbench columns scroll |
| P1-8 help buttons share one name | Fixed: round 「?」 named after its term; the first on a page keeps the words |
| P1-10 a stop throws away a good result | Fixed: after 停下來 the page polls `GET /episodes/{id}` until it is closed, then offers the result |
| P1-11 news below the screen | Fixed: a box at the top says what it does now, the best result so far, and the time |
| P1-12 no way back from the workbench | Fixed: a bar with 「回到第 3 站」; station 3 then offers 「我做完了」 |
| P1-13 wrong message when the API is off | Fixed: 「連不上系統」 with `.\scripts\start.ps1` to copy; one notice on 系統狀態 |
| P1-14 flywheel unreadable at 375 px | Fixed: a list on narrow windows; 18 px labels in the drawing |
| P1-15 one error empties the page | Fixed: error boundary around the page, the top bar stays |
| P1-16 thin font on advanced pages | Fixed: they use the reading font |
| P1-9 one-click run recorded as the AI's | Episode: fixed in the UI. Its `solve_full` step is still logged as `local_model` (backend) |

P2 done: 1 (shorter), 2, 3, 4, 5, 6 (folder path once), 8, 9, 10, 11, 12, 16, 18, and most of the wording table.

**P2 not done:**

- 7: the engine writes its run folder across the top of each layout picture. Its height differs per cell (5% to 12%),
  so a fixed crop would be wrong. Best fixed in the engine: use the cell name as the title.
- 13, 14, 15 (給 Agent 用): links to each part, separate names for the copy buttons, folding the card JSON, Chinese
  only in the skill texts, and a note that the curl lines need Git Bash.
- 17: small labels in the Agent 工作台 drawing.

## Checked (built-in browser)

- 1440×900, 1366×650, 720×450 and 375×812; text 特大 + spacing 加寬 at 1440 and 375: no sideways scrolling.
- All six stations at 1440 and at 375 px after the last fixes. An AI run that ended by itself (INV_X1), and one
  stopped after a result (NAND2_X1, closed as `success`). API off and a page error, both simulated in the browser.
- Full flows: one-click (INV_X1, NAND2_X1, AOI21_X1), AI with the local model (INV_X1), manual (NAND2_X1),
  upload with two cells marked as customer design, bad upload, stop, no layout found.

## Known gaps

- The engine does not produce GDS or LEF, so station 5 shows them as 「這次沒有」.
- Feedback on an episode the AI already closed is saved as a note; there is no `feedback` action for closed
  episodes (the UI uses one as soon as `/meta` lists it).
- `protocols/agui.py` logs solve-mode steps as `local_model`.
- The sandbox in 開發區 needs the `opencode` CLI, which is not installed here; the page says how to install it.
  It also cannot start under `uvicorn --reload` on Windows.
- A one-click run that is stopped before it has a result leaves its episode open (進行中).
- Not tested: a real screen reader, hearing 唸給我聽, a real download to disk, a reader with dyslexia.
- Lint: two `react(only-export-components)` warnings in `platform/ui.tsx`, there before this work.

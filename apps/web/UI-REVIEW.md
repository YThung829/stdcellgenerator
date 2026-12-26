# UI review: guided stations and advanced pages

Second review, 2026-12-26. It replaces the first one (2026-12-25), whose findings are listed at the end with their result today.

**Verdict: ready to present.** No P0 or P1 is open. Two things to do on the presenting computer first:

1. Press 「唸給我聽」 once in the browser you will use. Nobody has heard it yet.
2. Open Ollama before showing 「AI 幫我做」. 「一鍵求解」 works without it.

**P0** = the reader gets stuck. **P1** = the reader is misled, loses work or their place, or cannot read it. **P2** = polish.

## How it was checked

- In the built-in browser, against a separate API on a copy of the data. The live system was not operated.
- Stations 1 to 6 with `examples/try-me/4-ao21-new.cdl` and 「一鍵求解」, at 1440×900 and 1280×720.
- Stations 1 to 6 with INV_X1 at 375×812 and at 720×450 (the same as 200% zoom on a 1440×900 screen).
- Two real 「AI 幫我做」 runs on NAND2_X1, **before** the fixes below: one stopped with 「停下來」 after a checked layout existed, one left and reopened, which ended by itself. Both showed 「完成」 with the checked layout.
- After the fixes, the AI path was started once with the local AI switched off. A full AI run was not repeated.
- Every advanced page, with real data.
- Trouble cases: see the table below.
- A script measured text size, contrast, line length, italics, button height and sideways scrolling on every page.
- Every station was walked again after the last change. Build and lint pass (2 old lint warnings in `platform/ui.tsx`).

## Found and fixed in this review

### P1

| # | What was wrong | Now |
|---|---|---|
| R1 | Reloading the page during a run: station 3 said 「還沒開始」, although the system had saved a good layout | It waits for the record, then shows 「完成」 with that layout. No layout: 「上次的排版沒有做完」 and 「啟動」. It gives up after 90 seconds, and 「不等了，重新排」 is there all the time |
| R2 | Local AI off: a raw `ConnectError: [WinError 10061]` and no way on | 「本機 AI 沒有開」 before and after pressing 「啟動」, with a button 「改用「一鍵求解」」 |
| R3 | System stopped during a run: 「出了一點問題… network error」 | 「連不上系統」 with the start command to copy |
| R4 | A circuit file without `nfin`, or one the solver cannot read: 「這顆 cell 比較難」. That blamed the wrong thing | Station 1 says which part is missing. Station 3 says the solver stopped with an error and leads back to station 1 |
| R5 | An empty file, a picture, or a circuit without transistors got the wrong message or was accepted | Each has its own words and a button 「選別的檔案」. A cell without transistors cannot be chosen |
| R6 | Station 4 said 「這是一個可以用的排版」. The factory's own rules (DRC) are not connected | 「還沒有檢查。系統還沒接上這個檢查。送工廠前，要另外做。」 on station 4, in the report and in 「唸給我聽」 |
| R7 | A result with a relaxed rule got the same green box as a clean one | A yellow box: 「檢查過了，但有規則被放寬。」 |
| R8 | 訓練 showed the predictor's own score of 0.81. In the shared exam it scores 0.38, below a coin toss | 「還沒考」 until a shared exam exists; then that score, next to 「丟銅板是 50%」 |
| R9 | 系統狀態 said 「採用」 for a fine-tuned model that is not in use | 「通過考試，還沒啟用」, and the number of questions |
| R10 | On a slow computer the page scrolled past the thing it wanted to show (station 6 landed at the bottom) | The page moves with its own short glide, which cannot overshoot |

### P2

- Text contrast is now 7:1 or more on all guided pages, buttons included (it was 5.5 to 6.9 for soft, green, blue, red and brand text).
- 1280×720 (projector): the top of each station is shorter, so the work starts on the first screen.
- 唸給我聽: uses only voices on this computer, never an online one, because an online voice sends the text away. It says what to do when there is no Chinese voice or when nothing was played.
- A step that only placed transistors says 「只排了位置，還沒接線」, not 「未通過」. The first layout that passes says 「通過檢查了」.
- 「新的最佳紀錄」 only for a result that passed every check. The comparison uses finished, successful records only.
- A file can be dropped anywhere on station 1. A file dropped elsewhere no longer replaces the page.
- 知識庫, 實驗區, 工作台 and 工作紀錄 say 「連不上系統」 instead of showing empty lists.
- Rows in the advanced tables can be opened with the keyboard. The 工作紀錄 filters have names and Chinese words.
- 給 Agent 用: four jump buttons, a different name on every copy button, the card JSON folded, the real project folder in the commands, and a note that curl needs Git Bash.
- 系統狀態: reasons in plain words. The flywheel promises a record, not that the system gets better every time.
- Workbench: fits 375 px; numbers are no longer cut off at 1280 px.

## Trouble cases

| Case | What the reader sees now |
|---|---|
| Wrong file type, empty file, no `.SUBCKT`, no transistors, no `nfin` | What is wrong, what to do, 「選別的檔案」 |
| File with three cells, one of them empty | 「要排哪一個？」; the empty one cannot be chosen |
| System off, at the start or in the middle of a run | 「連不上系統」, the start command, 「再試一次」 |
| Local AI off | R2 |
| Reload during a run | R1 |
| System restarted during a run | R1: after 90 seconds 「上次的排版沒有做完」 |
| Browser's back button | Goes to the page before; a station without its data leads to the station it needs |
| A page breaks | 「這一頁出了問題」, 「再試一次」, 「回到起點」; the top bar stays |

## 唸給我聽

Checked through the browser's speech interface, **not by ear**.

- Voice: Microsoft Hanhan, zh-TW, at 0.9 speed. It reads the station name, 要做什麼, 要看什麼, 東西在哪, and on station 4 the results. The order is right on all six stations.
- Pressing again stops it. Leaving the station stops it. Both were tested with a stand-in for the speech engine, because the built-in browser plays no sound.
- No Chinese voice: 「這台電腦沒有中文語音。」 and where to add one in Windows.

## Still open (all P2)

| # | Where | What |
|---|---|---|
| 1 | Advanced pages | Dense. 實驗區 and 開發區 have text of 15 to 16 px. Placeholders and the operator badges have contrast 5.9 to 6.7 |
| 2 | Agent 工作台 | Labels in the drawing are about 10 px, and about 5 px at 375 px. Station 4 has 「放大看」 |
| 3 | Agent 工作台, 給 Agent 用, 系統狀態 | Some texts come from the API: English action and skill descriptions, and 「集」 for 工作紀錄 |
| 4 | Stations at 1280×720 | The work starts on the first screen, but only its top is visible. 「指給我看」 goes there |
| 5 | Station 3 | A run that ends without a layout leaves its record 「進行中」 |
| 6 | Station 6 | 「不好」 stores a run that passed all checks as 「放棄」 in 工作紀錄 |
| 7 | 工作紀錄 | 「最佳分數」 can be the score of a step without wires (from the API) |

## Accessibility summary (WCAG 2.1 AA, plus the stricter rules of this project)

| Check | Result |
|---|---|
| Body text 18 px or more | Pass on guided pages (code and paths 17 px). Advanced pages: open item 1 |
| Line height 1.6 to 1.8 | Pass: 1.7; 1.95 with 加寬 |
| Line length, about 35 characters | Pass on guided pages |
| Contrast 7:1 | Pass on guided pages. Advanced pages at least 4.5:1 for active text |
| Italics | None on guided pages; removed from the step list |
| Keyboard | Pass on the parts tested: stations 4 to 6 and the 工作紀錄 rows. Focus is a clear blue ring and moves to 「下一站」 |
| 200% zoom, 375 px, 特大 + 加寬 | Pass: no sideways scrolling on guided pages |
| Motion | 「動畫：關」 and `prefers-reduced-motion` stop the flywheel and the glide (read in code) |
| Status = icon + colour + word | Pass on guided pages |
| Errors say what to do next | Pass for every case in the table above |
| 要做什麼 / 要看什麼 / 東西在哪, 「完成」, 「下一站」 in one place | Pass on all six stations |

## Design and words

- **First look:** one coloured button and one marked card. It is clear where to start.
- **Order of reading:** title, three boxes, work, bottom bar. The same on every station.
- **One main action:** the coloured button is the action until the station is done, then 「下一站」 takes the colour.
- **Words:** short sentences, one idea each. Errors follow the same pattern: what happened, then what to do.
- **Biggest chance left:** the advanced pages. In a demo, stay on the six stations, 系統狀態 and 給 Agent 用.

## Result of the first review

| Finding | Today |
|---|---|
| P0-1, P0-2, P1-1 to P1-8 | Fixed |
| P1-9 one-click run recorded as the AI's | Fixed: stored as done by a person |
| P1-10 「停下來」 threw away a good result | Fixed, seen in a real run |
| P1-11 news below the screen | Fixed; also after leaving and coming back |
| P1-12 no way back from the workbench | Fixed: 「回到第 3 站」, then 「我做完了」 |
| P1-13 wrong message when the system is off | Fixed; the gaps found today are R2 and R3 |
| P1-14 flywheel on a narrow screen | Fixed: a list |
| P1-15 one error emptied the page | Fixed |
| P1-16 thin font on advanced pages | Fixed |
| P2 1 to 6, 8 to 13, 15, 16, 18 | Fixed |
| P2 7 folder path across the layout picture | Fixed in the engine: the title is the cell name |
| P2 14 skill texts in two languages | Open (item 3) |
| P2 17 small labels in the workbench drawing | Open (item 2) |

## Not checked

- Hearing 「唸給我聽」.
- A real screen reader (NVDA, Narrator).
- A real download to disk. The .zip was read in the browser: six files, report included.
- Dragging a real file with the mouse. The drop was simulated; the button was used with a real file.
- 開發區 with a working sandbox. opencode is not installed on this computer.
- People. No reader with dyslexia has tried it. One short test with one person would show more than another review.

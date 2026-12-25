# UI review: guided stations and advanced pages

Independent UX and accessibility review, 2026-12-25, 15:52–16:11. Phase 1: findings only, no source edits.

- Walked in the built-in browser at 1440×900, 1366×650, 720×450 (200% zoom) and 375×812.
- Runs used: INV_X1 with 一鍵求解 (stations 1→6), and NAND2_X1 with AI 幫我做 (stopped by hand after 202 s).
- The code was being edited during the review. Each item says when it was last checked.
- **P0** = the reader gets stuck. **P1** = the reader is misled, loses work or their place, or cannot read it. **P2** = polish.
- Screenshots are in `apps/web/review-shots/`.
- CSS and code marked *tried* was tested live in the browser. Everything else is a proposal.

## Where things stand

| Priority | Fixed and re-checked | Still open |
|---|---|---|
| P0 | P0-1, P0-2 | none |
| P1 | P1-1 to P1-8 | P1-10 to P1-16 |
| P1, fixed in code only | P1-9 | |
| P2 | | list below |

**Do these first:** P1-10, P1-11, P1-12. All three are on station 3, on the paths 「AI 幫我做」 and 「我自己來」.

---

## P1, still open

### P1-10. 「停下來」 throws away a good result

- **Where:** `run.ts` `startRun` (the two `AbortError` branches), `S3Run.tsx`. Seen 16:05.
- **What happens:**
  - The AI found a layout with score 3,040 at step 2. All checks passed. That was before 85 s.
  - It kept trying other things. At 202 s I pressed 「停下來」.
  - 「下一站」 stayed grey. The page said 「選一種做法，再按「啟動」」. The good result cannot be reached from the guide.
- **Shot:** `48-s3-after-stop.jpg`.
- **Fix:** after a stop, ask the API for the episode. If it has a result, treat the run as finished.

```ts
// run.ts, in both AbortError branches
closeRunning('info')
const ep = state.episodeId ? await api.episode(state.episodeId).catch(() => null) : null
if (!live()) return
const best = ep?.state?.best_result
if (ep && best) {
  const pass = best.verifier?.pass === true
  const out: RunResult = { episode_id: ep.id, outcome: pass ? 'success' : 'unverified', verified: pass, best_objective: best.objective ?? null }
  set({ phase: 'done', result: out })
  inp.onFinish(out)
} else set({ phase: 'stopped' })
return
```

- **Copy, with a result:** 「停下來了。已經有一個排好的結果：分數 3,040，檢查通過。」 The bar then shows 「完成！」 and 「下一站」 lights up.
- **Copy, without a result:** 「停下來了。還沒有結果。可以再按「啟動」，或改用「一鍵求解」。」
- **For the platform engineer (not a UI fix):** the AI worked on for about 20 s after the stop, then closed the run itself with `finish(abandoned)`. So `ep_6f0ad6fbe6` is stored as 放棄, although step 2 passed every check. Decide whether a run with a verified result may be stored as abandoned.
- **Also for the platform engineer:** the guide asked for a 30 s limit per solve. The AI called `solve_full` with `time_limit: 120`, and the platform accepted it. These solves took 3–5 s, but a hard cell could run four times longer than the reader was told.

### P1-11. During an AI run, the news appears below the screen

- **Where:** `S3Run.tsx` live view. Seen 16:03–16:05 at 1440×900.
- **What happens:**
  - New lines are added at the bottom, under the bar. After step 1 the visible part no longer changes, except the seconds.
  - At 85 s 「找到最好的排法，分數 3,040，檢查通過。」 was already there, out of sight.
  - After 「停下來」, the message 「已經停下來了」 is also below the screen.
  - The first step took about 45 s with nothing new on screen.
  - The page promises 「大約 1 到 3 分鐘」. At 190 s it still said so.
- **Shots:** `46-s3-ai-run-waiting.jpg`, `47-s3-ai-result-line-hidden.jpg`.
- **Fix:** put the news in the box at the top, which is always visible.

| Line in the box | Text |
|---|---|
| 1, what it does now | 「現在：擺放電晶體並接線。」 (title of the newest line) |
| 2, once a result exists | ✓ 「目前最好：分數 3,040，檢查通過。」 |
| 3, time | 「已經過了 1 分 25 秒。」 |
| 3, after 3 minutes | 「比平常久一點。可以等，也可以按「停下來」。」 |

  - When line 2 is there, add: 「不想等的話，按「停下來」，就用這個結果。」 (needs P1-10)
  - Show the stopped, failed and error notices **above** the list, not below it.
  - `aria-live="polite"` is on the whole section, so the seconds are inside it. A screen reader may read them out every 5 s (from the code, not tested). Move `aria-live` to lines 1 and 2 only.

### P1-12. No way back from the workbench

- **Where:** `Shell.tsx` `AdvancedBar`. Page checked 16:06 by opening a run there directly; the 「我自己來」 hand-over was read in code.
- **What happens:** 「我自己來」 sends the reader to Agent 工作台. Nothing there mentions station 3. To finish, they must find 從這裡開始, then 繼續, then 「我做完了」.
- **Shot:** `49-workbench-no-way-back.jpg`.
- **Fix:** in `AdvancedBar`, when `page === 'workbench' && journey.mode === 'manual' && journey.episodeId`, show at the far right:

```tsx
<Btn tone="primary" size="sm" icon="left" href={stationHref(3)}>做完了，回第 3 站</Btn>
```

- Station 3 also says 「請在工作台按 solve_full（求解）」. Say what to look for: 「在工作台右邊的「操作」，選 solve_full，再執行。」 Check the words against the real button.

### P1-13. When the API is down, the page blames the wrong thing

- **Where:** `Status.tsx`, `kit.tsx` `NotReady`, `format.ts` `plainError`. Checked 15:59 with API calls blocked in the browser.
- **What happens:**
  - 系統狀態 says 「還沒準備好。這個功能正在建置中」 three times, and 「還沒準備好」 again for the health check. The real cause is that the API is off. The reader waits for nothing.
  - The advice is 「執行 uvicorn（port 8000）」. Most readers cannot act on that. `scripts/start.ps1` exists.
- **Shots:** `43-status-offline.jpg`, `44-s3-offline.jpg`.
- **Fix:**
  - Use `NotReady` only for `state === 'missing'`. For `offline`, show one notice at the top of the page and hide the other panels.
  - Use the same words in `plainError` and in the health check:
    - Title: 「連不上系統。」
    - Text: 「系統可能沒有打開。打開 PowerShell，到專案資料夾，貼上這一行：」
    - Copy box: `.\scripts\start.ps1`
    - Button: 「再試一次」

### P1-14. The flywheel cannot be read on a narrow screen

- **Where:** `Status.tsx` flywheel SVG. Measured 16:09 at 375 px.
- **What happens:** the drawing shrinks to 31%. Its smallest text is 4.3 px.
- **Shot:** `66-status-375-tiny-flywheel.jpg`.
- **Fix:** give the drawing `hidden md:block`. Below `md`, show the same four steps as a numbered list, `t-body`:
  - 「① 操作者：281 筆」 「② 求解：675 次」 「③ 驗證：201 筆通過」 「④ 學習：知識庫、預測器、微調模型」
  - Last line: 「然後回到 ①。每做一次，系統就多學一點。」

### P1-15. One error in the code gives an empty page

- **Where:** `App.tsx` / `Shell.tsx`: there is no error boundary. Seen 15:59, when a half-saved edit made station 3 throw.
- **What happens:** everything disappears, the top bar included. No words, no button.
- **Shot:** `42-blank-page-on-error.jpg`.
- **Fix:** wrap the page area (not the top bar) in an error boundary, with `key={key}` so that changing page clears it.
  - Title: 「這一頁出了問題。」
  - Text: 「你的進度還在。先按「再試一次」。不行的話，回到起點。」
  - Buttons: 「再試一次」 (`location.reload()`) and 「回到起點」.

### P1-16. Advanced pages use a thin font

- **Where:** `index.css` `.studio`. Checked 16:07.
- **What happens:** size and contrast are fixed now. But the Chinese text is drawn with thin strokes, and it does not match the guided pages.
- **Shots:** before `60-knowledge-thin-font.jpg`, after `59-knowledge-with-read-font.jpg`.
- **Fix (*tried* on 知識庫 only):** `.studio { font-family: var(--font-read); }`

---

## P2, still open

### Layout and behaviour

| # | Where | What is wrong | Fix |
|---|---|---|---|
| 1 | Every station | The station number shows up to three times: tour banner, 「第 3 站／共 6 站」, title | Remove the small line above the title. In the banner write only 「照著粉紅色框框做就好。」 |
| 2 | Every page change | The title gets a blue focus box. It looks like an input field | `.guide h1[tabindex="-1"]:focus { outline: none; }` |
| 3 | Browser tab | Always 「CellGenerator Studio」 (WCAG 2.4.2) | Set `document.title`: 「第 3 站：開始排版｜排版工作站」 |
| 4 | Station 1 `#netlist-file` | The invisible file input takes keyboard focus and has no name | Add `tabIndex={-1} aria-hidden="true"`. The visible button does the job |
| 5 | Inputs, white buttons, choice cards | Border `#d9cfbd` has contrast 1.4–1.5. The text input on station 6 needs 3:1 (WCAG 1.4.11) | Border `#8a7f6c` on these (3.65–3.88). Keep the pale line for panels |
| 6 | Stations 1 and 5 | The choice cards or files start low on the page. Three boxes take the first screen | #1 frees some space. On station 5 show the folder path only once, in 「在硬碟上的位置」 |
| 7 | Station 4 picture | The picture has the folder path as its title, cut off on both sides (`63-after-s4-enlarge.jpg`) | Crop the top of the picture, or ask the engine side for a title such as `INV_X1` |
| 8 | Station 4 table | A passed result gets a yellow ⚠ for 「比紀錄大 15%」. That looks like an error | Use a neutral icon and grey text. Keep ⚠ for failed checks |
| 9 | Start page | After uploading a file with two cells and choosing none, 「跟著做」 clears the upload without asking. Seen 16:09 | `const started = journey.cells.length > 0` |
| 10 | 375 px with 特大 + 加寬 | 「下一站」 breaks into two lines (`67-s4-375-xl-wide.jpg`) | `whitespace-nowrap` on `Btn`, and `px-3` below `sm` |
| 11 | Flywheel at full width | Small text is 15–16 units, about 15 px | `fontSize={18}` for the small lines |
| 12 | 唸給我聽 | It reads only the three boxes. If the PC has no Chinese voice, nothing explains it | On station 4 add the results to the text. Without a `zh` voice show: 「這台電腦沒有中文語音。」 |
| 13 | 給 Agent 用 | 4,976 px long, no way to jump. Nine buttons are all named 「複製」 | Four links on top: A2A, MCP, AG-UI, REST. Labels such as 「複製 MCP 設定」. Hide the full card JSON behind 「看整張名片」 |
| 14 | 給 Agent 用 | Skill texts say everything twice, in Chinese and English | Show only the part before the English sentence |
| 15 | 給 Agent 用, curl | Single quotes round the JSON probably fail in Windows cmd and old PowerShell (not tested) | Add a PowerShell version, or a line saying 「在 Git Bash 裡執行」 |
| 16 | Agent 工作台 | 「獨立驗證 未通過」 is about the latest try, but stands beside 「最佳 3,040」, which passed | Two labels: 「最佳結果：通過」 「最新一次：未通過」 |
| 17 | Agent 工作台 picture | Labels are about 10–11 px | Larger SVG text, or a 「放大看」 button as on station 4 |
| 18 | 開發區 | Status says `connecting` in English while the red box says it cannot open | 「沙盒：打不開」 |

### Words

| Where | Now | Better |
|---|---|---|
| Station 3 live view | 即時串流（AG-UI 這是什麼？） | Remove it. Keep it on 給 Agent 用 |
| Station 3 live view | 一般連線（即時串流還沒準備好） | Remove it |
| Station 3, retried solves | 找到最好的排法，分數 3,040，檢查還沒全過。 | 這次的分數是 3,040，但有檢查沒通過。 |
| Station 4, 線長 | 比紀錄大 15% | 比紀錄長 15% |
| Station 4, 通孔 | 比紀錄大／小 | 比紀錄多／少 |
| Station 4, above the table | (nothing) | 和最佳紀錄幾乎一樣好。 |
| Station 6, first line after sending | 你的意見已經加進這筆工作紀錄。 | 記下 1 筆成功的例子：INV_X1，分數 1,021。 |
| Station 6, 「好」 when a check failed | 系統會記住：這樣做是對的。 | 系統會記住你的意見。檢查沒通過，所以不會當成好例子。 |
| Error, other cases | 請把這段訊息給工程師：(English text) | 請把這段訊息複製給工程師。 + copy button, message in a box |
| 知識庫 title | 知識庫（顯式大腦） | 知識庫 |
| 知識庫 subtitle | 規則是法律；playbook 是從成功與失敗中數出來的策略… | 系統學到的建議。每一條都看得到來源。 |
| 訓練 title | 訓練與評估（隱式大腦與 RL 迴圈） | 訓練與評估 |
| 實驗區 tabs | 批次實驗（artifact × cells） | 一次跑很多顆 cell |
| 工作台 | 新的 episode | 新的工作紀錄 |
| 工作紀錄 title | Episode 資料庫 | 工作紀錄 |
| 工作紀錄 operator | 地端 agent | 本機 AI (the guided pages already say this) |

---

## Fixed during the review

Re-checked in the browser between 16:01 and 16:10, unless noted.

| # | Finding | Result now |
|---|---|---|
| P0-1 | The button to press was off screen on stations 3, 4, 6 (`05`, `21`, `10`) | It sits in the bottom bar and is always visible (`50`, `51`) |
| P0-2 | 375 px and 200% zoom were unusable (`17`–`20`) | Works on station 3 at both sizes, station 4 and the start of station 1 at 375 px (`52`, `53`, `67`) |
| P1-1 | 「這是什麼？」 was cut off in the station 4 table (`11`) | Fully readable. Esc closes it and focus returns (`62`) |
| P1-2 | Keyboard focus was lost after 我看完了 and 送出意見 | Focus goes to 下一站, and to 系統學到了什麼 (`65`) |
| P1-3 | The bar covered the focused item | `scroll-padding` is in. Read in code; I did not repeat the Tab test |
| P1-4 | Starting the tour cleared the work without asking | It asks first. One gap is left: P2 #9 |
| P1-5 | Station 3 and its button had the same name | The button is now 「啟動」 |
| P1-6 | 全部下載 gave only 3 files | One .zip with 6 files. The .zip writer passed Python's `zipfile` test. Nothing was saved to disk in my test |
| P1-7 | Advanced pages were small and pale | On the first view of all six pages (and the Playbook tab), active text is at least 4.5:1 and 14.9 px or larger. Only disabled buttons are paler. Other tabs were not measured |
| P1-8 | Eight identical 「這是什麼？」 labels | The first is written in full, the others are a round 「?」 |
| P1-9 | A person's 一鍵求解 was recorded as the local AI | `run.ts` now opens the record as `human`. Read in code; I did not run it again |

Also fixed by the builder before I wrote it down: the station 4 caption (one colour = one net), the predictor wording on station 6, and the live view scrolling into sight on start.

---

## Accessibility summary (WCAG 2.1 AA, plus 7:1 for body text)

| Check | Result |
|---|---|
| Body text 18 px or more | Pass on guided pages (19 px; small text 18 px; code 15–17 px). Advanced pages 14.9 px or larger |
| Line height 1.6–1.8 | Pass: 1.7 normal, 1.95 with 加寬 |
| Line length | Pass: paragraphs stop at 35em |
| Italics, justified text | None on guided pages |
| Body contrast | Pass: 13.0–13.8. Soft text 7.4–7.85 (6.3 on the darker beige) |
| Other guided text | Pass: all 5.48 or higher |
| Borders of inputs | **Fail**: 1.4–1.5 (P2 #5) |
| Keyboard order and focus ring | Pass on station 1: 3 px ring, skip link present. Exception: P2 #4 |
| Page title | **Fail** (P2 #3) |
| 200% zoom and 375 px | Pass on the stations. The flywheel **fails** (P1-14) |
| Reading settings | Pass: kept after reload. 特大 + 加寬 holds at 1440 px |
| Motion | Pass: 「動畫：關」 stops the flywheel. The rule for `prefers-reduced-motion` is there (read, not run) |
| Status = icon + colour + word | Pass on guided pages. 工作紀錄 uses a dot + word |
| Errors say what to do | Pass for a bad file (`45`). **Fail** when the API is down (P1-13) |
| Every station: 要做什麼 / 要看什麼 / 東西在哪, 完成, 下一站 in one place | Pass |
| 給 Agent 用: A2A, MCP, AG-UI, REST with copy buttons | Pass |

## What works well (please keep)

- The same frame on all six stations. The three boxes answer the three questions a new reader has.
- 「完成！」 with a reason, and 「下一站」 always in the same corner.
- Two-cell upload on station 1: the page moves to 「讀到了什麼」, frames it, and asks 「要排哪一個？」 (`68`).
- 「客戶設計（不外流）」 is ticked from the start. That is the safe choice.
- The bad-file message says what is missing and what to do. The earlier choice is kept.
- 「這次沒有找到排法。不是你做錯了。」 Kind, and followed by one clear next step. (Read in code.)
- 「現在 0 條通過。這是正常的。」 explains a number that would otherwise look like a fault.
- Warm paper, big type, calm motion with a pause button.

## Not checked

- **Hearing 唸給我聽.** The text, the zh-TW voice and the speed are right. The built-in browser ends speech at once, so I heard nothing. Please press it once in Edge or Chrome.
- **A real screen reader** (NVDA, Narrator).
- **A real download to disk.**
- **An AI run that ends by itself.** I stopped mine at 202 s.
- **The full 「我自己來」 path,** from the button to 「我做完了」.
- **「這次沒有找到排法」 on screen.** No run failed that way.
- **開發區 with a working sandbox.** opencode is not installed on this PC.
- **All stations again at 375 px and 200% zoom** after the fixes.
- **People.** No reader with dyslexia has tried it. One short test with one person would show more than another review.

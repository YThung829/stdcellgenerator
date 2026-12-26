// Record the fallback demo: one real walk through the six stations, as captioned frames.
// If the live demo fails on stage, the slide "備用：Demo 錄影" plays the GIF made from these frames.
//
//   node record_demo.js <web-url> <frames-dir> [solve|agent] [cdl-file]
//
//   solve (default)  4-ao21-new.cdl, one-click solve, all six stations
//   agent            2-nand2.cdl, "AI 幫我做", station 3 only (needs Ollama + qwen3:8b)
//
// Then: python frames_to_gif.py <frames-dir> <repo>/docs/images/demo.gif 1 1280 0
// One frame = one second; a scene is the same picture repeated, and frames_to_gif.py merges repeats.
//
// Point it at a web build whose API is a SCRATCH platform (CELLGEN_PLATFORM_DATA set to another
// folder), never at data/platform: the run is recorded as an episode there.
// Local folder paths are hidden, as in shoot_ui.js. The waiting time of the solve is cut short, and
// the caption says how long it really took.
const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright-core');

const [base, framesDir, mode = 'solve', file] = process.argv.slice(2);
if (!base || !framesDir) { console.error('usage: node record_demo.js <web-url> <frames-dir> [solve|agent] [cdl]'); process.exit(1); }
const TRY = path.resolve(__dirname, '..', '..', '..', 'examples', 'try-me');
const NETLIST = file ? path.resolve(file) : path.join(TRY, mode === 'agent' ? '2-nand2.cdl' : '4-ao21-new.cdl');
const CELL = /\.SUBCKT\s+(\S+)/i.exec(fs.readFileSync(NETLIST, 'utf8'))[1];
const exe = ['C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find((p) => fs.existsSync(p));
const VIEW = { width: 1360, height: 676 }; // scaled to 1280 x 636, under an 84 px caption bar

(async () => {
  fs.rmSync(framesDir, { recursive: true, force: true });
  fs.mkdirSync(framesDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: exe, headless: true });
  const page = await browser.newPage({ viewport: VIEW, deviceScaleFactor: 1 });
  const composer = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
  const button = (name) => page.getByRole('button', { name }).first();
  let n = 0;

  async function scene(seconds, station, text, scrollTo) {
    await page.evaluate((sel) => {
      document.activeElement?.blur();
      // The page may scroll inside a container, so scroll every scrollable ancestor, not the window.
      const scrollers = [document.scrollingElement, ...document.querySelectorAll('*')]
        .filter((e) => e && e.scrollHeight > e.clientHeight + 4 && (e === document.scrollingElement || /auto|scroll/.test(getComputedStyle(e).overflowY)));
      for (const e of scrollers) e.style.scrollBehavior = 'auto';
      if (sel === 'top') for (const e of scrollers) e.scrollTop = 0;
      const el = sel && sel !== 'top' && [...document.querySelectorAll(sel)].pop();
      if (el) {
        const last = el.tagName === 'LI'; // a list line: keep it above the bottom bar; else put it at the top
        el.scrollIntoView({ block: last ? 'end' : 'start', behavior: 'instant' });
        for (const e of scrollers) e.scrollTop += last ? 120 : -14;
      }
      for (const img of document.querySelectorAll('#layout-image img')) img.style.clipPath = 'inset(5.6% 0 0 0)';
      for (const e of document.querySelectorAll('main *')) {
        if (!e.children.length && /[A-Z]:\\/.test(e.textContent)) e.style.filter = 'blur(6px)';
      }
    }, scrollTo ?? null);
    await page.waitForTimeout(500);
    const b64 = (await page.screenshot()).toString('base64');
    await composer.setContent(`<style>
      body{margin:0;background:#faf6ee;font-family:"Microsoft JhengHei","Noto Sans TC",sans-serif;color:#fffdf9}
      header{height:84px;background:#2f2b26;display:flex;align-items:center;gap:20px;padding:0 28px;box-sizing:border-box}
      b{background:#9a3f22;border-radius:24px;padding:6px 18px;font-size:24px;white-space:nowrap}
      span{font-size:28px;font-weight:700} img{display:block;width:1280px;height:636px}
      </style><header><b>${station}</b><span>${text}</span></header><img src="data:image/png;base64,${b64}">`);
    await composer.waitForTimeout(150);
    const png = await composer.screenshot();
    for (let i = 0; i < seconds; i++) fs.writeFileSync(path.join(framesDir, `f${String(n++).padStart(4, '0')}.png`), png);
    console.log(`${String(n).padStart(3)}s  ${station}  ${text}`);
  }
  const go = async (hash) => {
    await page.goto(base + '/' + hash);
    await page.waitForLoadState('networkidle').catch(() => {});
  };

  await go('#/start');
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  if (mode === 'solve') await scene(3, '起點', '打開網頁。一共 6 站，照順序走。', 'top');

  await go('#/station/1');
  await page.setInputFiles('#netlist-file', NETLIST);
  await page.getByText(CELL).first().waitFor({ timeout: 15000 });
  await page.waitForTimeout(900);
  if (mode === 'solve') await scene(4, '第 1 站', `丟進 ${path.basename(NETLIST)}。系統讀到幾顆電晶體。`);

  await go('#/station/2');
  await button(/FinFET 標準款/).click({ timeout: 10000 });
  if (mode === 'solve') await scene(3, '第 2 站', '點一張製程卡：FinFET 標準款。');

  await go('#/station/3');
  await button(mode === 'agent' ? /AI 幫我做/ : /一鍵求解/).click({ timeout: 10000 });
  if (mode === 'solve') await scene(3, '第 3 站', '選「一鍵求解」，再按「啟動」。', 'section[aria-label="三種做法"]');
  const t0 = Date.now();
  await button(/^(啟動|開始排版)$/).click({ timeout: 10000 });
  await page.waitForTimeout(3000);
  const again = button(/再排一次/);
  if (mode === 'agent') {
    // the live view, whenever a new line appears
    let seen = '';
    while (!(await again.isVisible()) && Date.now() - t0 < 420000) {
      const text = await page.locator('#live-view').innerText();
      const lines = text.replace(/已經過了.*$/gm, '');
      if (lines !== seen) {
        seen = lines;
        await scene(2, '第 3 站', `AI 幫我做：每一步都寫出來（${Math.round((Date.now() - t0) / 1000)} 秒）`, '#live-view li');
      }
      await page.waitForTimeout(3000);
    }
  } else {
    await scene(3, '第 3 站', '正在排版。每一步都寫出來。', '#live-view');
    await again.waitFor({ timeout: 120000 });
  }
  const took = Math.round((Date.now() - t0) / 1000);
  await page.waitForTimeout(800);
  await scene(mode === 'agent' ? 5 : 3, '第 3 站', `做完了，花了 ${took} 秒。`, mode === 'agent' ? '#live-view li' : '#live-view');
  console.log(`${mode}: ${CELL} took ${took} s`);
  if (mode === 'solve') {
    await go('#/station/4');
    await page.locator('#layout-image img').waitFor({ timeout: 20000 });
    await page.waitForTimeout(800);
    await scene(5, '第 4 站', '版面圖和三個檢查：求解、結構、邏輯 LVS，都通過。', '#layout-image');
    await button(/我看完了/).click({ timeout: 10000 });
    await go('#/station/5');
    await scene(4, '第 5 站', '拿檔案：版面圖、版面 JSON、報告。按「全部下載」。', '#file-list');
    await go('#/station/6');
    await button(/^好/).click({ timeout: 10000 });
    await button(/送出意見/).click({ timeout: 10000 });
    await page.getByText(/謝謝你|已經送出/).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(1200);
    await scene(4, '第 6 站', '按「好」。系統記下這次的經驗。');
  }
  await browser.close();
})().catch((e) => { console.error(e.message); process.exit(1); });

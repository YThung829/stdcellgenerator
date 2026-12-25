// Screenshot the six stations of the web UI, walking one real run:
// upload examples/try-me/4-ao21-new.cdl -> FinFET standard -> one-click solve -> results -> files -> feedback.
//
//   node shoot_ui.js <web-url> <work-dir> [images-dir]
//
// Writes one PNG per station to <work-dir>. With [images-dir] (docs/images) it also writes the two
// pictures the docs use: stations.png (all six, for README) and station-4.png (for the deck).
//
// Point it at a web build whose API is a SCRATCH platform (CELLGEN_PLATFORM_DATA set to another
// folder), never at data/platform: the run and the feedback are recorded as an episode there.
//
// Local folder paths are not for publishing: the engine writes one into the title of the layout
// image (clipped off here) and station 5 prints one (blurred here). Nothing else is altered.
const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright-core');

const [base = 'http://localhost:8050', workDir = '.', imagesDir] = process.argv.slice(2);
const NETLIST = path.resolve(__dirname, '..', '..', '..', 'examples', 'try-me', '4-ao21-new.cdl');
const exe = ['C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find((p) => fs.existsSync(p));
const NAMES = ['放電路', '選製程', '開始排版', '看結果', '拿檔案', '教系統'];

(async () => {
  fs.mkdirSync(workDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: exe, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1200 }, deviceScaleFactor: 1 });
  const button = (name) => page.getByRole('button', { name }).first();

  const hidePaths = () => page.evaluate(() => {
    for (const img of document.querySelectorAll('#layout-image img')) img.style.clipPath = 'inset(5.6% 0 0 0)';
    for (const el of document.querySelectorAll('main *')) {
      if (!el.children.length && /[A-Z]:\\/.test(el.textContent)) el.style.filter = 'blur(6px)';
    }
  });
  const shot = async (name) => {
    await page.evaluate(() => { document.activeElement?.blur(); });
    await page.waitForTimeout(700);
    await hidePaths();
    await page.screenshot({ path: path.join(workDir, name) });
    console.log('saved', name);
  };
  const go = async (hash) => {
    await page.goto(base + '/' + hash);
    await page.waitForLoadState('networkidle').catch(() => {});
  };

  await go('#/start');
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await shot('start.png');

  await go('#/station/1');
  await page.setInputFiles('#netlist-file', NETLIST);
  await page.getByText('AO21_X1').first().waitFor({ timeout: 15000 });
  await shot('station-1.png');

  await go('#/station/2');
  await button(/FinFET 標準款/).click({ timeout: 10000 });
  await shot('station-2.png');

  await go('#/station/3');
  await button(/一鍵求解/).click({ timeout: 10000 });
  await button(/^(啟動|開始排版)$/).click({ timeout: 10000 });
  await button(/再排一次/).waitFor({ timeout: 120000 }); // AO21_X1 takes about 20 s
  await shot('station-3.png');

  await go('#/station/4');
  await page.locator('#layout-image img').waitFor({ timeout: 20000 });
  await shot('station-4.png');
  if (imagesDir) {
    // the deck's picture: layout + three checks, without the page chrome
    const box = async (sel) => page.locator(sel).boundingBox();
    await page.setViewportSize({ width: 1440, height: 2200 }); // tall enough that the bottom bar covers nothing
    await page.waitForTimeout(500);
    await hidePaths();
    const a = await box('#layout-image'), b = await box('#checks');
    const pad = 12, y = Math.min(a.y, b.y), bottom = Math.max(a.y + a.height, b.y + b.height);
    await page.screenshot({ path: path.join(imagesDir, 'station-4.png'),
      clip: { x: a.x - pad, y: y - pad, width: b.x + b.width - a.x + 2 * pad, height: bottom - y + 2 * pad } });
    await page.setViewportSize({ width: 1440, height: 1200 });
    console.log('saved', path.join(imagesDir, 'station-4.png'));
  }
  await button(/我看完了/).click({ timeout: 10000 });

  await go('#/station/5');
  await shot('station-5.png');

  await go('#/station/6');
  await button(/^好/).click({ timeout: 10000 });
  await button(/送出意見/).click({ timeout: 10000 });
  await page.getByText(/謝謝你|已經送出/).first().waitFor({ timeout: 20000 });
  await shot('station-6.png');

  await go('#/status');
  await page.waitForTimeout(1500);
  await shot('status.png');

  if (imagesDir) {
    // contact sheet: 3 x 2, station number and name above each shot
    const cells = NAMES.map((n, i) => {
      const b64 = fs.readFileSync(path.join(workDir, `station-${i + 1}.png`)).toString('base64');
      return `<figure><figcaption><b>${i + 1}</b>${n}</figcaption><img src="data:image/png;base64,${b64}"></figure>`;
    }).join('');
    await page.setViewportSize({ width: 1800, height: 1000 });
    await page.setContent(`<style>
      body{margin:0;background:#faf6ee;font-family:"Microsoft JhengHei",sans-serif;color:#2f2b26}
      main{display:grid;grid-template-columns:repeat(3,1fr);gap:26px;padding:26px;width:1748px}
      figure{margin:0} img{width:100%;display:block;border:2px solid #d9cfbd;border-radius:12px;box-sizing:border-box}
      figcaption{font-size:30px;font-weight:700;margin-bottom:12px;display:flex;align-items:center;gap:12px}
      b{background:#9a3f22;color:#fffdf9;border-radius:50%;width:44px;height:44px;display:grid;place-items:center}
      </style><main>${cells}</main>`);
    await page.waitForTimeout(800);
    await page.locator('main').screenshot({ path: path.join(imagesDir, 'stations.png') });
    console.log('saved', path.join(imagesDir, 'stations.png'));
  }
  await browser.close();
})().catch((e) => { console.error(e.message); process.exit(1); });

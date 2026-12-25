// Capture deterministic frames of an SMIL-animated HTML page.
// Usage: node capture_frames.js <page.html> <outdir> [fps=10] [seconds=12] [width=1280]
// Needs playwright-core and an installed Chrome or Edge (no browser download).
const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright-core');

const [page_, outdir, fpsArg, secArg, widthArg] = process.argv.slice(2);
const fps = Number(fpsArg || 10), seconds = Number(secArg || 12), width = Number(widthArg || 1280);
const candidates = [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
];
(async () => {
  const executablePath = candidates.find((p) => fs.existsSync(p));
  const browser = await chromium.launch({ executablePath, headless: true });
  const page = await browser.newPage({ viewport: { width, height: Math.round(width * 720 / 1280) + 40 },
                                       deviceScaleFactor: 1 });
  await page.goto('file:///' + path.resolve(page_).replace(/\\/g, '/'));
  await page.evaluate(() => document.body.classList.add('capture'));
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => document.querySelector('svg').pauseAnimations());
  fs.mkdirSync(outdir, { recursive: true });
  const svg = await page.$('svg');
  const n = Math.round(fps * seconds);
  for (let i = 0; i < n; i++) {
    const t = i / fps;
    await page.evaluate((tt) => document.querySelector('svg').setCurrentTime(tt), t);
    await svg.screenshot({ path: path.join(outdir, `f${String(i).padStart(4, '0')}.png`) });
  }
  await browser.close();
  console.log(`captured ${n} frames -> ${outdir}`);
})();

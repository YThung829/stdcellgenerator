// Build docs/presentation/cellgen-intro.pptx (pptxgenjs).
//
//   cd <scratch node project with pptxgenjs, sharp and jszip>
//   NODE_PATH=./node_modules node <repo>/docs/presentation/build/build_deck.js
//
// Every number on a slide comes from the repo (see the speaker notes and
// docs/presentation/README.md for the source of each one).
const path = require("path");
const fs = require("fs");
const pptxgen = require("pptxgenjs");
const sharp = require("sharp");
const JSZip = require("jszip");

const REPO = path.resolve(__dirname, "..", "..", "..");
const IMG = (p) => path.join(REPO, "docs", "images", p);
const OUT = path.join(REPO, "docs", "presentation", "cellgen-intro.pptx");
const APPLY_THEME = process.env.PPTX_APPLY_THEME; // path to the pptx skill's scripts/apply_theme.js
const SHOT = (n) => path.join(REPO, "docs", "images", n); // real UI screenshots, when present

// ---- palette: the guided UI's tokens (apps/web/src/index.css)
const HEX = {
  paper: "FAF6EE", card: "FFFDF9", line: "D9CFBD", lineSoft: "EBE3D4", text: "2F2B26", soft: "55504A",
  brand: "9A3F22", brandDark: "7B311A", brandTint: "F6E4D9", ok: "23603A", okTint: "E0EFE3",
  bad: "A1271C", badTint: "F8E0DC", warn: "774D00", warnTint: "F7EAD0", info: "1C5A80", infoTint: "E0ECF4",
  m1: "2A8BB0", m2: "B2467E", diff: "3F8758", m0: "B27716", gray: "8B857A", ink: "2F2B26",
};
const FONT = "Microsoft JhengHei";
const THEME = {
  name: "CellGen Paper",
  headFontFace: FONT, bodyFontFace: FONT,
  colors: {
    dk1: HEX.text, lt1: HEX.paper, dk2: HEX.soft, lt2: HEX.card,
    accent1: HEX.brand, accent2: HEX.m1, accent3: HEX.diff, accent4: HEX.m2, accent5: HEX.m0, accent6: HEX.info,
    hlink: HEX.info, folHlink: HEX.brandDark,
  },
};

// ---- icons: the web UI's own line icons (apps/web/src/guide/icons.tsx)
const ICON_SRC = fs.readFileSync(path.join(REPO, "apps/web/src/guide/icons.tsx"), "utf8");
const ICONS = {};
for (const m of ICON_SRC.matchAll(/^\s{2}(\w+): (<>.*<\/>|<[^>]+\/>),$/gm)) {
  ICONS[m[1]] = m[2].replace(/^<>/, "").replace(/<\/>$/, "");
}
async function iconPng(name, stroke = "#ffffff", bg = null) {
  const inner = (ICONS[name] || ICONS.help).replace(/currentColor/g, stroke);
  const circle = bg ? `<circle cx="12" cy="12" r="12" fill="${bg}"/>` : "";
  const scale = bg ? `transform="translate(5.4 5.4) scale(0.55)"` : "";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 24 24">${circle}` +
    `<g ${scale} fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${inner}</g></svg>`;
  const buf = await sharp(Buffer.from(svg)).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}

(async () => {
  const pres = new pptxgen();
  pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 in
  pres.title = "CellGen 平台介紹";
  pres.subject = "Agent-native standard-cell place-and-route platform";
  pres.author = "CellGen team";
  pres.theme = { headFontFace: FONT, bodyFontFace: FONT };
  const C = pres.SchemeColor;
  const W = 13.333;

  // ---- layouts
  pres.defineSlideMaster({
    title: "TITLE_DARK",
    background: { color: HEX.ink },
    objects: [
      { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.0, w: 11.7, h: 1.4, fontSize: 54, bold: true,
        color: HEX.paper, fontFace: FONT, valign: "bottom", align: "left", margin: 0 }, text: "" } },
      { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 3.55, w: 11.7, h: 1.3, fontSize: 26,
        color: "E5E1D8", fontFace: FONT, valign: "top", align: "left", margin: 0 }, text: "" } },
    ],
  });
  pres.defineSlideMaster({
    title: "CONTENT",
    background: { color: HEX.paper },
    margin: [0.5, 0.6, 0.6, 0.6],
    objects: [
      { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.32, w: 12.1, h: 0.9, fontSize: 34, bold: true,
        color: HEX.text, fontFace: FONT, valign: "middle", align: "left", margin: 0 }, text: "" } },
      { text: { text: "CellGen 平台 · 2026-12-25", options: { x: 0.6, y: 6.98, w: 6, h: 0.32, fontSize: 11,
        color: HEX.soft, fontFace: FONT, margin: 0 } } },
    ],
    slideNumber: { x: 12.2, y: 6.98, w: 0.55, h: 0.32, fontSize: 11, color: HEX.soft, fontFace: FONT, align: "right" },
  });

  // ---- helpers
  const shadow = () => ({ type: "outer", color: "5A4A35", opacity: 0.12, blur: 8, offset: 2, angle: 90 });
  function card(s, x, y, w, h, opt = {}) {
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, {
      x, y, w, h, rectRadius: 0.14, fill: { color: opt.fill || HEX.card },
      line: { color: opt.line || HEX.line, width: opt.lineW || 1 }, shadow: opt.noShadow ? undefined : shadow(),
      objectName: opt.name || "card",
    });
  }
  function txt(s, text, x, y, w, h, opt = {}) {
    s.addText(text, { x, y, w, h, fontFace: FONT, fontSize: 18, color: HEX.text, margin: 0, valign: "top",
      isTextBox: true, paraSpaceAfter: 4, ...opt });
  }
  function num(s, n, x, y, d = 0.6, color = HEX.brand) {
    s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color }, line: { color }, objectName: `num-${n}` });
    s.addText(String(n), { x, y, w: d, h: d, fontFace: FONT, fontSize: d * 30, bold: true, color: "FFFFFF",
      align: "center", valign: "middle", margin: 0, isTextBox: true });
  }
  async function icon(s, name, x, y, d, bg) {
    s.addImage({ data: await iconPng(name, "#ffffff", "#" + bg), x, y, w: d, h: d, altText: name, objectName: `icon-${name}` });
  }
  function arrow(s, x1, y1, x2, y2, color = HEX.gray) {
    s.addShape(pres.shapes.LINE, { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1) || 0.001,
      h: Math.abs(y2 - y1) || 0.001, flipH: x2 < x1, flipV: y2 < y1,
      line: { color, width: 2.5, endArrowType: "triangle" }, objectName: "arrow" });
  }
  function placeholderShot(s, x, y, w, h, label) {
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.12, fill: { color: HEX.card },
      line: { color: HEX.brand, width: 1.5, dashType: "dash" }, objectName: "screenshot-placeholder" });
    txt(s, [{ text: "截圖待補", options: { bold: true, fontSize: 22, color: HEX.brand, breakLine: true } },
            { text: label, options: { fontSize: 16, color: HEX.soft } }],
        x + 0.3, y + h / 2 - 0.45, w - 0.6, 0.9, { align: "center" });
  }
  function shotOrPlaceholder(s, file, x, y, w, h, label) {
    if (fs.existsSync(SHOT(file))) {
      s.addImage({ path: SHOT(file), x, y, w, h, altText: label, objectName: "screenshot",
        sizing: { type: "contain", w, h } });
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.06, fill: { type: "none" },
        line: { color: HEX.line, width: 1 }, objectName: "screenshot-frame" });
    } else placeholderShot(s, x, y, w, h, label);
  }
  const chartText = {
    catAxisLabelColor: HEX.text, valAxisLabelColor: HEX.soft, catAxisLabelFontFace: FONT, valAxisLabelFontFace: FONT,
    dataLabelFontFace: FONT, titleFontFace: FONT, catAxisLabelFontSize: 14, valAxisLabelFontSize: 12,
    dataLabelFontSize: 14, titleFontSize: 16, titleColor: HEX.text, dataLabelColor: HEX.text,
    valGridLine: { color: HEX.lineSoft, size: 0.75 }, catGridLine: { style: "none" },
    catAxisLineShow: false, valAxisLineShow: false, showLegend: false,
  };
  const S = (master, section) => pres.addSlide({ masterName: master, sectionTitle: section });

  // =============================================================== 1. title
  pres.addSection({ title: "開場" });
  let s = S("TITLE_DARK", "開場");
  s.addText("CellGen 平台", { placeholder: "title" });
  s.addText([{ text: "會自己變強的標準元件排版系統", options: { breakLine: true } },
             { text: "Agent-native standard-cell place & route", options: { fontSize: 18, color: "C3C0B7" } }],
            { placeholder: "body" });
  const stations = [["upload", "放電路"], ["layers", "選製程"], ["play", "開始排版"], ["eye", "看結果"], ["download", "拿檔案"], ["sparkle", "教系統"]];
  for (let i = 0; i < 6; i++) {
    const x = 0.8 + i * 1.95;
    await icon(s, stations[i][0], x, 5.55, 0.62, i === 0 ? HEX.brand : "46443F");
    txt(s, `${i + 1} ${stations[i][1]}`, x + 0.72, 5.68, 1.2, 0.4, { fontSize: 16, color: "E5E1D8" });
  }
  txt(s, "2026-12-25 · 內部競賽", 0.8, 6.7, 6, 0.4, { fontSize: 14, color: "A4A197" });
  s.addNotes("大家好，這是 CellGen 平台。一句話：丟一個電路檔進來，系統自動排好標準元件的版面，用三種檢查確認它是對的，而且每做一次就多學一點。下面這排是網頁上的 6 個站，等一下 demo 會一站一站走。");

  // =============================================================== 2. problem
  s = S("CONTENT", "開場");
  s.addText("以前排一顆 cell，卡在三個地方", { placeholder: "title" });
  const probs = [
    ["code", "改規則要改引擎程式碼", "加一條 constraint 要手改 main.py；沒辦法單獨開關、比較。", "來源：docs/plan.md"],
    ["clock", "跑得久，結果會互相蓋掉", "CFET 的 AOI21_X2 一顆跑了 403.9 秒；兩次 run 寫到同一個資料夾。", "來源：docs/plan.md"],
    ["alert", "AI 會照著錯的記憶做", "記憶全錯時，AI 的解題率從 38% 掉到 4%，比沒有記憶還差。", "來源：KNS 實驗（qwen3:8b）"],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.1;
    card(s, x, 1.55, 3.85, 4.9);
    await icon(s, probs[i][0], x + 0.35, 1.9, 0.85, [HEX.brand, HEX.warn, HEX.bad][i]);
    txt(s, probs[i][1], x + 0.35, 2.95, 3.2, 0.95, { fontSize: 22, bold: true });
    txt(s, probs[i][2], x + 0.35, 3.95, 3.2, 1.7, { fontSize: 18, lineSpacingMultiple: 1.25 });
    txt(s, probs[i][3], x + 0.35, 5.85, 3.2, 0.4, { fontSize: 12, color: HEX.soft });
  }
  s.addNotes("先講問題。第一，原本的引擎要加一條規則，只能去改 main.py，沒有開關，也沒辦法量它到底有沒有用。第二，求解時間長，CFET 的 AOI21_X2 六顆電晶體跑了 403.9 秒，而且兩次 run 會寫到同一個資料夾、互相覆蓋。第三，也是最新的問題：我們想讓 AI 幫忙，但研究發現小模型會照著記憶做，不管對錯；記憶全錯時，解題率從 38% 掉到 4%。數字來源是 docs/plan.md 和 KNS 研究的 README。");

  // =============================================================== 3. one picture
  s = S("CONTENT", "開場");
  s.addText("解法：一條路進，三關驗證，三層學習", { placeholder: "title" });
  s.addImage({ path: IMG("architecture.gif"), x: 0.6, y: 1.4, w: 9.0, h: 5.0625, altText: "平台架構動畫" });
  const pts = [["1", "一條路進", "人、地端 AI、雲端 AI、批次實驗，都走 Action API。"],
               ["2", "三關驗證", "求解、結構、邏輯 LVS。三關都過才算數。"],
               ["3", "三層學習", "知識條目、預測器、微調模型。過門檻才上線。"]];
  for (let i = 0; i < 3; i++) {
    const y = 1.5 + i * 1.75;
    num(s, pts[i][0], 9.9, y, 0.55);
    txt(s, pts[i][1], 10.6, y + 0.02, 2.2, 0.5, { fontSize: 22, bold: true });
    txt(s, pts[i][2], 10.6, y + 0.55, 2.15, 1.1, { fontSize: 15, color: HEX.soft });
  }
  s.addNotes("這張動畫是整個系統。左邊的操作者、上面的開發區和實驗區，全部只走一個入口：Action API。動作送進來以後求解，再做三個獨立的檢查：求解、結構、邏輯 LVS。每一步都記成可以重播的工作紀錄。然後三層一起學：顯式的知識條目、隱式的預測器、還有微調的地端模型。學到的東西回到下一次的操作者手上。");

  // =============================================================== 4. architecture
  pres.addSection({ title: "系統" });
  s = S("CONTENT", "系統");
  s.addText("架構：五個元件，一條寫入路徑", { placeholder: "title" });
  const comps = [
    ["robot", "操作者", "人、地端 AI（qwen3:8b）、雲端 AI、自動探索", HEX.soft],
    ["link", "Action API", "唯一的寫入路徑；每個動作都有版本", HEX.brand],
    ["checkCircle", "驗證器", "求解、結構、邏輯 LVS；DRC 位置已留", HEX.ok],
    ["list", "工作紀錄", "append-only 事件，可以完整重播", HEX.info],
    ["book", "三層學習", "知識條目、預測器、權重", HEX.m2],
  ];
  for (let i = 0; i < 5; i++) {
    const x = 0.6 + i * 2.475;
    card(s, x, 1.7, 2.2, 3.1, i === 1 ? { fill: HEX.brandTint, line: HEX.brand } : {});
    await icon(s, comps[i][0], x + 0.3, 2.0, 0.75, comps[i][3]);
    txt(s, comps[i][1], x + 0.3, 2.95, 1.75, 0.5, { fontSize: 20, bold: true });
    txt(s, comps[i][2], x + 0.3, 3.5, 1.7, 1.2, { fontSize: 15, color: HEX.soft });
    if (i < 4) arrow(s, x + 2.22, 3.25, x + 2.48, 3.25);
  }
  card(s, 0.6, 5.15, 12.1, 1.55, { fill: HEX.card, noShadow: true });
  txt(s, [{ text: "五個原則  ", options: { bold: true, color: HEX.brand } },
          { text: "① 只有一條寫入路徑　② 事件驅動，各層不互相呼叫　③ 每個晉升都有門檻、留紀錄　④ 測試集只當裁判　⑤ 機密在每個出口都檢查" }],
      0.9, 5.4, 11.5, 1.1, { fontSize: 17, valign: "middle", lineSpacingMultiple: 1.3 });
  s.addNotes("架構有五個元件。操作者可以是人、地端的 qwen3:8b、透過 MCP 的雲端模型，或自動探索。所有寫入都經過 Action API。驗證器做三個檢查；DRC 的位置留好了，但還沒有 deck。每一步寫進 append-only 的工作紀錄，可以完整重播。最後是三層學習。下面五個原則來自設計文件 docs/flywheel-design.md 第 2 節。");

  // =============================================================== 5. three zones
  s = S("CONTENT", "系統");
  s.addText("三個區，一個飛輪", { placeholder: "title" });
  const zones = [
    ["code", "開發區", "Dev zone", ["沙盒裡跑 opencode", "用自然語言寫規則積木", "smoke 測試 → 匯出 artifact"], HEX.m0],
    ["flask", "實驗區", "Experiment zone", ["artifact × 一批 cell", "批次求解、比指標", "結果經橋接變成 episode"], HEX.m1],
    ["pulse", "平台", "Action API", ["6 個站給人用", "MCP／A2A／AG-UI 給 agent", "驗證、記錄、學習"], HEX.brand],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.15;
    card(s, x, 1.6, 3.75, 3.9);
    await icon(s, zones[i][0], x + 0.35, 1.9, 0.8, zones[i][4]);
    txt(s, zones[i][1], x + 1.35, 1.9, 2.2, 0.5, { fontSize: 26, bold: true });
    txt(s, zones[i][2], x + 1.35, 2.42, 2.2, 0.4, { fontSize: 14, color: HEX.soft });
    txt(s, zones[i][3].map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 2 } })),
        x + 0.35, 3.1, 3.15, 2.2, { fontSize: 18, paraSpaceAfter: 10 });
    if (i < 2) arrow(s, x + 3.78, 3.55, x + 4.12, 3.55);
  }
  card(s, 0.6, 5.8, 12.1, 0.95, { fill: HEX.warnTint, line: HEX.warn, noShadow: true });
  txt(s, [{ text: "回饋：", options: { bold: true, color: HEX.warn } },
          { text: "知識缺口（規則放寬、組合失敗、卡住的 cell）自動變成開發區的待辦（F10）。" }],
      0.9, 5.95, 11.5, 0.65, { fontSize: 18, valign: "middle" });
  s.addNotes("原本的開發區和實驗區都保留。開發區是 opencode 沙盒，用自然語言寫新的規則積木，跑 smoke 測試後匯出成 artifact。實驗區把 artifact 撒到一批 cell 上批次求解。新的部分是平台：實驗結果透過橋接變成 episode（F9），進到同一個飛輪；反過來，知識缺口會變成開發區的待辦（F10）。");

  // =============================================================== 6. pipelines
  s = S("CONTENT", "系統");
  s.addText("5 條管線（設計文件的 F1–F13）", { placeholder: "title" });
  const pipes = [
    ["操作", "任何操作者 → 動作 → 求解 → 驗證 → 計分 → episode", "F1、F12", HEX.brand],
    ["顯式知識", "episode 結束 → 計數 → 精確度門檻 → 附編號進簡報 → 記錄引用", "F2、F3、F4", HEX.m1],
    ["隱式預測", "新樣本夠 → 重訓 → 不比舊版差才上線 → 排名給 AI", "F5、F6", HEX.diff],
    ["權重", "驗證過的例子 → QLoRA 微調 → 評估 → 過門檻才啟用", "F7、F8", HEX.m2],
    ["兩區橋接", "實驗區結果 → episode；知識缺口 → 開發區待辦；自動補資料", "F9、F10、F11", HEX.m0],
  ];
  for (let i = 0; i < 5; i++) {
    const y = 1.5 + i * 0.98;
    card(s, 0.6, y, 12.1, 0.82, { noShadow: true });
    num(s, i + 1, 0.8, y + 0.13, 0.56, pipes[i][3]);
    txt(s, pipes[i][0], 1.6, y, 2.0, 0.82, { fontSize: 22, bold: true, valign: "middle" });
    txt(s, pipes[i][1], 3.6, y, 7.4, 0.82, { fontSize: 17, valign: "middle" });
    txt(s, pipes[i][2], 11.0, y, 1.5, 0.82, { fontSize: 14, color: HEX.soft, valign: "middle", align: "right" });
  }
  txt(s, "一直在背景跑：一致性檢查（F13，不變式 1、2、5、6、7）。機密在每個出口檢查（F12）。", 0.6, 6.45, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  s.addNotes("設計文件把資料流分成 F1 到 F13，我們合成 5 條大管線。一，操作：任何人或 AI 的動作都走同一條路。二，顯式知識：episode 結束後計數，過精確度門檻才進簡報。三，隱式預測：預測器重訓後要不比舊版差才上線。四，權重：用驗證過的例子微調地端模型。五，兩區橋接。另外一致性檢查一直在背景跑，機密在每個出口都檢查。");

  // =============================================================== 7. flywheel
  pres.addSection({ title: "飛輪" });
  s = S("CONTENT", "飛輪");
  s.addText("資料飛輪：做、驗、學、用", { placeholder: "title" });
  s.addImage({ path: IMG("flywheel.gif"), x: 0.6, y: 1.35, w: 8.6, h: 4.84, altText: "資料飛輪動畫" });
  const tiers = [
    ["顯式層", "動作條目要驗證至少 5 次，Wilson 下界 ≥ 0.8，才進簡報。目前 0 條通過。", HEX.m1],
    ["隱式層", "預測器猜「這一步會更好嗎」。新版不比舊版差才上線。", HEX.diff],
    ["權重層", "用驗證過的例子做 QLoRA；包含「被拒後修正」的例子。", HEX.m2],
  ];
  for (let i = 0; i < 3; i++) {
    const y = 1.4 + i * 1.62;
    card(s, 9.5, y, 3.2, 1.45, { line: tiers[i][2], lineW: 2 });
    txt(s, tiers[i][0], 9.75, y + 0.12, 2.8, 0.42, { fontSize: 20, bold: true, color: tiers[i][2] });
    txt(s, tiers[i][1], 9.75, y + 0.55, 2.8, 0.85, { fontSize: 14 });
  }
  txt(s, "每個晉升決定都寫進 promotions 表：為什麼升、為什麼不升，網頁看得到。", 0.6, 6.4, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  s.addNotes("這是資料飛輪。做、驗、學、用，一直轉。右邊是三層。顯式層的條目要過精確度門檻：至少 5 次、Wilson 下界 0.8。老實說，目前 0 條通過，因為大約要連續 16 次成功才夠。隱式層的預測器有上線門檻：新版本不能比舊版本差。權重層用驗證過的例子做 QLoRA 微調，KNS 發現一定要包含「被拒絕後修正」的例子，模型才不會一直重複錯的動作。每個晉升都有紀錄。");

  // =============================================================== 8. KNS
  s = S("CONTENT", "飛輪");
  s.addText("為什麼要門檻：KNS 研究的三個發現", { placeholder: "title" });
  const gray = HEX.gray;
  s.addChart(pres.charts.BAR, [{ name: "解題數（/100）", labels: ["沒有記憶", "條目全對", "條目全錯", "全錯＋標未驗證"], values: [38, 97, 4, 11] }], {
    x: 0.6, y: 1.4, w: 6.0, h: 3.4, barDir: "col", barGapWidthPct: 70,
    chartColors: [gray, gray, HEX.brand, gray], showValue: true, dataLabelPosition: "outEnd",
    valAxisMaxVal: 100, valAxisMinVal: 0, valAxisMajorUnit: 25, showTitle: true, title: "AI 照著記憶做，不管對錯（解題數／100）",
    ...chartText,
  });
  s.addChart(pres.charts.BAR, [{ name: "解題數（/100）", labels: ["沒有記憶", "通用提示", "只看次數", "加精確度門檻"], values: [16, 53, 41, 84] }], {
    x: 6.75, y: 1.4, w: 6.0, h: 3.4, barDir: "col", barGapWidthPct: 70,
    chartColors: [gray, gray, gray, HEX.brand], showValue: true, dataLabelPosition: "outEnd",
    valAxisMaxVal: 100, valAxisMinVal: 0, valAxisMajorUnit: 25, showTitle: true, title: "精確度門檻把對的條目挑出來（較難題目）",
    ...chartText,
  });
  const finds = [["1", "只有「指名動作」的條目有用；抽象心得沒幫助。"],
                 ["2", "標「未驗證，先檢查」擋不住：AI 會多看一眼，還是照做。"],
                 ["3", "只看「一起出現過幾次」不夠；要重播驗證，看精確度（三個 seed：41–48% → 80–84%）。"]];
  for (let i = 0; i < 3; i++) {
    const y = 4.98 + i * 0.5;
    num(s, finds[i][0], 0.6, y, 0.4);
    txt(s, finds[i][1], 1.15, y, 11.5, 0.45, { fontSize: 16, valign: "middle" });
  }
  txt(s, "來源：KNS 專案 README 的 quickstart 重播數字，西洋棋 mate-in-1，qwen3:8b", 0.6, 6.55, 11, 0.3, { fontSize: 11, color: HEX.soft });
  s.addNotes("精確度門檻來自我們另一個研究 KNS。左圖：同樣的題目，記憶全對時解 97 題，全錯時只解 4 題，比沒有記憶的 38 題還差；標上『未驗證，先檢查』也只回到 11 題。右圖：較難的題目，只看次數的記憶解 41 題，加上精確度門檻解 84 題。三個 seed 的範圍是 41 到 48 和 80 到 84。數字來自 KNS 專案的 README，是論文 run 的重播。所以平台規定：動作條目要過精確度門檻，才會放進 AI 的簡報。未驗證的心得最多附兩條，而且標明 UNPROVEN。我們平台上目前還是 0 條通過。");

  // =============================================================== 9. human UI
  pres.addSection({ title: "使用者" });
  s = S("CONTENT", "使用者");
  s.addText("給人用：6 個站，一站只做一件事", { placeholder: "title" });
  const st6 = [
    ["upload", "放電路", "上傳電路檔，或點一個範例。"], ["layers", "選製程", "點一張製程卡。"],
    ["play", "開始排版", "讓 AI 做，或一鍵求解。"], ["eye", "看結果", "看版面圖和三個檢查。"],
    ["download", "拿檔案", "下載檔案，或複製路徑。"], ["sparkle", "教系統", "說好或不好，系統會學。"],
  ];
  for (let i = 0; i < 6; i++) {
    const col = i % 3, row = Math.floor(i / 3);
    const x = 0.6 + col * 2.85, y = 1.5 + row * 2.45;
    card(s, x, y, 2.65, 2.25);
    await icon(s, st6[i][0], x + 0.25, y + 0.25, 0.65, HEX.brand);
    txt(s, `${i + 1}`, x + 2.0, y + 0.22, 0.45, 0.6, { fontSize: 30, bold: true, color: HEX.line, align: "right" });
    txt(s, st6[i][1], x + 0.25, y + 1.05, 2.2, 0.5, { fontSize: 24, bold: true });
    txt(s, st6[i][2], x + 0.25, y + 1.6, 2.3, 0.6, { fontSize: 15, color: HEX.soft });
  }
  card(s, 9.25, 1.5, 3.45, 4.7, { fill: HEX.brandTint, line: HEX.brand });
  txt(s, "為閱讀困難設計", 9.5, 1.7, 3.0, 0.5, { fontSize: 20, bold: true, color: HEX.brandDark });
  const a11y = ["暖色米白底、深灰字（對比 ≥ 7:1）", "大字、行距寬、字距略寬", "Atkinson Hyperlegible 字型", "每個術語都有「這是什麼？」", "字級、行距可以自己調", "每站回答：做什麼、看什麼、東西在哪"];
  txt(s, a11y.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < a11y.length - 1 } })),
      9.5, 2.3, 3.0, 3.8, { fontSize: 15, paraSpaceAfter: 8 });
  txt(s, "進階頁都還在：知識庫、訓練、實驗區、開發區、Agent 工作台、工作紀錄、系統狀態。", 0.6, 6.4, 12.1, 0.45, { fontSize: 15, color: HEX.soft });
  s.addNotes("給人用的介面是 6 個站，一站只做一件事，每站都有一個大大的「下一站」。設計對象包含有閱讀困難的同事：暖色米白底、深灰字，對比至少 7 比 1；大字、寬行距；拉丁字母和數字用 Atkinson Hyperlegible；每個術語旁邊都有「這是什麼？」。原本的進階功能全部保留在進階頁。");

  // =============================================================== 10. agents
  s = S("CONTENT", "使用者");
  s.addText("給 agent 用：MCP、A2A、AG-UI", { placeholder: "title" });
  const ag = [
    ["plug", "MCP", "Claude、opencode 這類工具型 agent", ["python -m cellgen_platform.mcp_server", "一次呼叫：layout_cell(cell, preset)", "預設是雲端身分：看不到機密"], HEX.m1],
    ["link", "A2A", "別的 agent 把任務丟過來", ["GET /.well-known/agent-card.json", "POST /api/platform/a2a（JSON-RPC）", "message/send、stream、tasks/get"], HEX.m2],
    ["eye", "AG-UI", "網頁即時看 AI 每一步", ["POST /api/platform/agui（SSE）", "第 3 站「AI 幫我做」就用它", "也能接 CopilotKit 之類的前端"], HEX.diff],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.1;
    card(s, x, 1.5, 3.85, 4.1);
    await icon(s, ag[i][0], x + 0.3, 1.8, 0.75, ag[i][4]);
    txt(s, ag[i][1], x + 1.25, 1.78, 2.4, 0.5, { fontSize: 28, bold: true });
    txt(s, ag[i][2], x + 1.25, 2.3, 2.5, 0.4, { fontSize: 14, color: HEX.soft });
    txt(s, ag[i][3].map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 2,
        fontFace: j < 2 && /[/(]/.test(t) && !/[\u4e00-\u9fff]/.test(t) ? "Consolas" : FONT } })),
        x + 0.3, 3.0, 3.35, 2.4, { fontSize: 15, paraSpaceAfter: 10 });
  }
  card(s, 0.6, 5.85, 12.1, 0.9, { fill: HEX.okTint, line: HEX.ok, noShadow: true });
  txt(s, [{ text: "實測 2026-12-25：", options: { bold: true, color: HEX.ok } },
          { text: "A2A 排 INV_X1 → 分數 1021、三個檢查全過；AG-UI 排 NAND2_X1 → 分數 3040、三個檢查全過。" }],
      0.9, 5.95, 11.5, 0.7, { fontSize: 17, valign: "middle" });
  s.addNotes("給 agent 有三個門，全部走同一個 Action API。MCP 給 Claude Code、opencode 這類會呼叫工具的 agent，一次 layout_cell 就能排一顆 cell；預設身分是雲端，看不到機密。A2A 讓別的 agent 把『幫我排這顆 cell』當成任務丟過來。AG-UI 是即時事件流，網頁第 3 站就是用它顯示 AI 每一步。下面是今天用 examples/agents 的兩個腳本實測的結果。");

  // =============================================================== 11. on-prem
  s = S("CONTENT", "使用者");
  s.addText("地端優先：客戶設計不出門", { placeholder: "title" });
  card(s, 0.6, 1.5, 6.6, 4.6, { fill: HEX.okTint, line: HEX.ok });
  await icon(s, "lock", 0.9, 1.8, 0.75, HEX.ok);
  txt(s, "公司裡（本機）", 1.85, 1.85, 4.5, 0.6, { fontSize: 24, bold: true, color: HEX.ok });
  const local = ["人、地端 AI（Ollama qwen3:8b）", "機密電路、機密 episode 都可以用", "資料庫、檔案都在本機硬碟", "權重微調也在本機 GPU 跑"];
  txt(s, local.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 3 } })), 0.95, 2.8, 6.0, 2.6, { fontSize: 18, paraSpaceAfter: 10 });
  card(s, 7.7, 1.5, 5.0, 4.6, { fill: HEX.card });
  await icon(s, "x", 8.0, 1.8, 0.75, HEX.bad);
  txt(s, "外面（雲端）", 8.95, 1.85, 3.5, 0.6, { fontSize: 24, bold: true, color: HEX.bad });
  const cloud = ["雲端 AI（經 MCP）", "A2A 呼叫者（預設）", "匯出檔"];
  txt(s, cloud.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 2 } })), 8.05, 2.8, 4.4, 1.5, { fontSize: 18, paraSpaceAfter: 10 });
  txt(s, "→ 看不到機密。被擋時回 403，或任務狀態 rejected。", 8.05, 4.35, 4.4, 0.9, { fontSize: 16, color: HEX.soft });
  card(s, 0.6, 6.25, 12.1, 0.55, { fill: HEX.card, noShadow: true });
  txt(s, "每個出口都檢查：開 episode、執行動作、讀狀態、查詢、讀對話、匯出。上傳時預設勾「客戶設計」。", 0.85, 6.25, 11.7, 0.55, { fontSize: 15, valign: "middle" });
  s.addNotes("公司很在意的一點：客戶設計不能上雲。平台的規則是，機密的電路和 episode 只在本機用，地端的 qwen3:8b 可以用，雲端模型、A2A 呼叫者、匯出檔都拿不到。檢查不是只在入口，而是每個出口：開 episode、執行動作、讀狀態、查詢、讀對話、匯出。我們今天實測，A2A 送一份系統裡已經標成機密的電路，任務直接被拒絕。");

  // =============================================================== 12. results
  pres.addSection({ title: "成果" });
  s = S("CONTENT", "成果");
  s.addText("成果：資料庫裡已經有的東西", { placeholder: "title" });
  const tiles = [["270", "工作紀錄（episode）"], ["662", "次求解"], ["447", "個解出的版面"], ["398", "個三關全過"]];
  for (let i = 0; i < 4; i++) {
    const x = 0.6 + i * 3.05;
    card(s, x, 1.45, 2.85, 1.65);
    txt(s, tiles[i][0], x + 0.25, 1.55, 2.4, 0.95, { fontSize: 48, bold: true, color: i === 3 ? HEX.ok : HEX.brand });
    txt(s, tiles[i][1], x + 0.25, 2.5, 2.5, 0.45, { fontSize: 16, color: HEX.soft });
  }
  s.addChart(pres.charts.BAR, [{ name: "episode", labels: ["人", "雲端 AI", "地端 AI", "自動探索", "重播"], values: [95, 76, 75, 21, 3] }], {
    x: 0.6, y: 3.3, w: 6.4, h: 3.25, barDir: "bar", barGapWidthPct: 55, chartColors: [HEX.brand],
    showValue: true, dataLabelPosition: "outEnd", catAxisOrientation: "maxMin", valAxisHidden: true,
    showTitle: true, title: "誰在操作（episode 數）", ...chartText, valGridLine: { style: "none" },
  });
  card(s, 7.3, 3.4, 5.4, 3.15, { noShadow: true });
  txt(s, "丟丟看：5 個電路檔都過", 7.55, 3.52, 5.0, 0.5, { fontSize: 20, bold: true });
  const tr = [["INV_X1", "2", "1021"], ["NAND2_X1", "4", "3040"], ["AOI21_X1", "6", "5067"], ["AO21_X1（新）", "8", "7086"], ["MUX2_X1", "12", "11235"]];
  const rows = [[{ text: "cell", options: { bold: true } }, { text: "電晶體", options: { bold: true } }, { text: "分數", options: { bold: true } }, { text: "三關", options: { bold: true } }],
    ...tr.map((r) => [r[0], r[1], r[2], { text: "✓✓✓", options: { color: HEX.ok, bold: true } }])];
  s.addTable(rows, { x: 7.55, y: 4.05, w: 4.9, colW: [1.9, 0.95, 1.05, 1.0], fontFace: FONT, fontSize: 14, color: HEX.text,
    border: { type: "solid", color: HEX.lineSoft, pt: 0.75 }, rowH: 0.4, fill: { color: HEX.card } });
  txt(s, "9 種製程、48 種 cell。來源：資料庫副本（12-25）；丟丟看為 12-25 實測，FinFET_4T_SH。", 0.6, 6.62, 12.1, 0.3, { fontSize: 11, color: HEX.soft });
  s.addNotes("成果。資料庫裡現在有 270 筆工作紀錄、662 次求解、447 個解出的版面，其中 398 個三關全過。操作者分佈：人 95、雲端 AI 76、地端 AI 75、自動探索 21、重播 3。涵蓋 9 種製程、48 種 cell。右邊是丟丟看的 5 個電路檔，今天每個都實際跑過一次，三關全過，包含一顆引擎元件庫裡沒有的新 cell AO21。數字來源是 data/platform/episodes.sqlite 的副本。");

  // =============================================================== 13. honest gates
  s = S("CONTENT", "成果");
  s.addText("誠實說明：門檻真的在擋東西", { placeholder: "title" });
  s.addChart(pres.charts.BAR, [{ name: "排序準確率", labels: ["舊版自己報的", "沒看過的 episode", "新候選版"], values: [0.81, 0.62, 0.38] }], {
    x: 0.6, y: 1.45, w: 6.0, h: 3.7, barDir: "col", barGapWidthPct: 70, chartColors: [gray, HEX.brand, "C3C0B7"],
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.00", valAxisMinVal: 0, valAxisMaxVal: 1,
    valAxisMajorUnit: 0.25, valAxisLabelFormatCode: "0.00", showTitle: true, title: "預測器：排序準確率", ...chartText,
  });
  s.addChart(pres.charts.BAR, [{ name: "Wilson 下界", labels: ["in-0001（10 次對 9）", "pb-0062（3 次對 3）", "in-0003（8 次對 6）", "pb-0059（2 次對 2）"], values: [0.60, 0.44, 0.41, 0.34] }], {
    x: 6.75, y: 1.45, w: 6.0, h: 3.7, barDir: "bar", barGapWidthPct: 55, chartColors: [HEX.m1],
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.00", catAxisOrientation: "maxMin",
    valAxisMinVal: 0, valAxisMaxVal: 1, valAxisMajorUnit: 0.2, valAxisLabelFormatCode: "0.0",
    showTitle: true, title: "知識條目：精確度下界（門檻 0.8）", ...chartText,
  });
  card(s, 0.6, 5.35, 6.0, 1.4, { fill: HEX.warnTint, line: HEX.warn, noShadow: true });
  txt(s, "舊的 0.81 是高估：同一個 episode 同時在訓練和測試裡。換成沒看過的 episode 只有 0.62。新候選版 v8 是 0.38，被門檻擋下，沿用原版。",
      0.85, 5.45, 5.5, 1.2, { fontSize: 15, valign: "middle" });
  card(s, 6.75, 5.35, 5.95, 1.4, { fill: HEX.infoTint, line: HEX.info, noShadow: true });
  txt(s, "還沒有條目過 0.8。3 次全對的下界只有 0.44；約要連續 16 次成功。今晚的夜間佇列會跑精確度探針累積證據。",
      7.0, 5.45, 5.5, 1.2, { fontSize: 15, valign: "middle" });
  s.addNotes("這一張我們刻意放進來，因為門檻的價值在於它會擋東西。左邊是預測器：舊版自己報告的排序準確率是 0.81，但上線門檻用沒看過的 episode 重新考，只有 0.62，原因是同一個 episode 的資料同時出現在訓練和測試裡。新訓練的候選版只有 0.38，被擋下來，沒有上線。右邊是知識條目的精確度下界，最高的是 in-0001 的 0.60，還沒有任何一條過 0.8。這是資料量的問題：3 次全對的下界是 0.44，大約要連續 16 次成功才夠。來源：資料庫副本的 playbook 欄位，以及今天隱式層 gate 的執行結果。");

  // =============================================================== 14. tech stack
  s = S("CONTENT", "成果");
  s.addText("用到的技術", { placeholder: "title" });
  const stack = [
    ["chip", "求解", "OR-Tools CP-SAT（UCSD SMTCellUCSD 2.0 引擎）"], ["code", "後端", "Python 3.11、FastAPI、Pydantic"],
    ["list", "資料", "SQLite（append-only 事件）、FTS5 全文檢索"], ["grid", "前端", "React 19、Vite、Tailwind CSS 4、TanStack Query"],
    ["robot", "AI", "Ollama qwen3:8b（地端）；QLoRA 微調；雲端模型經 MCP"], ["chart", "預測器", "scikit-learn 梯度提升樹"],
    ["plug", "協定", "MCP、A2A（JSON-RPC）、AG-UI（SSE）、REST"], ["flask", "兩區", "opencode 沙盒；實驗區 worker"],
  ];
  for (let i = 0; i < 8; i++) {
    const col = i % 2, row = Math.floor(i / 2);
    const x = 0.6 + col * 6.15, y = 1.5 + row * 1.28;
    card(s, x, y, 5.95, 1.1, { noShadow: true });
    await icon(s, stack[i][0], x + 0.22, y + 0.22, 0.66, [HEX.brand, HEX.m1, HEX.diff, HEX.m2][row]);
    txt(s, stack[i][1], x + 1.1, y, 1.2, 1.1, { fontSize: 20, bold: true, valign: "middle" });
    txt(s, stack[i][2], x + 2.25, y, 3.55, 1.1, { fontSize: 15, valign: "middle", color: HEX.soft });
  }
  txt(s, "字型以 npm 套件打包，網頁不用連外部字型網站。", 0.6, 6.53, 12.1, 0.35, { fontSize: 14, color: HEX.soft });
  s.addNotes("技術組合。求解是 OR-Tools 的 CP-SAT，引擎是 UCSD 的 SMTCellUCSD 2.0。後端 Python 3.11 加 FastAPI，資料用 SQLite 的 append-only 事件表。前端是 React 19、Vite、Tailwind。AI 是地端 Ollama 的 qwen3:8b，權重層用 QLoRA；雲端模型只能經 MCP 進來。預測器用 scikit-learn。Agent 協定有 MCP、A2A、AG-UI。求解、驗證和地端模型都在本機跑。");

  // =============================================================== 15. benefits
  s = S("CONTENT", "成果");
  s.addText("好處：以前 vs 現在", { placeholder: "title" });
  const ben = [
    ["誰能用", "會改引擎程式碼的人", "會上傳檔案的人"],
    ["結果可信嗎", "自己看圖", "三個自動檢查，每一步留紀錄"],
    ["經驗", "在某人腦袋裡", "有證據的知識條目，可查、可重播"],
    ["AI", "會照錯的記憶做", "沒過門檻的動作條目不進簡報"],
    ["機密", "靠人記得", "每個出口自動檢查"],
    ["整合", "只有一個桌面 GUI", "MCP、A2A、AG-UI、REST"],
  ];
  txt(s, "以前", 3.3, 1.4, 4.2, 0.45, { fontSize: 20, bold: true, color: HEX.soft });
  txt(s, "現在", 7.9, 1.4, 4.6, 0.45, { fontSize: 20, bold: true, color: HEX.ok });
  for (let i = 0; i < ben.length; i++) {
    const y = 1.95 + i * 0.8;
    card(s, 0.6, y, 12.1, 0.68, { noShadow: true, fill: i % 2 ? HEX.paper : HEX.card, line: HEX.lineSoft });
    txt(s, ben[i][0], 0.85, y, 2.3, 0.68, { fontSize: 18, bold: true, valign: "middle" });
    txt(s, ben[i][1], 3.3, y, 4.2, 0.68, { fontSize: 17, valign: "middle", color: HEX.soft });
    await icon(s, "right", 7.35, y + 0.17, 0.34, HEX.gray);
    txt(s, ben[i][2], 7.9, y, 4.7, 0.68, { fontSize: 17, valign: "middle", bold: true, color: HEX.ok });
  }
  s.addNotes("好處用以前和現在比。以前要會改引擎程式碼，現在會上傳檔案就能用。以前結果要自己看圖，現在有三個自動檢查，每一步都留紀錄。經驗以前在某人腦袋裡，現在變成有證據、可以重播的知識條目。沒過精確度門檻的動作條目，不會放進 AI 的簡報。機密自動檢查。整合上，除了網頁，還有 MCP、A2A、AG-UI、REST。另外，長時間的工作排到晚上 7 點以後的夜間佇列，不會卡住白天的開發。");

  // =============================================================== 16. demo
  pres.addSection({ title: "下一步" });
  s = S("CONTENT", "下一步");
  s.addText("Demo：3 分鐘丟丟看", { placeholder: "title" });
  const demo = [
    [".\\scripts\\start.ps1 -Install", "第一次安裝（之後只要 start.ps1）"],
    ["打開 localhost:5180", "看到「從這裡開始」和 6 個站"],
    ["丟 examples\\try-me\\4-ao21-new.cdl", "第 1 站：讀到 8 顆電晶體"],
    ["FinFET 標準款 → 一鍵求解 → 啟動", "第 2、3 站"],
    ["看三個勾：求解、結構、LVS", "第 4 站：分數 7086"],
    ["全部下載，再按「好」", "第 5、6 站：版面圖、版面 JSON、報告"],
  ];
  for (let i = 0; i < 6; i++) {
    const y = 1.45 + i * 0.86;
    num(s, i + 1, 0.6, y + 0.08, 0.55);
    txt(s, demo[i][0], 1.35, y, 5.0, 0.45, { fontSize: 18, bold: true, fontFace: /^[.a-z打丟選看下]/.test(demo[i][0]) ? FONT : FONT });
    txt(s, demo[i][1], 1.35, y + 0.43, 5.0, 0.38, { fontSize: 14, color: HEX.soft });
  }
  // both pictures come from shoot_ui.js (one real run of 4-ao21-new.cdl through the UI)
  shotOrPlaceholder(s, "station-4.png", 6.7, 1.45, 6.0, 2.42, "第 4 站：版面圖和三個檢查");
  shotOrPlaceholder(s, "stations.png", 6.7, 4.05, 4.2, 2.65, "6 個站的真實畫面");
  txt(s, "上：第 4 站，AO21_X1 的版面和三個勾。\n下：同一次操作的 6 個站。", 11.1, 4.1, 1.65, 2.2, { fontSize: 13, color: HEX.soft });
  s.addNotes("Demo 步驟。第一次執行 start.ps1 -Install，之後只要 start.ps1。打開 localhost:5180，把 examples/try-me 的 4-ao21-new.cdl 丟進第 1 站，它會讀到 8 顆電晶體。選 FinFET 標準款，一鍵求解，大約 20 秒。第 4 站看三個勾和分數 7086，這是一顆引擎元件庫裡沒有的新 cell。第 5 站下載版面圖、版面 JSON 和報告（GDS、LEF 引擎現在還不會產生），第 6 站按好，系統就把這次的經驗記下來。如果時間夠，第 3 站改選『AI 幫我做』，看 AG-UI 即時串流。");

  // =============================================================== 17. roadmap
  s = S("CONTENT", "下一步");
  s.addText("接下來", { placeholder: "title" });
  const road = [
    ["今晚 19:00", "夜間佇列", ["實驗 1 用最終程式重跑", "權重層完整微調，和 base 比", "精確度探針、預測器重訓＋門檻", "library_run 補卡住的 cell、一致性檢查"], HEX.brand],
    ["下一步", "補上缺口", ["接 DRC deck，產生 GDS／LEF", "條目累積到約 16 次證據", "2M0 大 cell：第一輪 19/46，交給較強的模型當老師"], HEX.m1],
    ["之後", "擴大", ["RL：先等顯式層的實驗結論", "更多製程（CFET、QFET 已有 LVS）", "更多真實客戶 cell"], HEX.diff],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.1;
    s.addShape(pres.shapes.OVAL, { x: x + 0.1, y: 1.62, w: 0.36, h: 0.36, fill: { color: road[i][3] }, line: { color: road[i][3] } });
    if (i < 2) s.addShape(pres.shapes.LINE, { x: x + 2.3, y: 1.8, w: 1.75, h: 0, line: { color: HEX.line, width: 2 } });
    txt(s, road[i][0], x + 0.6, 1.55, 3.2, 0.5, { fontSize: 20, bold: true, color: road[i][3] });
    card(s, x, 2.25, 3.85, 3.95);
    txt(s, road[i][1], x + 0.3, 2.45, 3.3, 0.5, { fontSize: 24, bold: true });
    txt(s, road[i][2].map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < road[i][2].length - 1 } })),
        x + 0.3, 3.1, 3.3, 3.0, { fontSize: 18, paraSpaceAfter: 12 });
  }
  txt(s, "來源：docs/flywheel-design.md 第 10 節、docs/status-20261225.md 第 5 節。", 0.6, 6.55, 12.1, 0.35, { fontSize: 12, color: HEX.soft });
  s.addNotes("接下來。今晚 7 點以後，夜間佇列會依序跑：實驗 1 用最終程式重跑、權重層完整微調並和 base 模型比、所有到期條目的精確度探針、預測器重訓加門檻、library_run 補卡住的 cell，最後一致性檢查。之後要補的缺口：DRC 還沒接；引擎還不會產生 GDS 和 LEF；知識條目要累積到大約 16 次證據才能過門檻；2M0 的大 cell 第一輪只過了 19/46，要交給較強的模型當老師。RL 先等顯式層的實驗結論。");

  // =============================================================== 18. closing
  s = S("TITLE_DARK", "下一步");
  s.addText("丟一個檔案，試試看", { placeholder: "title" });
  s.addText([{ text: ".\\scripts\\start.ps1 -Install", options: { breakLine: true, fontFace: "Consolas" } },
             { text: "examples/try-me/ → 第 1 站", options: { fontSize: 20, color: "C3C0B7" } }], { placeholder: "body" });
  txt(s, "README.md · docs/flywheel-design.md · docs/agent-protocols.md", 0.8, 6.5, 11, 0.4, { fontSize: 14, color: "A4A197" });
  s.addNotes("最後，歡迎大家自己試：一行指令安裝，把 examples/try-me 的檔案丟進第 1 站。README 有 3 分鐘上手，設計細節在 docs/flywheel-design.md，接 agent 看 docs/agent-protocols.md。謝謝大家。");

  await pres.writeFile({ fileName: OUT });
  if (APPLY_THEME) {
    const { applyTheme } = require(APPLY_THEME);
    await applyTheme(OUT, THEME);
  }
  // East Asian theme fonts: pptxgenjs leaves <a:ea typeface=""/>; point them at the same face.
  const zip = await JSZip.loadAsync(fs.readFileSync(OUT), { createFolders: false }); // no folder entries
  for (const name of Object.keys(zip.files).filter((n) => /ppt\/theme\/theme\d+\.xml$/.test(n))) {
    let xml = await zip.file(name).async("string");
    xml = xml.replace(/<a:ea typeface="[^"]*"\s*\/>/g, `<a:ea typeface="${FONT}"/>`);
    zip.file(name, xml);
  }
  // Copy files only (no folder entries: cloud services fail to open zips with them).
  const clean = new JSZip();
  for (const [n, f] of Object.entries(zip.files)) if (!f.dir) clean.file(n, await f.async("nodebuffer"), { createFolders: false });
  fs.writeFileSync(OUT, await clean.generateAsync({ type: "nodebuffer", compression: "DEFLATE" }));
  console.log("wrote", OUT);
})().catch((e) => { console.error(e); process.exit(1); });

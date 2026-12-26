// Build docs/presentation/cellgen-intro.pptx (pptxgenjs).
//
//   cd <scratch node project with pptxgenjs, sharp and jszip>
//   NODE_PATH=./node_modules PPTX_APPLY_THEME=<pptx skill>/scripts/apply_theme.js \
//     node <repo>/docs/presentation/build/build_deck.js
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

// =====================================================================================
// NUMBERS AND SENTENCES THAT CHANGE. Edit them here only; slides and notes read them.
// Counts: python -X utf8 docs/presentation/build/count_facts.py
// =====================================================================================
const BACKUP = 21; // slide number of the recorded demo; the build stops if it is wrong
const FACTS = {
  date: "2026-12-26",
  counted: "2026-12-26 09:12",
  episodes: 855, solves: 1459, solved: 886, passed: 743, processes: 9, cells: 48,
  verified: 0, // knowledge entries past the precision gate
  operators: [["重播測試（程式）", 512], ["地端 AI", 151], ["人", 95], ["雲端 AI", 76], ["自動探索", 21]],
  // solved but not passing: only placed (no wires yet), a relaxed rule, a failed structure check
  notPassing: { unrouted: 103, relaxed: 37, structure: 3 },
  probes: { helpful: 8, neutral: 380, harmful: 10 }, // replayed lessons (precision_probes; errors and void trials left out)
  finetune: "微調模型 v2 沒有比原版好，系統自動擋下，繼續用原版 qwen3:8b。",
};
FACTS.replays = FACTS.probes.helpful + FACTS.probes.neutral + FACTS.probes.harmful;
FACTS.resultsNote = `這些數字是 ${FACTS.counted} 從平台資料庫的複本數的。${FACTS.episodes} 筆工作紀錄，` +
  `${FACTS.solves.toLocaleString("en-US")} 次求解，${FACTS.solved} 次有解，其中 ${FACTS.passed} 次三個檢查全部通過。` +
  `有解但沒通過的：${FACTS.notPassing.unrouted} 次只排了位置、還沒接線；${FACTS.notPassing.relaxed} 次放寬了規則，不算合格；` +
  `${FACTS.notPassing.structure} 次結構檢查沒過。要說清楚：一半以上的工作紀錄是程式自動重播，用來驗證經驗，不是 ${FACTS.episodes} 個人的設計。` +
  "右邊是「丟丟看」的 5 個電路檔，12-25 實際排過，三個檢查都通過；AO21 是引擎元件庫裡沒有的新 cell。分數越小越好。" +
  "這幾顆都不大，最大的 12 個電晶體。大的 cell 還很難：在限制最多的 2M0 製程上，46 顆只過了 19 顆。";
const GATES = {
  title: "門檻有在擋，錯了也查得出來",
  probe: {
    title: `把學到的做法重播 ${FACTS.replays} 次，結果怎樣？`,
    labels: ["變好", "沒有變化", "變差"], values: [FACTS.probes.helpful, FACTS.probes.neutral, FACTS.probes.harmful], colors: ["23603A", "8B857A", "9A3F22"],
    text: `從紀錄裡整理出來的做法，大多沒有幫助。\n目前 ${FACTS.verified} 條通過門檻。`,
  },
  rows: [
    ["chart", "預測器：會猜「解不解得出來」", "沒看過的 27 題，對 26 題。全猜「可以」只對 19 題。至於「哪一步比較好」，還不能下結論。"],
    ["robot", "微調模型 v2：擋下", "14 題裡，v2 過 12 題，原版也過 12 題。沒有比較好，所以繼續用原版。"],
    ["alert", "我們自己也算錯過", "模型的分數算錯，有些規則也判錯。都從紀錄裡找到，也修好了。"],
  ],
  notes: `這一頁講門檻有沒有用。系統把從紀錄裡整理出來的做法拿去重播，一共 ${FACTS.replays} 次。真的變好的只有 ${FACTS.probes.helpful} 次，` +
    `${FACTS.probes.neutral} 次沒有變化，${FACTS.probes.harmful} 次變差。如果不檢查，就把這些做法給 AI，它會照著做，白花時間。目前通過門檻的做法是 ${FACTS.verified} 條。` +
    "這不是做白工，這是門檻該做的事。" +
    "預測器現在用第 11 版。它猜這一步「解不解得出來」：27 題沒看過的題目，猜對 26 題。如果每題都猜「解得出來」，只會對 19 題。" +
    "要補一句：27 題裡有 11 題，那顆 cell 在訓練資料裡也出現過。至於「哪一步比較好」，資料還太少，不能下結論。" +
    "微調模型 v2：用 14 題沒訓練過的題目考。v2 過 12 題，原版也過 12 題；同一題比分數，v2 贏 0 題、輸 1 題。沒有比較好，所以系統擋下，繼續用原版 qwen3:8b。訓練的流程走得通，缺的是更多、更好的資料。" +
    "最後老實講，我們自己也算錯過。預測器的考試本來不公平，舊版看過題目；微調模型的分數本來算錯，12 月 25 日晚上放行了，隔天重新評分才撤下來；標成「不要做」的規則本來有 10 條，其中 9 條是判錯的。" +
    "因為每一步都有紀錄，我們在 12 月 26 日把它們都找出來，用紀錄重新計算，不用重新求解。判斷規則寫在設計文件第 11 節。",
};
const ROAD = {
  done: [`做法重播 ${FACTS.replays} 次`, "預測器、微調模型重新考過", "實驗 1 第一次跑完", "找到並修好幾個記錄上的錯"],
  notes: `剛做完的：12 月 25 日晚上跑了 9.4 個小時。把整理出來的做法拿去重播，到現在一共算數 ${FACTS.replays} 次。` +
    "預測器重訓並考試，微調模型訓練並評分，實驗 1 第一次完整跑完，2M0 的大 cell 也再試了一輪。" +
    "隔天看結果的時候，找到並修好幾個記錄上的錯。下一步是補缺口：實驗 1 要先改設計，讓兩組真的看到不一樣的東西，再重跑。DRC 還沒接，GDS 和 LEF 還沒有輸出，沒有這些就還不能直接送下線。" +
    "之後要擴大：2M0 製程的 46 顆 cell，第一輪過了 19 顆，12 月 25 日晚上再試一輪，沒有增加，所以打算請更強的模型當老師。強化學習要等實驗有結論再做。",
};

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

// The layout drawing without its axes and legend (they are unreadable on a slide).
async function layoutPicture() {
  const buf = await sharp(IMG("tryme-ao21-layout.png")).extract({ left: 165, top: 0, width: 1935, height: 838 })
    .resize({ width: 1400 }).png().toBuffer();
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
      { text: { text: `CellGen 平台 · ${FACTS.date}`, options: { x: 0.6, y: 6.98, w: 6, h: 0.32, fontSize: 11,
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
  let count = 0;
  const S = (master, section) => { count += 1; return pres.addSlide({ masterName: master, sectionTitle: section }); };

  // =============================================================== 1. title
  pres.addSection({ title: "開場" });
  let s = S("TITLE_DARK", "開場");
  s.addImage({ data: await layoutPicture(), x: 6.75, y: 0.7, w: 5.95, h: 2.58, altText: "系統排出來的 AO21_X1 版面圖", objectName: "layout" });
  s.addText("CellGen 平台", { placeholder: "title" });
  s.addText([{ text: "丟一個電路檔，自動排好版面，再檢查對不對", options: { breakLine: true } },
             { text: "Agent-native standard-cell place & route", options: { fontSize: 18, color: "C3C0B7" } }],
            { placeholder: "body" });
  const stations = [["upload", "放電路"], ["layers", "選製程"], ["play", "開始排版"], ["eye", "看結果"], ["download", "拿檔案"], ["sparkle", "教系統"]];
  for (let i = 0; i < 6; i++) {
    const x = 0.8 + i * 2.02;
    await icon(s, stations[i][0], x, 5.55, 0.58, i === 0 ? HEX.brand : "46443F");
    txt(s, `${i + 1} ${stations[i][1]}`, x + 0.68, 5.66, 1.3, 0.4, { fontSize: 16, color: "E5E1D8" });
  }
  txt(s, `${FACTS.date} · 內部競賽`, 0.8, 6.7, 6, 0.4, { fontSize: 14, color: "A4A197" });
  s.addNotes("大家好，這是 CellGen 平台。一句話：丟一個電路檔進來，系統自動排好標準元件的版面，再檢查它對不對。右上角就是系統排出來的一張版面圖。每做一次，系統都會留下紀錄，從裡面學。下面這排是網頁上的 6 個站，等一下 demo 會一站一站走。");

  // =============================================================== 2. what it is
  s = S("CONTENT", "開場");
  s.addText("這是什麼：電路檔進去，版面圖出來", { placeholder: "title" });
  card(s, 0.6, 1.5, 3.7, 3.35);
  txt(s, "電路檔（.cdl）", 0.9, 1.7, 3.2, 0.5, { fontSize: 22, bold: true });
  txt(s, [".SUBCKT AO21_X1 …", "MN0 nz B  VSS …", "MN1 nz A1 nx  …", "MP0 ny B  VDD …", "…共 8 顆電晶體"].map((t, j) => ({ text: t, options: { breakLine: j < 4 } })),
      0.9, 2.3, 3.2, 1.7, { fontSize: 14, fontFace: "Consolas", color: HEX.soft });
  txt(s, "寫著：誰接到誰", 0.9, 4.2, 3.2, 0.4, { fontSize: 16 });
  arrow(s, 4.42, 3.1, 5.0, 3.1, HEX.brand);
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.1, y: 2.1, w: 2.0, h: 2.0, rectRadius: 0.2, fill: { color: HEX.brand }, line: { color: HEX.brandDark }, objectName: "cellgen" });
  await icon(s, "chip", 5.75, 2.25, 0.7, HEX.brandDark);
  txt(s, [{ text: "CellGen", options: { bold: true, fontSize: 22, breakLine: true } }, { text: "約 10–20 秒", options: { fontSize: 15 } }],
      5.1, 3.05, 2.0, 0.9, { color: "FFFFFF", align: "center" });
  arrow(s, 7.2, 3.1, 7.78, 3.1, HEX.brand);
  card(s, 7.9, 1.5, 4.8, 3.35);
  txt(s, "版面圖", 8.2, 1.7, 3.2, 0.5, { fontSize: 22, bold: true });
  s.addImage({ data: await layoutPicture(), x: 8.2, y: 2.25, w: 4.2, h: 1.82, altText: "AO21_X1 版面圖", objectName: "layout" });
  txt(s, "畫著：電晶體放哪、線怎麼走", 8.2, 4.2, 4.3, 0.4, { fontSize: 16 });
  const what = [["grid", "標準元件是什麼？", "晶片的小積木。晶片就是用很多積木拼起來的。", HEX.info],
                ["refresh", "為什麼要自動排？", "換一種製程，每顆積木都要重新排一次。", HEX.warn],
                ["checkCircle", "怎麼知道是對的？", "三個檢查：求解、結構、邏輯 LVS。", HEX.ok]];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.1;
    await icon(s, what[i][0], x, 5.25, 0.6, what[i][3]);
    txt(s, what[i][1], x + 0.75, 5.2, 3.0, 0.4, { fontSize: 18, bold: true });
    txt(s, what[i][2], x + 0.75, 5.62, 3.05, 0.9, { fontSize: 16, color: HEX.soft });
  }
  s.addNotes("先用一張圖說清楚。左邊是電路檔，寫著哪個電晶體接到哪裡。右邊是版面圖，畫著每顆電晶體放在哪、線怎麼走。中間這一步就是我們做的事。標準元件是晶片的小積木；換一種製程，每顆積木都要重新排。排完以後有三個檢查。求解：電腦有沒有找到排法。結構：線有沒有超出範圍、有沒有兩條線疊在一起。邏輯 LVS：版面上的接法，和電路檔是不是一樣。時間是在開發用的這台電腦上量的：這顆 8 個電晶體的 cell，約 10 到 20 秒。");

  // =============================================================== 3. problem
  s = S("CONTENT", "開場");
  s.addText("以前排一顆 cell，卡在三個地方", { placeholder: "title" });
  const probs = [
    ["code", "改規則要改程式碼", "加一條規則，要手改引擎的 main.py。不能單獨開關，也不能比較。", "來源：docs/plan.md"],
    ["clock", "結果會互相蓋掉", "有一顆 cell 跑了 403.9 秒。但是兩次結果會寫進同一個資料夾。", "來源：docs/plan.md（AOI21_X2）"],
    ["alert", "AI 會照著錯的記憶做", "給 AI 全錯的記憶，解題率從 38% 掉到 4%。比沒有記憶還差。", "來源：KNS 研究（西洋棋，qwen3:8b）"],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.125;
    card(s, x, 1.55, 3.85, 4.7);
    await icon(s, probs[i][0], x + 0.35, 1.9, 0.85, [HEX.brand, HEX.warn, HEX.bad][i]);
    txt(s, probs[i][1], x + 0.35, 3.0, 3.3, 0.55, { fontSize: 22, bold: true });
    txt(s, probs[i][2], x + 0.35, 3.7, 3.2, 1.7, { fontSize: 18, lineSpacingMultiple: 1.25 });
    txt(s, probs[i][3], x + 0.35, 5.7, 3.3, 0.35, { fontSize: 12, color: HEX.soft });
  }
  s.addNotes("先講問題。第一，原本的引擎要加一條規則，只能去改 main.py。沒有開關，也沒辦法量它到底有沒有用。第二，求解可能很久：CFET 的 AOI21_X2 跑了 403.9 秒，而且兩次結果會寫到同一個資料夾，互相蓋掉。第三，是用 AI 以後才有的問題。我們另一個研究 KNS，用西洋棋題目測地端小模型：模型會照著記憶做，不管對錯。記憶全錯時，解題率從 38% 掉到 4%。所以不能隨便把經驗塞給 AI。");

  // =============================================================== 4. one picture
  s = S("CONTENT", "開場");
  s.addText("解法：一個入口，三個檢查，三層學習", { placeholder: "title" });
  s.addImage({ path: IMG("architecture.gif"), x: 0.6, y: 1.45, w: 8.6, h: 4.8375, altText: "平台架構動畫" });
  const pts = [["1", "一個入口", "人、地端 AI、雲端 AI，都走 Action API。"],
               ["2", "三個檢查", "求解、結構、邏輯 LVS。都過才算數。"],
               ["3", "三層學習", "知識條目、預測器、微調模型。過門檻才上線。"]];
  for (let i = 0; i < 3; i++) {
    const y = 1.55 + i * 1.65;
    num(s, pts[i][0], 9.5, y, 0.55);
    txt(s, pts[i][1], 10.2, y + 0.02, 2.5, 0.5, { fontSize: 22, bold: true });
    txt(s, pts[i][2], 10.2, y + 0.55, 2.5, 1.05, { fontSize: 16, color: HEX.soft });
  }
  s.addNotes("這張動畫是整個系統，12 秒一輪。左邊是操作者，上面是開發區和實驗區，全部只走一個入口：Action API。動作送進來以後求解，再做三個檢查。結構和邏輯 LVS 是另外寫的程式，不靠求解器自己說。每一步都記成可以重播的工作紀錄。然後三層一起學：看得懂的知識條目、小模型預測器、微調的地端模型。學到的東西，過了門檻，才交給下一次的操作者。");

  // =============================================================== 5. what is new
  s = S("CONTENT", "開場");
  s.addText("新在哪裡：三件事", { placeholder: "title" });
  const news = [
    ["link", "人和 agent 走同一個入口", "網頁、MCP、A2A、AG-UI，都呼叫同一個 Action API。每一步都留紀錄，可以重播。", HEX.brand],
    ["checkCircle", "AI 說好不算，檢查過才算", "結構和邏輯 LVS 是獨立的程式。不靠求解器，也不靠 AI。", HEX.ok],
    ["lock", "經驗要有證據，才給 AI 照做", "每個做法要重播驗證：至少 5 次，保守估計的成功率 ≥ 80%。", HEX.info],
  ];
  for (let i = 0; i < 3; i++) {
    const y = 1.5 + i * 1.65;
    card(s, 0.6, y, 12.1, 1.45, { noShadow: true });
    await icon(s, news[i][0], 0.9, y + 0.3, 0.85, news[i][3]);
    txt(s, news[i][1], 2.1, y + 0.2, 10.3, 0.55, { fontSize: 24, bold: true });
    txt(s, news[i][2], 2.1, y + 0.8, 10.3, 0.5, { fontSize: 18, color: HEX.soft });
  }
  s.addNotes("和一般『把 AI 接上工具』比，新的地方有三個。第一，人和 agent 用同一個入口，所以紀錄長得一樣，可以重播、可以比較。第二，AI 說它做好了不算。檢查過了才算。第三，經驗不是寫下來就給 AI 用。要把那個做法拿去重播，至少 5 次，而且用保守的算法（Wilson 下界）估計，成功率至少 8 成，才會叫 AI 照做。這個門檻來自我們的 KNS 研究。");

  // =============================================================== 6. demo
  pres.addSection({ title: "Demo" });
  s = S("CONTENT", "Demo");
  s.addText("Demo：從電路檔走到版面，6 站", { placeholder: "title" });
  const demo = [
    ["丟進 4-ao21-new.cdl", "看：讀到 8 顆電晶體"],
    ["點「FinFET 標準款」", "看：卡片出現「已選」"],
    ["選「一鍵求解」，按「啟動」", "看：現在在做什麼。約 10–20 秒"],
    ["看版面圖和三個檢查", "看：三個「通過」，分數 7086"],
    ["按「全部下載」", "拿：版面圖、版面 JSON、報告"],
    ["按「好」，再按「送出意見」", "看：系統學到了什麼"],
  ];
  for (let i = 0; i < 6; i++) {
    const y = 1.45 + i * 0.83;
    num(s, i + 1, 0.6, y + 0.06, 0.55);
    txt(s, demo[i][0], 1.35, y, 5.0, 0.42, { fontSize: 19, bold: true });
    txt(s, demo[i][1], 1.35, y + 0.41, 5.0, 0.36, { fontSize: 15, color: HEX.soft });
  }
  shotOrPlaceholder(s, "station-4.png", 6.55, 1.5, 6.15, 3.0, "第 4 站：版面圖和三個檢查");
  txt(s, "第 4 站的真實畫面：AO21_X1，三個檢查都通過。", 6.55, 4.6, 6.15, 0.4, { fontSize: 15, color: HEX.soft });
  card(s, 6.55, 5.2, 6.15, 1.1, { fill: HEX.infoTint, line: HEX.info, noShadow: true });
  txt(s, [{ text: "現場跑不動？", options: { bold: true, color: HEX.info, breakLine: true } },
          { text: `直接打 ${BACKUP} 再按 Enter，跳到第 ${BACKUP} 張錄好的畫面。` }],
      6.8, 5.32, 5.7, 0.95, { fontSize: 17 });
  s.addNotes(`Demo 前，網頁先開好、先跑過一次熱身。打開 localhost:5180。第 1 站，把 examples/try-me 的 4-ao21-new.cdl 丟進去，它讀到 8 顆電晶體。這是引擎元件庫裡沒有的新 cell。第 2 站，點 FinFET 標準款。第 3 站，選一鍵求解，按啟動，約 10 到 20 秒。第 4 站，看版面圖和三個檢查，分數 7086，越小越好。第 5 站，按全部下載。GDS 和 LEF 現在還不會產生，頁面會照實寫「這次沒有」。第 6 站，按好，再按送出意見。時間夠的話，回第 1 站，點「兩輸入 NAND 閘」，第 3 站改選「AI 幫我做」，約 30 秒到 3 分鐘。跑不動就跳到第 ${BACKUP} 張，是同一套流程錄好的畫面。`);

  // =============================================================== 7. human UI
  s = S("CONTENT", "Demo");
  s.addText("給人用：6 個站，一站只做一件事", { placeholder: "title" });
  const st6 = [
    ["upload", "放電路", "上傳檔案，或點範例。"], ["layers", "選製程", "點一張製程卡。"],
    ["play", "開始排版", "AI 做，或一鍵求解。"], ["eye", "看結果", "看圖和三個檢查。"],
    ["download", "拿檔案", "下載，或複製路徑。"], ["sparkle", "教系統", "說好或不好。"],
  ];
  for (let i = 0; i < 6; i++) {
    const col = i % 3, row = Math.floor(i / 3);
    const x = 0.6 + col * 2.8, y = 1.5 + row * 2.4;
    card(s, x, y, 2.6, 2.2);
    await icon(s, st6[i][0], x + 0.25, y + 0.25, 0.65, HEX.brand);
    txt(s, `${i + 1}`, x + 1.9, y + 0.22, 0.45, 0.6, { fontSize: 30, bold: true, color: HEX.gray, align: "right" });
    txt(s, st6[i][1], x + 0.25, y + 1.05, 2.2, 0.5, { fontSize: 24, bold: true });
    txt(s, st6[i][2], x + 0.25, y + 1.6, 2.3, 0.45, { fontSize: 15, color: HEX.soft });
  }
  card(s, 9.1, 1.5, 3.6, 4.6, { fill: HEX.brandTint, line: HEX.brand });
  txt(s, "當作每個人都有閱讀障礙", 9.35, 1.7, 3.2, 0.5, { fontSize: 18, bold: true, color: HEX.brandDark });
  const a11y = ["每站都寫：做什麼、看什麼、東西在哪", "右下角永遠是「下一站」", "字大、句子短、行距寬", "內文對比 7:1 以上", "術語旁邊有「這是什麼？」", "可以唸給你聽"];
  txt(s, a11y.map((t, j) => ({ text: t, options: { bullet: { indent: 14 }, breakLine: j < a11y.length - 1 } })),
      9.35, 2.3, 3.0, 3.7, { fontSize: 16, paraSpaceAfter: 9 });
  txt(s, "進階頁都還在：知識庫、訓練、實驗區、開發區、Agent 工作台、工作紀錄、系統狀態。", 0.6, 6.4, 12.1, 0.45, { fontSize: 15, color: HEX.soft });
  s.addNotes("給人用的介面是 6 個站，一站只做一件事。我們把每個使用者都當成有閱讀障礙來設計。每站固定回答三個問題：要做什麼、要看什麼、東西在哪。右下角永遠有一個大按鈕，告訴你下一站是哪裡。底色是暖色米白，內文的對比在 7 比 1 以上。英文和數字用 Atkinson Hyperlegible 字型。每個術語旁邊都有「這是什麼？」，也可以按「唸給我聽」。原本的進階功能全部保留在進階頁。");

  // =============================================================== 8. agents
  s = S("CONTENT", "Demo");
  s.addText("給 agent 用：MCP、A2A、AG-UI", { placeholder: "title" });
  const mono = (t) => ({ text: t, options: { fontFace: "Consolas", fontSize: 13 } });
  const ag = [
    ["plug", "MCP", "會用工具的 agent", [mono("python -m cellgen_platform.mcp_server"), mono("layout_cell(cell, preset)"), { text: "一次呼叫，排好一顆" }], HEX.m1, "INV_X1 → 1021"],
    ["link", "A2A", "別的 agent 交代工作", [mono("/.well-known/agent-card.json"), mono("POST /api/platform/a2a"), { text: "送任務、查進度、取消" }], HEX.m2, "INV_X1 → 1021"],
    ["eye", "AG-UI", "即時看 AI 每一步", [mono("POST /api/platform/agui"), { text: "第 3 站「AI 幫我做」就用它" }, { text: "別的前端也能接" }], HEX.diff, "NAND2_X1 → 3040"],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.125;
    card(s, x, 1.5, 3.85, 4.3);
    await icon(s, ag[i][0], x + 0.3, 1.8, 0.75, ag[i][4]);
    txt(s, ag[i][1], x + 1.25, 1.75, 2.4, 0.5, { fontSize: 28, bold: true });
    txt(s, ag[i][2], x + 1.25, 2.27, 2.5, 0.4, { fontSize: 15, color: HEX.soft });
    txt(s, ag[i][3].map((r, j) => ({ text: r.text, options: { ...(r.options || {}), breakLine: j < 2 } })),
        x + 0.3, 2.95, 3.4, 1.75, { fontSize: 16, paraSpaceAfter: 10 });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: x + 0.3, y: 4.9, w: 3.25, h: 0.6, rectRadius: 0.12, fill: { color: HEX.okTint }, line: { color: HEX.ok, width: 1 }, objectName: "tested" });
    txt(s, `✓ 實測 ${ag[i][5]}`, x + 0.3, 4.9, 3.25, 0.6, { fontSize: 16, bold: true, color: HEX.ok, align: "center", valign: "middle" });
  }
  txt(s, `實測 ${FACTS.date}，另開一個空的平台，三個檢查都通過。箭頭右邊是分數，越小越好。`, 0.6, 6.05, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  txt(s, "MCP 和 A2A 預設當成雲端來看待：看不到客戶設計。", 0.6, 6.42, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  s.addNotes(`給 agent 有三個門，全部走同一個 Action API。MCP 給會呼叫工具的 agent，例如 Claude Code、opencode，一次 layout_cell 就能排一顆 cell。A2A 讓別的 agent 把「幫我排這顆 cell」當成工作交過來，可以查進度、可以取消。AG-UI 是即時事件流，網頁第 3 站就是用它顯示 AI 每一步。${FACTS.date} 在一個全新安裝的平台上，三個門都實際跑過，三個檢查都通過。範例在 examples/agents。`);

  // =============================================================== 9. architecture
  pres.addSection({ title: "系統" });
  s = S("CONTENT", "系統");
  s.addText("架構：五個元件，一條寫入路徑", { placeholder: "title" });
  const comps = [
    ["robot", "操作者", "人、地端 AI、雲端 AI、自動探索", HEX.soft],
    ["link", "Action API", "唯一的寫入路徑。動作都有版本。", HEX.brand],
    ["checkCircle", "驗證器", "求解、結構、邏輯 LVS。DRC 還沒接。", HEX.ok],
    ["list", "工作紀錄", "只能加，不能改。可以完整重播。", HEX.info],
    ["book", "三層學習", "知識條目、預測器、模型權重", HEX.m2],
  ];
  for (let i = 0; i < 5; i++) {
    const x = 0.6 + i * 2.475;
    card(s, x, 1.55, 2.2, 3.1, i === 1 ? { fill: HEX.brandTint, line: HEX.brand } : {});
    await icon(s, comps[i][0], x + 0.25, 1.85, 0.75, comps[i][3]);
    txt(s, comps[i][1], x + 0.25, 2.8, 1.85, 0.5, { fontSize: 20, bold: true });
    txt(s, comps[i][2], x + 0.25, 3.32, 1.75, 1.2, { fontSize: 16, color: HEX.soft });
    if (i < 4) arrow(s, x + 2.22, 3.1, x + 2.48, 3.1);
  }
  txt(s, "五個原則", 0.6, 4.95, 3, 0.45, { fontSize: 20, bold: true, color: HEX.brand });
  const rules = ["只有一條寫入路徑", "各層不互相呼叫", "上線要過門檻、留紀錄", "考題只當裁判，不拿來學", "每個出口都查機密"];
  for (let i = 0; i < 5; i++) {
    const col = i % 3, row = Math.floor(i / 3);
    num(s, i + 1, 0.6 + col * 4.1, 5.5 + row * 0.6, 0.42, HEX.soft);
    txt(s, rules[i], 1.15 + col * 4.1, 5.5 + row * 0.6, 3.5, 0.42, { fontSize: 17, valign: "middle" });
  }
  s.addNotes("架構有五個元件。操作者可以是人、地端的 qwen3:8b、透過 MCP 或 A2A 的雲端模型，或自動探索。所有寫入都經過 Action API。驗證器做三個檢查；DRC 的位置留好了，但是還沒有接。每一步寫進只能加、不能改的工作紀錄，可以完整重播。最後是三層學習。下面五個原則來自設計文件 docs/flywheel-design.md 第 2 節。");

  // =============================================================== 10. pipelines
  s = S("CONTENT", "系統");
  s.addText("5 條管線：資料怎麼流", { placeholder: "title" });
  const pipes = [
    ["操作", "動作 → 求解 → 檢查 → 計分 → 存成工作紀錄", "F1、F12", HEX.brand],
    ["顯式知識", "工作紀錄 → 算次數 → 重播驗證 → 過門檻才叫 AI 照做", "F2、F3、F4", HEX.m1],
    ["隱式預測", "新樣本夠 → 重訓預測器 → 考過才上線 → 排名給 AI 參考", "F5、F6", HEX.diff],
    ["權重", "通過檢查的例子 → 微調地端模型 → 和原版比 → 過門檻才啟用", "F7、F8", HEX.m2],
    ["兩區橋接", "實驗結果 → 工作紀錄；卡住的地方 → 開發區待辦", "F9、F10、F11", HEX.m0],
  ];
  for (let i = 0; i < 5; i++) {
    const y = 1.5 + i * 0.96;
    card(s, 0.6, y, 12.1, 0.8, { noShadow: true });
    num(s, i + 1, 0.8, y + 0.12, 0.56, pipes[i][3]);
    txt(s, pipes[i][0], 1.6, y, 1.9, 0.8, { fontSize: 22, bold: true, valign: "middle" });
    txt(s, pipes[i][1], 3.5, y, 7.4, 0.8, { fontSize: 18, valign: "middle" });
    txt(s, pipes[i][2], 11.0, y, 1.5, 0.8, { fontSize: 13, color: HEX.soft, valign: "middle", align: "right" });
  }
  txt(s, "右邊的 F 編號，對應設計文件的 13 個資料流。F13 是一致性檢查：飛輪會自動排進去跑。", 0.6, 6.4, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  s.addNotes("設計文件把資料流分成 F1 到 F13，我們合成 5 條管線。一，操作：任何人或 AI 的動作都走同一條路。二，顯式知識：工作紀錄結束後算次數，再把做法拿去重播，過門檻才叫 AI 照做。三，隱式預測：預測器重訓後要考試，考過才上線。四，權重：用通過檢查的例子微調地端模型，和原版比過才啟用。五，兩區橋接：實驗區的結果可以匯入成工作紀錄；卡住的地方變成開發區的待辦。另外，一致性檢查 F13 會確認：紀錄可以重播、考題沒有混進訓練、機密沒有外流。");

  // =============================================================== 11. flywheel
  pres.addSection({ title: "飛輪" });
  s = S("CONTENT", "飛輪");
  s.addText("資料飛輪：做、驗、學、用", { placeholder: "title" });
  s.addImage({ path: IMG("flywheel.gif"), x: 0.6, y: 1.4, w: 8.5, h: 4.78, altText: "資料飛輪動畫" });
  const tiers = [
    ["顯式層", "看得懂的做法。要重播驗證，過門檻才給 AI 照做。", HEX.m1],
    ["隱式層", "小模型，猜會不會成功。", HEX.diff],
    ["權重層", "用通過檢查的例子，微調地端模型。", HEX.m2],
  ];
  for (let i = 0; i < 3; i++) {
    const y = 1.45 + i * 1.62;
    card(s, 9.35, y, 3.35, 1.42, { line: tiers[i][2], lineW: 2 });
    txt(s, tiers[i][0], 9.6, y + 0.12, 2.9, 0.42, { fontSize: 20, bold: true, color: tiers[i][2] });
    txt(s, tiers[i][1], 9.6, y + 0.56, 2.8, 0.8, { fontSize: 16 });
  }
  txt(s, "每次決定「上線」或「不上線」，都會寫下原因。在網頁的「系統狀態」看得到。", 0.6, 6.4, 12.1, 0.4, { fontSize: 15, color: HEX.soft });
  s.addNotes(`這是資料飛輪：做、驗、學、用，一直轉。目標是越用越強。老實說，現在飛輪的每一段都接通了，但是還沒有證據說它已經變強。右邊是三層。顯式層的做法要過精確度門檻：至少 5 次、Wilson 下界 0.8。目前 ${FACTS.verified} 條通過。隱式層的預測器，新版要考過才上線。權重層用通過檢查的例子做 QLoRA 微調。${FACTS.finetune}`);

  // =============================================================== 12. KNS
  s = S("CONTENT", "飛輪");
  s.addText("為什麼要門檻：AI 會照著錯的做", { placeholder: "title" });
  const gray = HEX.gray;
  s.addChart(pres.charts.BAR, [{ name: "解題數（/100）", labels: ["沒有記憶", "記憶全對", "記憶全錯", "全錯＋標未驗證"], values: [38, 97, 4, 11] }], {
    x: 0.6, y: 1.4, w: 6.0, h: 3.4, barDir: "col", barGapWidthPct: 70,
    chartColors: [gray, gray, HEX.brand, gray], showValue: true, dataLabelPosition: "outEnd",
    valAxisMaxVal: 112, valAxisMinVal: 0, valAxisHidden: true, showTitle: true, title: "記憶錯，AI 就跟著錯（100 題解對幾題）",
    ...chartText, valGridLine: { style: "none" },
  });
  s.addChart(pres.charts.BAR, [{ name: "解題數（/100）", labels: ["沒有記憶", "通用提示", "只看次數", "加精確度門檻"], values: [16, 53, 41, 84] }], {
    x: 6.75, y: 1.4, w: 6.0, h: 3.4, barDir: "col", barGapWidthPct: 70,
    chartColors: [gray, gray, gray, HEX.brand], showValue: true, dataLabelPosition: "outEnd",
    valAxisMaxVal: 112, valAxisMinVal: 0, valAxisHidden: true, showTitle: true, title: "有門檻，才挑得出對的記憶（較難的題目）",
    ...chartText, valGridLine: { style: "none" },
  });
  const finds = [["1", "寫清楚「做哪個動作」的經驗才有用。抽象的心得沒幫助。"],
                 ["2", "標「未驗證，先檢查」擋不住。AI 多看一眼，還是照做。"],
                 ["3", "只看「一起出現過幾次」不夠。要重播，看真的對幾次。"]];
  for (let i = 0; i < 3; i++) {
    const y = 4.95 + i * 0.5;
    num(s, finds[i][0], 0.6, y, 0.4);
    txt(s, finds[i][1], 1.15, y, 11.5, 0.42, { fontSize: 17, valign: "middle" });
  }
  txt(s, "這是西洋棋的結果，不是排版的結果。來源：KNS 專案 README，qwen3:8b，三個 seed 的範圍是 41–48 → 80–84。", 0.6, 6.5, 12.1, 0.32, { fontSize: 13, color: HEX.soft });
  s.addNotes("精確度門檻來自我們另一個研究 KNS，題目是西洋棋的一步將死，不是排版。左圖：記憶全對時解對 97 題，全錯時只解對 4 題，比沒有記憶的 38 題還差。標上「未驗證，先檢查」也只回到 11 題。右圖是較難的題目：只看次數的記憶解對 41 題，加上精確度門檻解對 84 題。三個 seed 的範圍是 41 到 48，和 80 到 84。所以平台規定：做法要過精確度門檻，才會叫 AI 照做。還沒過的心得，最多附兩條，而且標明「未驗證」。這個門檻在排版上有沒有一樣的效果，我們還在量，後面會講。");

  // =============================================================== 13. results
  pres.addSection({ title: "成果" });
  s = S("CONTENT", "成果");
  s.addText("成果：已經累積的東西", { placeholder: "title" });
  const tiles = [[FACTS.episodes, "筆工作紀錄"], [FACTS.solves, "次求解"], [FACTS.solved, "次有解"], [FACTS.passed, "次檢查全部通過"]];
  for (let i = 0; i < 4; i++) {
    const x = 0.6 + i * 3.083;
    card(s, x, 1.45, 2.85, 1.6);
    txt(s, tiles[i][0].toLocaleString("en-US"), x + 0.25, 1.5, 2.4, 0.95, { fontSize: 46, bold: true, color: i === 3 ? HEX.ok : HEX.brand });
    txt(s, tiles[i][1], x + 0.25, 2.45, 2.5, 0.45, { fontSize: 17, color: HEX.soft });
  }
  s.addChart(pres.charts.BAR, [{ name: "工作紀錄", labels: FACTS.operators.map((o) => o[0]), values: FACTS.operators.map((o) => o[1]) }], {
    x: 0.6, y: 3.25, w: 6.4, h: 3.25, barDir: "bar", barGapWidthPct: 45, chartColors: [HEX.brand],
    showValue: true, dataLabelPosition: "outEnd", catAxisOrientation: "maxMin", valAxisHidden: true,
    showTitle: true, title: "誰做的（工作紀錄筆數）", ...chartText, valGridLine: { style: "none" },
  });
  card(s, 7.3, 3.3, 5.4, 3.2, { noShadow: true });
  txt(s, "丟丟看：5 個電路檔都通過", 7.55, 3.42, 5.0, 0.5, { fontSize: 20, bold: true });
  const tr = [["INV_X1", "2", "1021"], ["NAND2_X1", "4", "3040"], ["AOI21_X1", "6", "5067"], ["AO21_X1（新）", "8", "7086"], ["MUX2_X1", "12", "11235"]];
  const rows = [[{ text: "cell", options: { bold: true } }, { text: "電晶體", options: { bold: true } }, { text: "分數", options: { bold: true } }, { text: "三個檢查", options: { bold: true } }],
    ...tr.map((r) => [r[0], r[1], r[2], { text: "✓✓✓", options: { color: HEX.ok, bold: true } }])];
  s.addTable(rows, { x: 7.55, y: 3.95, w: 4.9, colW: [1.8, 0.95, 1.0, 1.15], fontFace: FONT, fontSize: 14, color: HEX.text,
    border: { type: "solid", color: HEX.lineSoft, pt: 0.75 }, rowH: 0.4, fill: { color: HEX.card } });
  txt(s, `${FACTS.processes} 種製程、${FACTS.cells} 種 cell。來源：平台資料庫，${FACTS.counted}。丟丟看：12-25 實測，FinFET_4T_SH。`, 0.6, 6.6, 12.1, 0.32, { fontSize: 13, color: HEX.soft });
  s.addNotes(FACTS.resultsNote);

  // =============================================================== 14. gates
  s = S("CONTENT", "成果");
  s.addText(GATES.title, { placeholder: "title" });
  s.addChart(pres.charts.BAR, [{ name: "次數", labels: GATES.probe.labels, values: GATES.probe.values }], {
    x: 0.6, y: 1.45, w: 6.0, h: 3.5, barDir: "col", barGapWidthPct: 70, chartColors: GATES.probe.colors,
    showValue: true, dataLabelPosition: "outEnd", valAxisHidden: true, valAxisMinVal: 0,
    valAxisMaxVal: Math.ceil(Math.max(...GATES.probe.values) * 1.15),
    showTitle: true, title: GATES.probe.title, ...chartText, valGridLine: { style: "none" },
  });
  card(s, 0.6, 5.15, 6.0, 1.5, { fill: HEX.infoTint, line: HEX.info, noShadow: true });
  txt(s, GATES.probe.text, 0.85, 5.22, 5.55, 1.36, { fontSize: 17, valign: "middle" });
  for (let i = 0; i < 3; i++) {
    const y = 1.45 + i * 1.78;
    card(s, 6.9, y, 5.8, 1.6, { noShadow: true });
    await icon(s, GATES.rows[i][0], 7.15, y + 0.25, 0.65, [HEX.info, HEX.m2, HEX.warn][i]);
    txt(s, GATES.rows[i][1], 8.0, y + 0.18, 4.5, 0.42, { fontSize: 19, bold: true });
    txt(s, GATES.rows[i][2], 8.0, y + 0.64, 4.5, 0.9, { fontSize: 16, color: HEX.soft });
  }
  s.addNotes(GATES.notes);

  // =============================================================== 15. experiment 1
  s = S("CONTENT", "成果");
  s.addText("實驗 1：還不能下結論", { placeholder: "title" });
  s.addChart(pres.charts.BAR, [{ name: "成功題數", labels: ["沒有知識", "有知識（第 1 組）", "有知識（第 2 組）"], values: [11, 13, 11] }], {
    x: 0.6, y: 1.45, w: 6.0, h: 4.6, barDir: "col", barGapWidthPct: 70, chartColors: [gray, HEX.m1, HEX.m1],
    showValue: true, dataLabelPosition: "outEnd", valAxisMinVal: 0, valAxisMaxVal: 15, valAxisHidden: true,
    showTitle: true, title: "13 題裡，通過三個檢查的題數", ...chartText, valGridLine: { style: "none" },
  });
  const ex = [["help", "想知道什麼？", "給地端 AI 知識，它會不會做得更好？", HEX.info],
              ["eye", "看到什麼？", "第 1 組多對 2 題。但是兩組拿到的知識是一樣的，也差 2 題。", HEX.warn],
              ["alert", "所以呢？", "差 2 題，運氣就做得到。還不能說知識有用。", HEX.bad],
              ["refresh", "下一步", "改設計，讓兩組真的不一樣。再重跑，而且多跑幾次。", HEX.ok]];
  for (let i = 0; i < 4; i++) {
    const y = 1.5 + i * 1.18;
    await icon(s, ex[i][0], 6.95, y + 0.05, 0.62, ex[i][3]);
    txt(s, ex[i][1], 7.75, y, 4.9, 0.42, { fontSize: 19, bold: true });
    txt(s, ex[i][2], 7.75, y + 0.42, 4.7, 0.72, { fontSize: 16, color: HEX.soft });
  }
  txt(s, "12-25 晚上跑的。29 題，其中 13 題有參考解。地端 qwen3:8b，每組各跑 1 次。來源：docs/experiments/exp1-report.md。", 0.6, 6.5, 12.1, 0.32, { fontSize: 13, color: HEX.soft });
  s.addNotes("這是我們自己的第一個實驗，照實報。問題是：給地端 AI 知識，會不會做得更好？29 題，其中 13 題有參考解可以比。沒有知識：13 題對 11 題。有知識的有兩組：13 題和 11 題。原本第 1 組要用門檻、第 2 組不用門檻。跑完檢查資料才發現，兩組的知識庫其實一模一樣，所以這次沒有比到門檻。這也告訴我們：完全一樣的條件，跑兩次就會差 2 題。所以第 1 組多對的 2 題，可能只是運氣。有門檻和沒門檻的比較，要先改設計，再重跑。這也是我們做門檻的理由：先懷疑自己的數字。");

  // =============================================================== 16. on-prem
  s = S("CONTENT", "成果");
  s.addText("地端優先：客戶設計不出門", { placeholder: "title" });
  card(s, 0.6, 1.5, 5.9, 3.7, { fill: HEX.okTint, line: HEX.ok });
  await icon(s, "lock", 0.9, 1.8, 0.75, HEX.ok);
  txt(s, "本機：看得到", 1.85, 1.88, 4.4, 0.6, { fontSize: 24, bold: true, color: HEX.ok });
  const local = ["人", "地端 AI（Ollama 上的 qwen3:8b）", "資料庫和檔案，都在本機硬碟", "微調也在本機的顯示卡上跑"];
  txt(s, local.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 3 } })), 0.95, 2.8, 5.3, 2.3, { fontSize: 19, paraSpaceAfter: 10 });
  card(s, 6.8, 1.5, 5.9, 3.7, { fill: HEX.card });
  await icon(s, "x", 7.1, 1.8, 0.75, HEX.bad);
  txt(s, "外面：看不到", 8.05, 1.88, 4.4, 0.6, { fontSize: 24, bold: true, color: HEX.bad });
  const cloud = ["雲端 AI（經 MCP）", "別的 agent（經 A2A，預設）", "匯出的訓練資料", "被擋時會說明原因（403 或 rejected）"];
  txt(s, cloud.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < 3 } })), 7.15, 2.8, 5.3, 2.3, { fontSize: 19, paraSpaceAfter: 10 });
  card(s, 0.6, 5.5, 12.1, 1.15, { fill: HEX.card, noShadow: true });
  txt(s, [{ text: "上傳時，預設就勾「客戶設計」。", options: { bold: true, breakLine: true } },
          { text: "不只入口會查。開始工作、執行動作、讀狀態、查詢、讀對話、匯出，都會查。" }],
      0.9, 5.6, 11.5, 0.95, { fontSize: 17, valign: "middle" });
  s.addNotes(`公司很在意的一點：客戶設計不能上雲。平台的規則是，標成客戶設計的電路只在本機用。地端的 qwen3:8b 可以用；雲端模型、A2A 呼叫者、匯出檔都拿不到。檢查不是只在入口，每個出口都查。${FACTS.date} 實測：A2A 送一份系統裡已經標成客戶設計的電路，工作直接被拒絕。限制要講清楚：系統是比對檔案內容，內容要一模一樣才認得出來。`);

  // =============================================================== 17. tech stack
  s = S("CONTENT", "成果");
  s.addText("用到的技術", { placeholder: "title" });
  const stack = [
    ["chip", "求解", "OR-Tools CP-SAT（UCSD SMTCellUCSD 2.0 引擎）"], ["code", "後端", "Python 3.11、FastAPI、Pydantic"],
    ["list", "資料", "SQLite（只能加的事件表）、FTS5 全文檢索"], ["grid", "前端", "React 19、Vite、Tailwind CSS 4、TanStack Query"],
    ["robot", "AI", "Ollama qwen3:8b（地端）、QLoRA 微調"], ["chart", "預測器", "scikit-learn 梯度提升樹"],
    ["plug", "協定", "MCP、A2A、AG-UI、REST"], ["flask", "兩區", "opencode 沙盒、批次 worker"],
  ];
  for (let i = 0; i < 8; i++) {
    const col = i % 2, row = Math.floor(i / 2);
    const x = 0.6 + col * 6.15, y = 1.5 + row * 1.24;
    card(s, x, y, 5.95, 1.06, { noShadow: true });
    await icon(s, stack[i][0], x + 0.22, y + 0.2, 0.66, [HEX.brand, HEX.m1, HEX.diff, HEX.m2][row]);
    txt(s, stack[i][1], x + 1.1, y, 1.2, 1.06, { fontSize: 20, bold: true, valign: "middle" });
    txt(s, stack[i][2], x + 2.25, y, 3.45, 1.06, { fontSize: 16, valign: "middle", color: HEX.soft });
  }
  txt(s, "求解、檢查、地端 AI、微調，都在本機跑。", 0.6, 6.5, 12.1, 0.38, { fontSize: 16, color: HEX.soft });
  s.addNotes("技術組合。求解是 OR-Tools 的 CP-SAT，引擎是 UCSD 的 SMTCellUCSD 2.0，這部分不是我們發明的。我們做的是外面這一圈：入口、檢查、紀錄、學習、介面。後端是 Python 3.11 加 FastAPI，資料用 SQLite。前端是 React 19、Vite、Tailwind。AI 是地端 Ollama 的 qwen3:8b，微調用 QLoRA。預測器用 scikit-learn。給 agent 的協定有 MCP、A2A、AG-UI。開發區要另外裝 opencode，這台電腦沒有裝，所以這次不示範。");

  // =============================================================== 18. benefits
  pres.addSection({ title: "收尾" });
  s = S("CONTENT", "收尾");
  s.addText("好處：以前和現在", { placeholder: "title" });
  const ben = [
    ["誰能用", "會用命令列、會改設定檔的人", "會上傳檔案的人"],
    ["結果可信嗎", "自己看圖", "三個自動檢查，每一步留紀錄"],
    ["經驗", "在某人腦袋裡", "有證據的知識條目，可以查"],
    ["AI", "會照著錯的記憶做", "沒過門檻的做法，不叫 AI 照做"],
    ["客戶設計", "靠人記得", "每個出口自動檢查"],
    ["接別的系統", "只有命令列和桌面程式", "MCP、A2A、AG-UI、REST"],
  ];
  txt(s, "以前", 3.3, 1.4, 4.2, 0.45, { fontSize: 20, bold: true, color: HEX.soft });
  txt(s, "現在", 7.9, 1.4, 4.6, 0.45, { fontSize: 20, bold: true, color: HEX.ok });
  for (let i = 0; i < ben.length; i++) {
    const y = 1.95 + i * 0.8;
    card(s, 0.6, y, 12.1, 0.68, { noShadow: true, fill: i % 2 ? HEX.paper : HEX.card, line: HEX.lineSoft });
    txt(s, ben[i][0], 0.85, y, 2.3, 0.68, { fontSize: 18, bold: true, valign: "middle" });
    txt(s, ben[i][1], 3.3, y, 4.1, 0.68, { fontSize: 17, valign: "middle", color: HEX.soft });
    await icon(s, "right", 7.35, y + 0.17, 0.34, HEX.gray);
    txt(s, ben[i][2], 7.9, y, 4.7, 0.68, { fontSize: 17, valign: "middle", bold: true, color: HEX.ok });
  }
  s.addNotes("好處用以前和現在比。以前要會用命令列、會改設定檔，現在會上傳檔案就能用。以前結果要自己看圖，現在有三個自動檢查，每一步都留紀錄。經驗以前在某人腦袋裡，現在變成有證據的知識條目，可以查。沒過門檻的做法，不會叫 AI 照做。客戶設計，每個出口自動檢查。要接別的系統，有 MCP、A2A、AG-UI、REST。我們還沒有量過「省下多少時間」，所以這裡不寫數字。");

  // =============================================================== 19. roadmap
  s = S("CONTENT", "收尾");
  s.addText("接下來", { placeholder: "title" });
  const road = [
    ["剛做完", "12-25 到 12-26", ROAD.done, HEX.brand],
    ["下一步", "補上缺口", ["重跑實驗 1，兩組分清楚", "接 DRC", "輸出 GDS、LEF"], HEX.info],
    ["之後", "擴大", ["用更強的模型當老師，教難的 cell", "更多製程、更多 cell", "強化學習：等實驗有結論再做"], HEX.ok],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.125;
    s.addShape(pres.shapes.OVAL, { x: x + 0.1, y: 1.62, w: 0.36, h: 0.36, fill: { color: road[i][3] }, line: { color: road[i][3] } });
    if (i < 2) s.addShape(pres.shapes.LINE, { x: x + 2.0, y: 1.8, w: 2.05, h: 0, line: { color: HEX.line, width: 2 } });
    txt(s, road[i][0], x + 0.6, 1.55, 1.4, 0.5, { fontSize: 20, bold: true, color: road[i][3] });
    card(s, x, 2.25, 3.85, 3.7);
    txt(s, road[i][1], x + 0.3, 2.45, 3.3, 0.5, { fontSize: 24, bold: true });
    txt(s, road[i][2].map((t, j) => ({ text: t, options: { bullet: { indent: 16 }, breakLine: j < road[i][2].length - 1 } })),
        x + 0.3, 3.15, 3.35, 3.0, { fontSize: 18, paraSpaceAfter: 12 });
  }
  txt(s, "來源：夜間工作的摘要（12-25 19:05 到 12-26 04:29）、docs/status-20261225.md 第 5 節。", 0.6, 6.5, 12.1, 0.35, { fontSize: 13, color: HEX.soft });
  s.addNotes(ROAD.notes);

  // =============================================================== 20. closing
  s = S("TITLE_DARK", "收尾");
  s.addText("丟一個檔案，試試看", { placeholder: "title" });
  s.addText([{ text: ".\\scripts\\start.ps1 -Install", options: { breakLine: true, fontFace: "Consolas" } },
             { text: "再把 examples/try-me/ 裡的檔案，丟進第 1 站", options: { fontSize: 20, color: "C3C0B7" } }], { placeholder: "body" });
  txt(s, "安裝看 README.md　·　設計看 docs/flywheel-design.md　·　接 agent 看 docs/agent-protocols.md", 0.8, 6.5, 11.7, 0.4, { fontSize: 15, color: "A4A197" });
  s.addNotes("最後，歡迎大家自己試。一行指令安裝，再把 examples/try-me 的檔案丟進第 1 站。三句話帶走：電路檔進去，版面圖出來；檢查過才算；經驗要有證據才給 AI。謝謝大家，歡迎問問題。");

  // =============================================================== 21-23. backup
  pres.addSection({ title: "備用" });
  for (const [title, file, note] of [
    ["備用：Demo 錄影，6 站走一遍", "demo.gif", "Demo 跑不動時用這一張。這是真的操作一次錄下來的畫面，每站停 3 到 5 秒，約半分鐘一輪，會自動重播。等待求解的時間剪掉了，畫面上寫著真正花了幾秒。照著上面的黑色字條念就可以。"],
    ["備用：Demo 錄影，AI 幫我做", "demo-ai.gif", "「AI 幫我做」的錄影：地端 qwen3:8b 排 NAND2_X1。上面的字條寫著第幾秒。AI 每一步都用白話寫出來。過程中隨時可以按「停下來」，已經通過檢查的版面會留著。"],
  ]) {
    s = S("CONTENT", "備用");
    if (file === "demo.gif" && count !== BACKUP) throw new Error(`BACKUP should be ${count}`);
    s.addText(title, { placeholder: "title" });
    if (fs.existsSync(IMG(file))) s.addImage({ path: IMG(file), x: 1.55, y: 1.25, w: 10.0, h: 5.625, altText: title, objectName: "demo-recording" });
    else placeholderShot(s, 1.55, 1.25, 10.0, 5.625, file);
    s.addNotes(note);
  }

  s = S("CONTENT", "備用");
  s.addText("備用：三個區怎麼分工", { placeholder: "title" });
  const zones = [
    ["code", "開發區", "寫新規則", ["在沙盒裡用 opencode", "用自然語言寫規則積木", "小測試過了，才匯出"], HEX.m0],
    ["flask", "實驗區", "一次跑很多顆", ["新規則配一批 cell", "批次求解，比較數字", "結果可以匯入平台"], HEX.m1],
    ["pulse", "平台", "Action API", ["6 個站給人用", "MCP、A2A、AG-UI", "檢查、記錄、學習"], HEX.brand],
  ];
  for (let i = 0; i < 3; i++) {
    const x = 0.6 + i * 4.175;
    card(s, x, 1.6, 3.75, 3.7);
    await icon(s, zones[i][0], x + 0.35, 1.9, 0.8, zones[i][4]);
    txt(s, zones[i][1], x + 1.35, 1.88, 2.2, 0.5, { fontSize: 26, bold: true });
    txt(s, zones[i][2], x + 1.35, 2.42, 2.2, 0.4, { fontSize: 15, color: HEX.soft });
    txt(s, zones[i][3].map((t, j) => ({ text: t, options: { bullet: { indent: 16 }, breakLine: j < 2 } })),
        x + 0.35, 3.15, 3.2, 2.0, { fontSize: 18, paraSpaceAfter: 10 });
    if (i < 2) arrow(s, x + 3.79, 3.45, x + 4.14, 3.45);
  }
  card(s, 0.6, 5.65, 12.1, 0.95, { fill: HEX.warnTint, line: HEX.warn, noShadow: true });
  txt(s, [{ text: "回頭：", options: { bold: true, color: HEX.warn } },
          { text: "卡住的 cell、被放寬的規則，會自動變成開發區的待辦。" }],
      0.9, 5.8, 11.5, 0.65, { fontSize: 18, valign: "middle" });
  s.addNotes("有人問開發區和實驗區時用這一張。原本的兩個區都保留。開發區是 opencode 沙盒，用自然語言寫新的規則積木，小測試過了才匯出。實驗區把新規則配一批 cell，批次求解。結果可以匯入平台，變成工作紀錄。反過來，卡住的地方會變成開發區的待辦。老實說：開發區要另外裝 opencode，這台電腦沒有裝；實驗區的匯入功能做好也測過了，但正式資料庫裡還沒有匯入過的紀錄。");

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

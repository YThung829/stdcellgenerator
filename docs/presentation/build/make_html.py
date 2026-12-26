"""Build docs/presentation/architecture.html and flywheel.html.

Both are self-contained (inline SVG + SMIL, fonts embedded as base64).
Every animation runs on one 12-second clock, so capture_frames.js can pause the
SVG and seek frame by frame (svg.setCurrentTime) for a deterministic GIF.

    python docs/presentation/build/make_html.py
"""
from __future__ import annotations

import base64
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
REPO = OUT.parent.parent
T = 12.0  # loop length, seconds

# Palette: the guided UI's tokens (apps/web/src/index.css).
PAPER, CARD, LINE, LINE_SOFT = "#faf6ee", "#fffdf9", "#d9cfbd", "#ebe3d4"
TEXT, SOFT = "#2f2b26", "#55504a"
BRAND, BRAND_DARK, BRAND_TINT = "#9a3f22", "#7b311a", "#f6e4d9"
OK, OK_TINT, BAD, BAD_TINT = "#23603a", "#e0efe3", "#a1271c", "#f8e0dc"
WARN, WARN_TINT, INFO, INFO_TINT = "#774d00", "#f7ead0", "#1c5a80", "#e0ecf4"
M1, M2, DIFF, M0 = "#2a8bb0", "#b2467e", "#3f8758", "#b27716"
WIRE = "#8b857a"  # arrows: dark enough for a projector (3.4:1 on the paper colour)


def font_face() -> str:
    d = REPO / "apps/web/node_modules/@fontsource/atkinson-hyperlegible/files"
    css = []
    for w in (400, 700):
        f = d / f"atkinson-hyperlegible-latin-{w}-normal.woff2"
        if f.is_file():
            b64 = base64.b64encode(f.read_bytes()).decode()
            css.append(f"@font-face{{font-family:'Atkinson Hyperlegible';font-weight:{w};"
                       f"src:url(data:font/woff2;base64,{b64}) format('woff2');}}")
    return "\n".join(css)


def k(*ts: float) -> str:
    """keyTimes from seconds, clamped and made strictly increasing."""
    out, last = [], -1.0
    for t in ts:
        f = min(max(t / T, 0.0), 1.0)
        if f <= last:
            f = min(last + 0.0005, 1.0)
        out.append(f)
        last = f
    out[0], out[-1] = 0.0, 1.0
    return ";".join(f"{x:.4f}" for x in out)


def fade(t0: float, t1: float, f: float = 0.35) -> str:
    """Opacity 0 -> 1 at t0, back to 0 at t1."""
    return (f'<animate attributeName="opacity" dur="{T}s" repeatCount="indefinite" '
            f'values="0;0;1;1;0;0" keyTimes="{k(0, t0 - f, t0, t1, t1 + f, T)}"/>')


def appear(t0: float, t_end: float = T - 0.4, f: float = 0.3) -> str:
    return fade(t0, t_end, f)


def dot(path: str, t0: float, t1: float, color: str, r: float = 9) -> str:
    return (f'<circle r="{r}" fill="{color}" stroke="{CARD}" stroke-width="3" opacity="0">'
            f'<animateMotion dur="{T}s" repeatCount="indefinite" path="{path}" calcMode="linear" '
            f'keyPoints="0;0;1;1" keyTimes="{k(0, t0, t1, T)}"/>'
            f'<animate attributeName="opacity" dur="{T}s" repeatCount="indefinite" '
            f'values="0;0;1;1;0;0" keyTimes="{k(0, t0 - 0.15, t0, t1, t1 + 0.25, T)}"/></circle>')


def glow(x, y, w, h, t0, t1, color=BRAND, rx=18) -> str:
    return (f'<rect x="{x - 5}" y="{y - 5}" width="{w + 10}" height="{h + 10}" rx="{rx + 4}" fill="none" '
            f'stroke="{color}" stroke-width="4" opacity="0">{fade(t0, t1)}</rect>')


def box(x, y, w, h, title, sub, *, fill=CARD, stroke=LINE, tcolor=TEXT, scolor=SOFT, rx=18,
        tsize=30, ssize=17, ty=None) -> str:
    ty = ty if ty is not None else y + 44
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="2"/>'
            f'<text x="{x + 22}" y="{ty}" font-size="{tsize}" font-weight="700" fill="{tcolor}">{title}</text>'
            f'<text x="{x + 22}" y="{ty + 30}" font-size="{ssize}" fill="{scolor}">{sub}</text>')


def arrow_path(d: str, color=WIRE, dash=False, width=4) -> str:
    da = ' stroke-dasharray="10 9"' if dash else ""
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" '
            f'stroke-linejoin="round"{da} marker-end="url(#ah)"/>')


def caption(n: str, text: str, en: str, t0: float, t1: float) -> str:
    if t0 <= 0:  # shown from the first frame (a still of the page, or a GIF thumbnail, reads as step 1)
        anim = (f'<animate attributeName="opacity" dur="{T}s" repeatCount="indefinite" '
                f'values="1;1;0;0" keyTimes="{k(0, t1, t1 + 0.2, T)}"/>')
    else:
        anim = fade(t0, t1, 0.2)
    return (f'<g opacity="{1 if t0 <= 0 else 0}">{anim}'
            f'<circle cx="70" cy="686" r="22" fill="{BRAND}"/>'
            f'<text x="70" y="694" text-anchor="middle" font-size="24" font-weight="700" fill="#fff">{n}</text>'
            f'<text x="106" y="684" font-size="26" font-weight="700" fill="{TEXT}">{text}</text>'
            f'<text x="106" y="708" font-size="16" fill="{SOFT}">{en}</text></g>')


def page(title: str, svg: str, note: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
{font_face()}
:root {{ color-scheme: light; }}
html, body {{ margin: 0; background: {PAPER}; color: {TEXT}; }}
body {{ font-family: 'Atkinson Hyperlegible', 'Noto Sans TC', 'Microsoft JhengHei', 'PingFang TC', sans-serif;
  display: flex; flex-direction: column; align-items: center; min-height: 100vh; }}
.stage {{ width: min(100vw, 1280px); }}
svg {{ display: block; width: 100%; height: auto; font-family: inherit; }}
.bar {{ display: flex; gap: 12px; align-items: center; padding: 10px 16px 18px; font-size: 18px; color: {SOFT}; }}
button {{ font: inherit; font-size: 18px; padding: 8px 18px; border-radius: 10px; border: 2px solid {BRAND};
  background: {BRAND}; color: #fff; cursor: pointer; }}
button.secondary {{ background: {CARD}; color: {BRAND}; }}
body.capture .bar {{ display: none; }}
</style>
</head>
<body>
<div class="stage">
{svg}
<div class="bar">
  <button id="toggle" type="button">暫停</button>
  <button id="restart" class="secondary" type="button">從頭播放</button>
  <span>{note}</span>
</div>
</div>
<script>
const svg = document.querySelector('svg');
const btn = document.getElementById('toggle');
function setPaused(p) {{ p ? svg.pauseAnimations() : svg.unpauseAnimations(); btn.textContent = p ? '播放' : '暫停'; }}
btn.onclick = () => setPaused(!svg.animationsPaused());
document.getElementById('restart').onclick = () => {{ svg.setCurrentTime(0); setPaused(false); }};
// Calm by default: honour "reduce motion" by holding a fully drawn frame.
if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {{ svg.setCurrentTime({T - 1.2}); setPaused(true); }}
</script>
</body>
</html>
"""


DEFS = f"""<defs>
<marker id="ah" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
<path d="M0,0 L10,5 L0,10 z" fill="{WIRE}"/></marker>
<marker id="ahb" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
<path d="M0,0 L10,5 L0,10 z" fill="{BRAND}"/></marker>
<filter id="sh" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="3" stdDeviation="5"
 flood-color="#5a4a35" flood-opacity="0.12"/></filter>
</defs>"""


# ---------------------------------------------------------------- architecture
def architecture() -> str:
    s = [f'<svg viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg" role="img" '
         f'aria-label="CellGen 平台架構：開發區、實驗區經 Action API 求解與檢查，記成工作紀錄，'
         f'再由顯式、隱式、權重三層學習，回到操作者">', DEFS,
         f'<rect width="1280" height="720" fill="{PAPER}"/>',
         f'<text x="40" y="62" font-size="36" font-weight="700" fill="{TEXT}">平台架構</text>',
         f'<text x="40" y="94" font-size="18" fill="{SOFT}">Architecture · 一條路進，三層學</text>']

    # --- static arrows (drawn under boxes)
    P_DEV_EXP = "M 580 135 L 630 135"
    P_EXP_API = "M 760 190 L 760 240 L 440 240 L 440 288"
    P_OP_API = "M 250 370 L 310 370"
    P_API_VER = "M 560 370 L 620 370"
    P_VER_EP = "M 880 370 L 940 370"
    P_EP_EXP = "M 1080 440 L 1080 490 L 470 490 L 470 518"
    P_EP_IMP = "M 1080 440 L 1080 490 L 770 490 L 770 518"
    P_EP_W = "M 1080 440 L 1080 518"
    P_BACK = "M 330 590 L 145 590 L 145 482"
    P_GAP = "M 1100 298 L 1100 46 L 460 46 L 460 74"
    for d in (P_DEV_EXP, P_EXP_API, P_OP_API, P_API_VER, P_VER_EP):
        s.append(arrow_path(d))
    s.append(arrow_path("M 1080 440 L 1080 490 L 470 490 L 470 518"))
    s.append(arrow_path("M 770 490 L 770 518"))
    s.append(arrow_path("M 1080 490 L 1080 518"))
    s.append(arrow_path(P_BACK, color=BRAND, width=5).replace('url(#ah)', 'url(#ahb)'))
    s.append(arrow_path(P_GAP, dash=True, width=3))
    s.append(f'<text x="780" y="34" font-size="18" fill="{SOFT}" text-anchor="middle">'
             f'卡住的 cell → 變成開發區的待辦</text>')
    s.append(f'<text x="162" y="528" font-size="17" fill="{BRAND}" font-weight="700">下一次的提示、</text>'
             f'<text x="162" y="552" font-size="17" fill="{BRAND}" font-weight="700">排名、模型</text>')

    # --- boxes
    s.append(f'<g filter="url(#sh)">')
    s.append(box(340, 80, 240, 110, "開發區", "Dev zone · 寫新規則"))
    s.append(box(640, 80, 240, 110, "實驗區", "Experiment · 批次求解"))
    # operators
    s.append(f'<rect x="30" y="270" width="220" height="200" rx="18" fill="{CARD}" stroke="{LINE}" stroke-width="2"/>')
    s.append(f'<text x="52" y="310" font-size="30" font-weight="700" fill="{TEXT}">操作者</text>')
    s.append(f'<text x="52" y="336" font-size="16" fill="{SOFT}">Operators</text>')
    for i, (lab, col) in enumerate([("人", BRAND), ("地端 AI", OK), ("雲端 AI、agent", INFO), ("自動探索", M0)]):
        y = 368 + i * 26
        s.append(f'<circle cx="60" cy="{y - 6}" r="7" fill="{col}"/>'
                 f'<text x="76" y="{y}" font-size="18" fill="{TEXT}">{lab}</text>')
    # Action API (the one door)
    s.append(f'<rect x="320" y="300" width="240" height="140" rx="18" fill="{BRAND}" stroke="{BRAND_DARK}" stroke-width="2"/>')
    s.append(f'<text x="344" y="350" font-size="32" font-weight="700" fill="#fff">Action API</text>')
    s.append(f'<text x="344" y="382" font-size="18" fill="#fbe9df">唯一的入口</text>')
    s.append(f'<text x="344" y="408" font-size="17" fill="#fbe9df">網頁、MCP、A2A、AG-UI</text>')
    # Verify
    s.append(f'<rect x="630" y="300" width="250" height="140" rx="18" fill="{CARD}" stroke="{LINE}" stroke-width="2"/>')
    s.append(f'<text x="652" y="340" font-size="30" font-weight="700" fill="{TEXT}">求解＋檢查</text>')
    s.append(f'<text x="652" y="364" font-size="16" fill="{SOFT}">Solve · three checks</text>')
    for i, (lab, x, w) in enumerate([("求解", 640, 62), ("結構", 708, 62), ("邏輯 LVS", 776, 96)]):
        s.append(f'<rect x="{x}" y="380" width="{w}" height="40" rx="10" fill="{PAPER}" stroke="{LINE_SOFT}"/>')
        s.append(f'<text x="{x + w / 2}" y="406" font-size="16" text-anchor="middle" fill="{SOFT}">{lab}</text>')
        tick_t = 3.0 + i * 0.45
        s.append(f'<g opacity="0">{appear(tick_t, 11.4)}'
                 f'<rect x="{x}" y="380" width="{w}" height="40" rx="10" fill="{OK_TINT}" stroke="{OK}" stroke-width="2"/>'
                 f'<text x="{x + w / 2}" y="406" font-size="16" text-anchor="middle" fill="{OK}" '
                 f'font-weight="700">✓{lab}</text></g>')
    # Episode
    s.append(box(950, 300, 270, 140, "工作紀錄", "Episode · 可重播", ty=344))
    s.append(f'<text x="972" y="410" font-size="18" fill="{SOFT}">每一步都寫進去，不能改</text>')
    # three tiers
    tiers = [(330, "顯式層", "知識條目，要過門檻", "Explicit · lessons", M1),
             (630, "隱式層", "預測器：猜會不會成功", "Implicit · predictor", DIFF),
             (930, "權重層", "QLoRA 微調地端模型", "Weights · fine-tune", M2)]
    for x, t, d, en, col in tiers:
        s.append(f'<rect x="{x}" y="528" width="{280 if x < 930 else 290}" height="110" rx="18" fill="{CARD}" '
                 f'stroke="{col}" stroke-width="3"/>')
        s.append(f'<circle cx="{x + 34}" cy="566" r="14" fill="{col}"/>')
        s.append(f'<text x="{x + 58}" y="576" font-size="28" font-weight="700" fill="{TEXT}">{t}</text>')
        s.append(f'<text x="{x + 22}" y="604" font-size="18" fill="{TEXT}">{d}</text>')
        s.append(f'<text x="{x + 22}" y="626" font-size="16" fill="{SOFT}">{en}</text>')
    s.append('</g>')

    # --- glows (box lights up when data arrives)
    s += [glow(340, 80, 240, 110, 0.2, 1.4), glow(640, 80, 240, 110, 0.9, 2.0),
          glow(30, 270, 220, 200, 0.0, 1.2),
          glow(320, 300, 240, 140, 1.6, 2.6, color=BRAND_DARK),
          glow(630, 300, 250, 140, 2.6, 4.6, color=OK),
          glow(950, 300, 270, 140, 5.0, 6.2),
          glow(330, 528, 280, 110, 7.0, 8.8, color=M1), glow(630, 528, 280, 110, 7.0, 8.8, color=DIFF),
          glow(930, 528, 290, 110, 6.6, 8.8, color=M2),
          glow(30, 270, 220, 200, 10.6, 11.6, color=BRAND)]
    # gate badge on the explicit tier
    s.append(f'<g opacity="0">{appear(7.6, 11.4)}<rect x="478" y="538" width="120" height="30" rx="15" fill="{OK_TINT}" '
             f'stroke="{OK}"/><text x="538" y="559" font-size="15" text-anchor="middle" fill="{OK}" '
             f'font-weight="700">✓ 過門檻才用</text></g>')

    # --- moving data
    s += [dot(P_DEV_EXP, 0.2, 0.9, M0), dot(P_EXP_API, 0.9, 1.7, M0),
          dot(P_OP_API, 0.7, 1.7, BRAND),
          dot(P_API_VER, 1.9, 2.6, BRAND),
          dot(P_VER_EP, 4.4, 5.0, OK),
          dot(P_EP_EXP, 6.0, 7.2, M1), dot(P_EP_IMP, 6.0, 7.1, DIFF), dot(P_EP_W, 6.0, 6.7, M2),
          dot(P_BACK, 9.2, 10.8, BRAND, r=11),
          dot(P_GAP, 9.0, 11.2, SOFT, r=7)]

    # --- step captions
    s += [caption("1", "人或 AI 送出一個動作；實驗區也從同一個入口進來", "Every operator — and the experiment zone — goes through one Action API", 0.0, 1.7),
          caption("2", "求解，再做三個檢查：求解、結構、邏輯 LVS", "Solve, then three checks: solver, structure, logic LVS", 2.1, 4.2),
          caption("3", "每一步都記成工作紀錄，可以重播", "Every step becomes a replayable episode", 4.6, 5.8),
          caption("4", "三層一起學：知識條目、預測器、微調模型", "Three tiers learn: lessons, predictor, weights", 6.2, 8.8),
          caption("5", "學到的東西交給下一次的操作者；缺口回到開發區", "What was learned goes back to the operators; gaps go to the dev zone", 9.2, 11.5)]
    s.append("</svg>")
    return "\n".join(s)


# ---------------------------------------------------------------- flywheel
def wilson_lb(k_: int, n: int, z: float = 1.96) -> float:
    p = k_ / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def flywheel() -> str:
    cx, cy, R = 330, 400, 200
    s = [f'<svg viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg" role="img" '
         f'aria-label="資料飛輪：做、驗、學、用；右邊是精確度門檻">', DEFS,
         f'<rect width="1280" height="720" fill="{PAPER}"/>',
         f'<text x="40" y="62" font-size="36" font-weight="700" fill="{TEXT}">資料飛輪</text>',
         f'<text x="40" y="94" font-size="18" fill="{SOFT}">Data flywheel · 每做一次，就多學一點</text>']
    # ring
    s.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="{LINE_SOFT}" stroke-width="34"/>')
    s.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="{LINE}" stroke-width="3" stroke-dasharray="4 14"/>')
    # rotating arc that shows direction
    circ = 2 * math.pi * R
    s.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="{BRAND}" stroke-width="8" stroke-linecap="round" '
             f'stroke-dasharray="{circ * 0.10:.1f} {circ:.1f}" transform="rotate(-90 {cx} {cy})" opacity="0.85">'
             f'<animate attributeName="stroke-dashoffset" dur="{T}s" repeatCount="indefinite" '
             f'values="{circ * 0.05:.1f};{-circ * 0.95:.1f}"/></circle>')
    s.append(f'<text x="{cx}" y="{cy - 10}" text-anchor="middle" font-size="30" font-weight="700" fill="{TEXT}">目標：越用越強</text>')
    s.append(f'<text x="{cx}" y="{cy + 22}" text-anchor="middle" font-size="17" fill="{SOFT}">the goal: better with use</text>')
    # traveller on the ring
    ring = f"M {cx} {cy - R} A {R} {R} 0 1 1 {cx - 0.01} {cy - R}"
    s.append(f'<circle r="12" fill="{BRAND}" stroke="{CARD}" stroke-width="3">'
             f'<animateMotion dur="{T}s" repeatCount="indefinite" path="{ring}"/></circle>')
    nodes = [  # angle (deg, 0 = top, clockwise), big char, label, english, detail lines, colour, time
        (0, "做", "操作", "Operate", ["人、地端 AI、雲端 AI"], BRAND, 0.0),
        (90, "驗", "驗證", "Verify", ["求解、結構、邏輯 LVS"], OK, 3.0),
        (180, "學", "學習", "Learn", ["條目、預測器、權重"], M1, 6.0),
        (270, "用", "使用", "Use", ["給 AI 的提示、排名"], INFO, 9.0),
    ]
    for ang, ch, lab, en, lines, col, t in nodes:
        a = math.radians(ang)
        x, y = cx + R * math.sin(a), cy - R * math.cos(a)
        s.append(f'<g filter="url(#sh)"><circle cx="{x:.1f}" cy="{y:.1f}" r="58" fill="{CARD}" stroke="{col}" stroke-width="4"/></g>')
        s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="66" fill="none" stroke="{col}" stroke-width="5" opacity="0">'
                 f'{fade(t + 0.01, t + 1.6)}</circle>')
        s.append(f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" font-size="40" font-weight="700" fill="{col}">{ch}</text>')
        s.append(f'<text x="{x:.1f}" y="{y + 30:.1f}" text-anchor="middle" font-size="15" fill="{SOFT}">{en}</text>')
        # label outside the ring
        if ang == 0:
            lx, ly, anc = x + 74, y - 8, "start"
        elif ang == 90:
            lx, ly, anc = x - 6, y + 92, "middle"
        elif ang == 180:
            lx, ly, anc = x + 74, y + 4, "start"
        else:
            lx, ly, anc = x - 6, y + 92, "middle"
        if anc == "middle":  # these two labels sit on the ring: put paper behind them
            s.append(f'<rect x="{lx - 86:.1f}" y="{ly - 24:.1f}" width="172" height="58" rx="12" fill="{PAPER}"/>')
        s.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="{anc}" font-size="20" font-weight="700" fill="{TEXT}">{lab}</text>')
        s.append(f'<text x="{lx:.1f}" y="{ly + 24:.1f}" text-anchor="{anc}" font-size="16" fill="{SOFT}">{lines[0]}</text>')

    # ---------------- precision gate panel
    px, py, pw, ph = 640, 120, 610, 560
    s.append(f'<g filter="url(#sh)"><rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="20" fill="{CARD}" stroke="{LINE}" stroke-width="2"/></g>')
    s.append(f'<text x="{px + 28}" y="{py + 48}" font-size="28" font-weight="700" fill="{TEXT}">精確度門檻</text>')
    s.append(f'<text x="{px + 190}" y="{py + 48}" font-size="17" fill="{SOFT}">Precision gate（來自 KNS）</text>')
    s.append(f'<text x="{px + 28}" y="{py + 80}" font-size="18" fill="{TEXT}">把條目寫的動作，拿去重播、再檢查。</text>')
    s.append(f'<text x="{px + 28}" y="{py + 106}" font-size="18" fill="{TEXT}">'
             f'至少 <tspan font-weight="700" fill="{BRAND}">5 次</tspan>，而且保守估計（Wilson 下界）'
             f'<tspan font-weight="700" fill="{BRAND}">≥ 0.8</tspan>，才叫 AI 照做。</text>')

    cases = [  # (title, sub, correct, fired, verdict, colour, tint, t0, t1, note)
        ("pb-0062　鏡像翻轉", "平台資料（真實）", 3, 3, "還不夠 → 留在候選", WARN, WARN_TINT, 0.0, 4.0, "證據太少"),
        ("連續 16 次都對", "示意（KNS：約 16 次才夠）", 16, 16, "通過 → 寫進給 AI 的提示", OK, OK_TINT, 4.0, 8.0, ""),
        ("5 次只對 2 次", "示意（公式計算）", 2, 5, "擋下 → 不叫 AI 照做", BAD, BAD_TINT, 8.0, 12.0, ""),
    ]
    gx, gy = px + 28, py + 136
    bar_w = 400
    for title, sub, kk, n, verdict, col, tint, t0, t1, _ in cases:
        lb = wilson_lb(kk, n)
        e = t1 - 0.25 if t1 < T else T - 0.3
        g = [f'<g opacity="0">{fade(t0 + 0.2 if t0 else 0.05, e, 0.25)}']
        # card
        g.append(f'<rect x="{gx}" y="{gy}" width="{pw - 56}" height="64" rx="14" fill="{PAPER}" stroke="{LINE}"/>')
        g.append(f'<text x="{gx + 20}" y="{gy + 30}" font-size="22" font-weight="700" fill="{TEXT}">{title}</text>')
        g.append(f'<text x="{gx + 20}" y="{gy + 52}" font-size="15" fill="{SOFT}">{sub}</text>')
        g.append(f'<text x="{gx + pw - 76}" y="{gy + 40}" font-size="20" text-anchor="end" fill="{TEXT}">'
                 f'對 {kk}／試 {n}</text>')
        # support row
        sy = gy + 100
        g.append(f'<text x="{gx}" y="{sy}" font-size="18" fill="{TEXT}">次數（≥ 5）</text>')
        shown = min(n, 16)
        for i in range(shown):
            dx = gx + 132 + i * min(25, 315 / max(shown - 1, 1))
            c = OK if i < kk else BAD
            g.append(f'<circle cx="{dx:.1f}" cy="{sy - 6}" r="8" fill="{c}" opacity="0">'
                     f'{appear(t0 + 0.5 + i * (1.3 / shown), e, 0.15)}</circle>')
        ok_support = n >= 5
        g.append(f'<g opacity="0">{appear(t0 + 1.9, e, 0.2)}<text x="{gx + pw - 76}" y="{sy}" font-size="18" '
                 f'text-anchor="end" font-weight="700" fill="{OK if ok_support else WARN}">'
                 f'{"✓ 夠" if ok_support else "✗ 不到 5"}</text></g>')
        # lower bound bar
        by = sy + 30
        g.append(f'<text x="{gx}" y="{by + 18}" font-size="18" fill="{TEXT}">保守估計</text>')
        g.append(f'<rect x="{gx + 130}" y="{by}" width="{bar_w}" height="24" rx="12" fill="{LINE_SOFT}"/>')
        w = max(lb * bar_w, 6)
        g.append(f'<rect x="{gx + 130}" y="{by}" width="6" height="24" rx="12" fill="{col}">'
                 f'<animate attributeName="width" dur="{T}s" repeatCount="indefinite" '
                 f'values="6;6;{w:.1f};{w:.1f};6" keyTimes="{k(0, t0 + 1.9, t0 + 2.7, e, T)}"/></rect>')
        tx = gx + 130 + 0.8 * bar_w
        g.append(f'<line x1="{tx}" y1="{by - 8}" x2="{tx}" y2="{by + 32}" stroke="{TEXT}" stroke-width="3" stroke-dasharray="5 4"/>')
        g.append(f'<text x="{tx}" y="{by + 52}" font-size="15" text-anchor="middle" fill="{TEXT}">門檻 0.8</text>')
        g.append(f'<g opacity="0">{appear(t0 + 2.7, e, 0.2)}<text x="{gx + 130 + w + 10:.1f}" y="{by + 19}" '
                 f'font-size="18" font-weight="700" fill="{col}">{lb:.2f}</text></g>')
        # verdict
        vy = by + 60
        g.append(f'<g opacity="0">{appear(t0 + 3.0, e, 0.2)}'
                 f'<rect x="{gx}" y="{vy}" width="{pw - 56}" height="48" rx="14" fill="{tint}" stroke="{col}" stroke-width="2"/>'
                 f'<text x="{gx + 20}" y="{vy + 32}" font-size="22" font-weight="700" fill="{col}">{verdict}</text></g>')
        g.append('</g>')
        s.append("".join(g))

    # KNS evidence (static mini bars)
    ey = py + 410
    s.append(f'<text x="{px + 28}" y="{ey}" font-size="18" font-weight="700" fill="{TEXT}">'
             f'為什麼？KNS 西洋棋實驗（qwen3:8b，三個 seed）</text>')
    rows = [("沒有記憶", 16, 16, SOFT), ("只看次數", 41, 48, WARN), ("加精確度門檻", 80, 84, OK)]
    for i, (lab, lo, hi, col) in enumerate(rows):
        y = ey + 16 + i * 34
        s.append(f'<text x="{px + 28}" y="{y + 19}" font-size="17" fill="{TEXT}">{lab}</text>')
        s.append(f'<rect x="{px + 170}" y="{y + 2}" width="{3.4 * 100:.0f}" height="22" rx="11" fill="{LINE_SOFT}"/>')
        s.append(f'<rect x="{px + 170}" y="{y + 2}" width="{3.4 * hi:.0f}" height="22" rx="11" fill="{col}" opacity="0.9"/>')
        lab2 = f"{lo}%" if lo == hi else f"{lo}–{hi}%"
        s.append(f'<text x="{px + 178 + 3.4 * hi:.0f}" y="{y + 19}" font-size="17" font-weight="700" fill="{col}">{lab2}</text>')
    s.append(f'<text x="{px + 28}" y="{py + ph - 14}" font-size="15" fill="{SOFT}">'
             f'西洋棋的解題率，較難的題目。不是排版的結果。來源：KNS README</text>')
    s.append("</svg>")
    return "\n".join(s)


def main() -> None:
    (OUT / "architecture.html").write_text(
        page("CellGen 平台架構（動畫）", architecture(),
             "動作經過 Action API，求解、檢查、記錄、學習，再回到操作者。"), encoding="utf-8")
    (OUT / "flywheel.html").write_text(
        page("CellGen 資料飛輪（動畫）", flywheel(),
             "做 → 驗 → 學 → 用。做法要過精確度門檻，才叫 AI 照做。"), encoding="utf-8")
    print("wrote", OUT / "architecture.html", OUT / "flywheel.html")


if __name__ == "__main__":
    main()

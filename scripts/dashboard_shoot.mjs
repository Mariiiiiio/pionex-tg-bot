// 截圖並量測儀表板：第一筆待處理是否在第一屏、實際字級和文字顏色數、最低文字對比。
// 需要 playwright（ESM 不看 NODE_PATH）：在一個資料夾 npm i playwright，把這支腳本複製進去，再 node dashboard_shoot.mjs http://127.0.0.1:8822 <輸出資料夾>
// 頁面要先用 python3 -m http.server 8822 --bind 127.0.0.1 從 src/web 提供。
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';

const [base, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const EXE = `${process.env.HOME}/Library/Caches/ms-playwright/chromium-1243/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing`;
const SIZES = { desktop: [1440, 900], mobile: [390, 844] };
const CASES = [['c', 'mock-full'], ['c', 'mock-empty']];

function measure() {
  const rgb = s => (s.match(/[\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => [r, g, b].map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; })
    .reduce((a, v, i) => a + v * [.2126, .7152, .0722][i], 0);
  const bgOf = el => {
    const layers = [];
    for (let e = el; e; e = e.parentElement) {
      const c = rgb(getComputedStyle(e).backgroundColor);
      if (c.length === 4 && c[3] === 0) continue;
      layers.push(c);
      if (c.length === 3 || c[3] === 1) break;
    }
    let acc = [0, 0, 0];
    for (const c of layers.reverse()) { const a = c.length === 4 ? c[3] : 1; acc = acc.map((v, i) => v * (1 - a) + c[i] * a); }
    return acc;
  };
  const texts = [...document.querySelectorAll('body *')].filter(e =>
    [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
  const sizes = new Set(), colors = new Set();
  let worst = { ratio: 99 };
  for (const e of texts) {
    const cs = getComputedStyle(e);
    sizes.add(cs.fontSize); colors.add(cs.color);
    const L1 = lum(rgb(cs.color)), L2 = lum(bgOf(e));
    const ratio = (Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05);
    if (ratio < worst.ratio) worst = { ratio: +ratio.toFixed(2), text: e.textContent.trim().slice(0, 30), color: cs.color };
  }
  const first = document.querySelector('tr.row[data-level="bad"], tr.row[data-level="warn"]');
  const r = first && first.getBoundingClientRect();
  return { firstTodoBottom: r ? Math.round(r.bottom + scrollY) : null, foldOk: r ? r.bottom + scrollY <= innerHeight : null,
    fontSizes: [...sizes].sort((a, b) => parseFloat(a) - parseFloat(b)), textColors: colors.size, worstContrast: worst };
}

const browser = await chromium.launch({ executablePath: EXE });
const results = [];
for (const [device, [w, h]] of Object.entries(SIZES)) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, timezoneId: Intl.DateTimeFormat().resolvedOptions().timeZone });
  const page = await ctx.newPage();
  for (const [layout, data] of CASES) {
    await page.goto(`${base}/index.html?layout=${layout}&data=${data}.json`, { waitUntil: 'networkidle' });
    await page.waitForSelector('.kpis');
    const name = `${device}-${layout}-${data.replace('mock-', '')}`;
    await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
    results.push({ name, ...(await page.evaluate(measure)) });
  }
  await ctx.close();
}
await browser.close();
for (const r of results) console.log(JSON.stringify(r));

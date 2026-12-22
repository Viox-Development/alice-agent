// The top of the repository's page as GitHub would show it, light and dark, with the proposed texts and pictures.
import { chromium } from "playwright-core";
import { marked } from "marked";
import { readFileSync, mkdirSync, copyFileSync, writeFileSync } from "node:fs";
const [src, ui, win, out] = process.argv.slice(2);
mkdirSync(out, { recursive: true }); mkdirSync("/tmp/s/w/docs/media", { recursive: true });
const cp = (a, b) => copyFileSync(a, `/tmp/s/w/docs/media/${b}`);
cp(`${win}/paint-done-crop.png`, "alice-paint-cat.gif");
for (const t of ["light", "dark"]) { cp(`${ui}/en-wide-focus-${t}.png`, `focus-${t}.png`); cp(`${ui}/tr-wide-focus-${t}.png`, `focus-tr-${t}.png`); }
const ICON = { star: "☆", fork: "⑂" };
const browser = await chromium.launch({ channel: "chrome" });
const DESC = { en: "An AI agent that uses your PC for you, by voice or text", tr: "An AI agent that uses your PC for you, by voice or text" };
const TOPICS = ["ai-agent", "computer-use", "desktop-automation", "voice-assistant", "windows", "python", "llm", "claude", "gemini", "ollama", "android", "dcs-world"];
for (const lang of ["en", "tr"]) for (const theme of ["light", "dark"]) {
  let md = readFileSync(`${src}/README${lang === "tr" ? ".tr" : ""}.md`, "utf8");
  if (lang === "tr") md = md.replaceAll("(media/", "(docs/media/").replaceAll('"media/', '"docs/media/');
  const css = readFileSync(`/tmp/s/node_modules/github-markdown-css/github-markdown-${theme}.css`, "utf8");
  const d = theme === "dark", c = d ? { bg: "#0d1117", fg: "#f0f6fc", mut: "#9198a1", line: "#3d444d", top: "#010409", chip: "#121d2f", chipf: "#4493f8", btn: "#212830" } : { bg: "#fff", fg: "#1f2328", mut: "#59636e", line: "#d1d9e0", top: "#f6f8fa", chip: "#ddf4ff", chipf: "#0969da", btn: "#f6f8fa" };
  const html = `<!doctype html><meta charset=utf-8><style>${css}
*{box-sizing:border-box}body{margin:0;background:${c.bg};color:${c.fg};font:14px/1.5 "Noto Sans",-apple-system,"Segoe UI",sans-serif}
.top{background:${c.top};border-bottom:1px solid ${c.line};padding:14px 32px 0}.crumb{font-size:14px}.crumb b{font-weight:600}
.tabs{display:flex;gap:24px;margin-top:12px}.tabs span{padding:6px 2px 9px}.tabs span:first-child{font-weight:600;border-bottom:2px solid #fd8c73}
.wrap{max-width:1216px;margin:0 auto;padding:24px 0;display:grid;grid-template-columns:minmax(0,1fr) 296px;gap:24px}
.name{font-size:20px;font-weight:600;padding-bottom:16px;border-bottom:1px solid ${c.line};margin-bottom:16px;grid-column:1/3}
.pub{font-size:12px;font-weight:500;color:${c.mut};border:1px solid ${c.line};border-radius:99px;padding:1px 7px;margin-left:8px;vertical-align:3px}
.box{border:1px solid ${c.line};border-radius:6px}.box>.h{padding:10px 16px;border-bottom:1px solid ${c.line};font-weight:600}.markdown-body{padding:32px}
.about h2{font-size:16px;margin:0 0 12px}.about p{font-size:16px;margin:0 0 16px}.chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:16px}.chips span{background:${c.chip};color:${c.chipf};border-radius:99px;padding:2px 10px;font-size:12px;font-weight:500}.mut{color:${c.mut}}
</style><div class=top><div class=crumb>Viox-Development / <b>alice-agent</b></div><div class=tabs><span>Code</span><span>Issues</span><span>Pull requests</span><span>Discussions</span></div></div>
<div class=wrap><div class=name>alice-agent<span class=pub>Public</span></div><div class=box><div class=h>README</div><article class=markdown-body>${marked.parse(md)}</article></div>
<div class=about><h2>About</h2><p>${DESC[lang]}</p><div class=chips>${TOPICS.map((t) => `<span>${t}</span>`).join("")}</div><div class=mut>Readme<br>AGPL-3.0 license</div></div></div>`;
  writeFileSync(`/tmp/s/w/${lang}-${theme}.html`, html);
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 2000 }, deviceScaleFactor: 1.25, colorScheme: theme })).newPage();
  await page.goto(`file:///tmp/s/w/${lang}-${theme}.html`, { waitUntil: "load" }); await page.waitForTimeout(2500);
  await page.screenshot({ path: `${out}/page-${lang}-${theme}.png` });
}
await browser.close();

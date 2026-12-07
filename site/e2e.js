// Drives the built site in Chromium: uploads files, answers password prompts, downloads the zip,
// and writes every conversion result to a JSON file. Used by scripts/site_e2e.py.
//   node site/e2e.js <site url> <out.json> <password> <files...>
const { chromium } = require("playwright");

(async () => {
  const [url, out, password, ...files] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const external = [];
  const errors = [];
  const origin = new URL(url).origin;
  page.on("request", r => { if (!r.url().startsWith(origin) && !/^(data|blob):/.test(r.url())) external.push(r.url()); });
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  await page.goto(url);
  // record what the page's API returns
  await page.evaluate(() => {
    window.__results = {};
    const orig = window.localApi;
    window.localApi = async (path, body, raw) => {
      const r = await orig(path, body, raw);
      if (path === "/api/upload" || path === "/api/reconvert") {
        const d = await r.json();
        window.__results[d.filename] = d;
      }
      return r;
    };
  });
  const t0 = Date.now();
  await page.setInputFiles("#picker", files);
  const settled = () => page.waitForFunction(n => {
    const chips = [...document.querySelectorAll("#files li .chip")];
    return chips.length >= n && chips.every(c => !/fila|processando/.test(c.textContent));
  }, files.length, {timeout: 900000, polling: 500});
  await settled();
  // password-protected files
  for (const inp of await page.$$('#files input[type=password]')) {
    await inp.fill(password);
    await inp.press("Enter");
  }
  await page.waitForTimeout(300);
  await settled();
  const seconds = (Date.now() - t0) / 1000;
  const list = await page.$$eval("#files li", lis => lis.map(li => li.innerText.replace(/\n/g, " | ")));
  let zip = null;
  if (!(await page.$eval("#zip", b => b.disabled))) {
    const [dl] = await Promise.all([page.waitForEvent("download"), page.click("#zip")]);
    zip = out.replace(/\.json$/, ".zip");
    await dl.saveAs(zip);
  }
  const results = await page.evaluate(() => window.__results);
  require("fs").writeFileSync(out, JSON.stringify({seconds, list, results, external, errors, zip}, null, 1));
  await page.screenshot({path: out.replace(/\.json$/, ".png"), fullPage: true});
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });

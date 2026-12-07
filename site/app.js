// Browser-only build of pdf-ofx: everything runs inside this page.
// Python (Pyodide) runs the same parsers as the command line; pdf.js renders scanned pages and
// tesseract.js reads them. Files are never sent anywhere: the page's Content-Security-Policy only
// allows connections to this site itself, which hosts the program files.
"use strict";

(() => {
  const CFG = window.PDFOFX_CONFIG;
  const OCR_DPI = 300;
  const IMAGE_DPI = 200;       // photos carry no reliable DPI; same default as the command line
  const UPSCALE_WIDTH = 1800;  // low-resolution scans are upscaled to about this width
  const IMAGE_EXT = /\.(png|jpe?g|webp|bmp)$/i;

  const statusEl = document.getElementById("engine-status");
  let updateNotice = "";  // set when a newer version of the site is live; stays until reload
  function status(msg, busy = true) {
    if (!statusEl) return;
    if (!msg && updateNotice) { msg = updateNotice; busy = false; }
    statusEl.replaceChildren();
    if (msg) {
      if (busy) { const s = document.createElement("span"); s.className = "spinner"; statusEl.append(s, " "); }
      statusEl.append(msg);
    }
  }

  // ------------------------------------------------------------ Python
  let pyPromise = null;
  function python() {
    if (!pyPromise) pyPromise = initPython().catch(e => { pyPromise = null; throw e; });
    return pyPromise;
  }
  async function fetchBytes(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`não foi possível carregar ${url} (${r.status})`);
    return r.arrayBuffer();
  }
  async function initPython() {
    status("Preparando o conversor (na primeira vez pode levar até um minuto)…");
    const opts = {indexURL: CFG.pyodide};
    if (CFG.packageBaseUrl) opts.packageBaseUrl = CFG.packageBaseUrl;
    const py = await loadPyodide(opts);
    try {
      await py.loadPackage(CFG.pyodidePackages, {messageCallback: () => {}});
    } catch (e) {
      console.warn("pacotes do Pyodide indisponíveis:", e);
    }
    // only pdfminer's decryption needs `cryptography`; without it, password-protected PDFs fail
    py.runPython("try:\n import cryptography.hazmat.primitives.ciphers\nexcept ImportError:\n"
                 + (CFG.cryptographyStub || "pass").split("\n").map(l => " " + l).join("\n"));
    for (const whl of CFG.wheels) py.unpackArchive(await fetchBytes(whl), "wheel");
    py.unpackArchive(await fetchBytes(CFG.pythonApp), "zip", {extractDir: "/app"});
    py.runPython("import sys; sys.path.insert(0, '/app')");
    const app = py.pyimport("pdf_ofx.webapp");
    status("");
    return {py, app};
  }

  // ------------------------------------------------------------ pdf.js
  let pdfjsPromise = null;
  function pdfjs() {
    if (!pdfjsPromise) pdfjsPromise = import(CFG.pdfjs).then(m => {
      m.GlobalWorkerOptions.workerSrc = CFG.pdfjsWorker;
      return m;
    });
    return pdfjsPromise;
  }

  // ------------------------------------------------------------ Tesseract
  // two workers: one for pages, one kept in single-line digits-only mode to re-read dates, so the
  // page worker's settings never change between files
  const workers = {};
  function tesseract(kind = "page") {
    if (!workers[kind]) workers[kind] = (async () => {
      status("Preparando o leitor de imagens (OCR)…");
      const w = await Tesseract.createWorker("por", 1, {
        workerPath: CFG.tesseract.workerPath, corePath: CFG.tesseract.corePath,
        // pages use the fast model the command line was validated with; the date re-read uses the
        // "best" model, which keeps the slash of short dates that the fast one drops
        langPath: kind === "page" ? CFG.tesseract.langPath : CFG.tesseract.langPathBest,
        cachePath: "pdf-ofx-" + kind, gzip: true, workerBlobURL: false,
      });
      await w.setParameters(kind === "page"
        ? {tessedit_pageseg_mode: "6", preserve_interword_spaces: "1"}
        : {tessedit_pageseg_mode: "7", tessedit_char_whitelist: "0123456789/"});
      return w;
    })().catch(e => { delete workers[kind]; throw e; });
    return workers[kind];
  }

  function canvas(w, h) {
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(w)); c.height = Math.max(1, Math.round(h));
    return c;
  }

  // grayscale + autocontrast, like PIL's ImageOps.grayscale/autocontrast
  function grayscale(src) {
    const c = canvas(src.width, src.height);
    const ctx = c.getContext("2d", {willReadFrequently: true});
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
    ctx.drawImage(src, 0, 0, c.width, c.height);
    const img = ctx.getImageData(0, 0, c.width, c.height);
    const d = img.data;
    let lo = 255, hi = 0;
    for (let i = 0; i < d.length; i += 4) {
      const l = (d[i] * 299 + d[i + 1] * 587 + d[i + 2] * 114) / 1000 | 0;
      d[i] = l; if (l < lo) lo = l; if (l > hi) hi = l;
    }
    const k = hi > lo ? 255 / (hi - lo) : 1;
    for (let i = 0; i < d.length; i += 4) {
      const v = hi > lo ? Math.max(0, Math.min(255, Math.round((d[i] - lo) * k))) : d[i];
      d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    return c;
  }

  function rotated(src, deg, expand, w = src.width, h = src.height) {
    const a = deg * Math.PI / 180;
    const cw = expand ? Math.abs(w * Math.cos(a)) + Math.abs(h * Math.sin(a)) : w;
    const ch = expand ? Math.abs(w * Math.sin(a)) + Math.abs(h * Math.cos(a)) : h;
    const c = canvas(cw, ch);
    const ctx = c.getContext("2d", {willReadFrequently: true});
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
    ctx.translate(c.width / 2, c.height / 2);
    ctx.rotate(-a);  // PIL rotates counter-clockwise for positive angles
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(src, -w / 2, -h / 2, w, h);
    return c;
  }

  // angle that makes text lines horizontal (port of extract.estimate_skew)
  function estimateSkew(gray, maxAngle = 5.0, step = 0.2) {
    const f = Math.min(1, 900 / Math.max(gray.width, gray.height));
    const sw = Math.max(1, Math.round(gray.width * f)), sh = Math.max(1, Math.round(gray.height * f));
    const small = canvas(sw, sh);
    small.getContext("2d").drawImage(gray, 0, 0, sw, sh);
    let best = 0, bestScore = -1, baseScore = null;
    for (let a = -maxAngle; a <= maxAngle + 1e-9; a += step) {
      const r = rotated(small, a, false);
      const d = r.getContext("2d", {willReadFrequently: true}).getImageData(0, 0, sw, sh).data;
      const rows = new Float64Array(sh);
      for (let y = 0; y < sh; y++) {
        let s = 0;
        for (let x = 0, i = y * sw * 4; x < sw; x++, i += 4) s += 255 - d[i];
        rows[y] = s;
      }
      let mean = 0;
      for (let y = 1; y < sh; y++) mean += rows[y] - rows[y - 1];
      mean /= Math.max(1, sh - 1);
      let v = 0;
      for (let y = 1; y < sh; y++) { const t = rows[y] - rows[y - 1] - mean; v += t * t; }
      const score = v / Math.max(1, sh - 1);
      if (Math.abs(a) < 1e-9) baseScore = score;
      if (score > bestScore) { best = a; bestScore = score; }
    }
    if (baseScore !== null && bestScore < baseScore * 1.15) return 0;
    return Math.round(best * 100) / 100;
  }

  function preprocess(src) {
    let g = grayscale(src);
    const angle = estimateSkew(g);
    if (Math.abs(angle) >= 0.1) g = rotated(g, angle, true);
    if (g.width < UPSCALE_WIDTH) {
      const f = UPSCALE_WIDTH / g.width;
      const up = canvas(g.width * f, g.height * f);
      const ctx = up.getContext("2d");
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(g, 0, 0, up.width, up.height);
      g = up;
    }
    return g;
  }

  // Tesseract result as pytesseract's image_to_data dict
  function toDataDict(blocks) {
    const d = {text: [], conf: [], left: [], top: [], width: [], height: [], block_num: [], par_num: [], line_num: []};
    (blocks || []).forEach((b, bi) => (b.paragraphs || []).forEach((p, pi) => (p.lines || []).forEach((l, li) =>
      (l.words || []).forEach(w => {
        d.text.push(w.text); d.conf.push(w.confidence);
        d.left.push(w.bbox.x0); d.top.push(w.bbox.y0);
        d.width.push(w.bbox.x1 - w.bbox.x0); d.height.push(w.bbox.y1 - w.bbox.y0);
        d.block_num.push(bi + 1); d.par_num.push(pi + 1); d.line_num.push(li + 1);
      }))));
    return d;
  }

  async function ocrCanvas(app, key, page, src, pxPerPt, widthPt, heightPt) {
    const w0 = src.width;
    const img = preprocess(src);
    const scale = pxPerPt * img.width / w0;
    const worker = await tesseract();
    const {data} = await worker.recognize(img, {}, {blocks: true, text: false});
    const dict = toDataDict(data.blocks);
    const cands = JSON.parse(app.reread_boxes(JSON.stringify(dict), img.width, img.height));
    const rereads = [];
    if (cands.length) {
      const digits = await tesseract("dates");
      for (const line of cands) {
        const got = [];
        for (const [i, [x0, y0, x1, y1]] of line) {
          // a crop (not a rectangle of the page) so Tesseract picks its threshold for this spot only
          const crop = canvas(x1 - x0, y1 - y0);
          crop.getContext("2d").drawImage(img, x0, y0, x1 - x0, y1 - y0, 0, 0, x1 - x0, y1 - y0);
          const r = await digits.recognize(crop);
          got.push([i, (r.data.text || "").trim()]);
        }
        rereads.push(got);
      }
    }
    app.set_ocr_page(key, page, JSON.stringify(dict), JSON.stringify(rereads), scale, widthPt, heightPt);
  }

  async function loadImage(bytes, name) {
    try {
      return await createImageBitmap(new Blob([bytes]));
    } catch (e) {
      throw new Error(`não foi possível abrir a imagem ${name}`);
    }
  }

  // ------------------------------------------------------------ files
  const files = new Map();  // key -> {name, bytes, password, ocr}
  let seq = 0;

  class ApiError extends Error {
    constructor(msg, info) { super(msg); this.info = info; }
  }
  function check(json) {
    const d = JSON.parse(json);
    if (d && d.error) throw new ApiError(d.error, d);
    return d;
  }

  async function openAndConvert(key, options) {
    const {py, app} = await python();
    const f = files.get(key);
    const ocr = options.ocr || "auto";
    const password = options.password || f.password || null;
    if (!f.opened || f.ocr !== ocr || (options.password && options.password !== f.password)) {
      status(`Lendo ${f.name}…`);
      py.FS.writeFile("/tmp/input", f.bytes);
      let res;
      try {
        res = JSON.parse(app.open_file(key, f.name, "/tmp/input", password, ocr));
      } finally {
        py.FS.unlink("/tmp/input");
      }
      if (res.error) { status(""); throw new ApiError(res.error, {...res, id: key}); }
      f.password = password; f.ocr = ocr;
      const pages = res.ocr_pages || [];
      if (pages.length) {
        if (pages[0].image) {
          status(`Lendo a imagem ${f.name} (OCR)…`);
          const bmp = await loadImage(f.bytes, f.name);
          const pxPerPt = IMAGE_DPI / 72;
          await ocrCanvas(app, key, 0, bmp, pxPerPt, bmp.width / pxPerPt, bmp.height / pxPerPt);
          bmp.close && bmp.close();
        } else {
          const lib = await pdfjs();
          const task = lib.getDocument({data: f.bytes.slice(), password: password || undefined,
                                        isEvalSupported: false});
          const doc = await task.promise;
          try {
            let n = 0;
            for (const p of pages) {
              status(`Lendo ${f.name} por OCR: página ${++n} de ${pages.length}…`);
              const page = await doc.getPage(p.page + 1);
              const vp = page.getViewport({scale: OCR_DPI / 72});
              const c = canvas(vp.width, vp.height);
              const ctx = c.getContext("2d");
              ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
              await page.render({canvasContext: ctx, canvas: c, viewport: vp}).promise;
              await ocrCanvas(app, key, p.page, c, c.width / p.width, p.width, p.height);
              page.cleanup();
            }
          } finally {
            await task.destroy();
          }
        }
      }
      f.opened = true;
    }
    status("");
    return check(app.convert(key, JSON.stringify(options)));
  }

  function response(obj, blob, filename) {
    return {
      ok: true,
      json: async () => obj,
      blob: async () => blob,
      headers: {get: h => (h.toLowerCase() === "content-disposition" && filename)
        ? `attachment; filename*=UTF-8''${encodeURIComponent(filename)}` : null},
    };
  }

  async function localApi(path, body, raw) {
    try {
      if (path === "/api/upload") {
        const name = decodeURIComponent(raw.headers["X-Filename"] || "arquivo.pdf");
        const options = JSON.parse(decodeURIComponent(raw.headers["X-Options"] || "{}"));
        const key = "f" + (++seq);
        files.set(key, {name, bytes: new Uint8Array(await raw.body.arrayBuffer())});
        try {
          return response({...(await openAndConvert(key, options)), id: key});
        } catch (e) {
          if (!e.info) e.info = {};
          e.info.id = key;
          throw e;
        }
      }
      if (path === "/api/reconvert") {
        if (!files.has(body.id)) throw new ApiError("arquivo não encontrado (recarregue a página)", {});
        return response({...(await openAndConvert(body.id, body.options || {})), id: body.id});
      }
      const {app} = await python();
      if (path === "/api/review") return response(check(app.review(JSON.stringify(body))));
      if (path === "/api/ofx") {
        let res;
        try { res = app.ofx(JSON.stringify(body)); }
        catch (e) { throw new ApiError(pyMessage(e), {}); }
        const [name, data] = res.toJs();
        res.destroy();
        return response(null, new Blob([data], {type: "application/x-ofx"}), name);
      }
      if (path === "/api/zip") {
        let res;
        try { res = app.zip_all(JSON.stringify(body)); }
        catch (e) { throw new ApiError(pyMessage(e), {}); }
        const data = res.toJs ? res.toJs() : res;
        if (res.destroy) res.destroy();
        return response(null, new Blob([data], {type: "application/zip"}), "ofx.zip");
      }
      throw new ApiError("não encontrado", {});
    } catch (e) {
      status("");
      if (e instanceof ApiError) throw e;
      console.error(e);
      throw new ApiError(pyMessage(e), {});
    }
  }

  // last line of a Python traceback, e.g. "ValueError: nenhum lançamento incluído"
  function pyMessage(e) {
    const msg = String(e && e.message || e);
    const lines = msg.trim().split("\n");
    const last = lines[lines.length - 1] || msg;
    const m = /^(?:\w+\.)*(\w+): (.*)$/.exec(last);
    if (m && /Error$/.test(m[1])) return m[2];
    return last;
  }

  // GitHub Pages lets browsers keep pages for a few minutes, so a page opened (or cached) before a
  // deploy would keep running the old converter. Ask the server which build is live, bypassing the
  // cache, and reload once if it is newer than this page. Later checks (the page may stay open
  // for hours) only show a notice, so a review in progress is never thrown away.
  async function checkForUpdate(atStart) {
    if (!CFG.build) return;
    let live;
    try {
      const r = await fetch("version.json", {cache: "no-store"});
      if (!r.ok) return;
      live = (await r.json()).build;
    } catch (e) {
      return;  // offline: keep working with what we have
    }
    if (!live || live === CFG.build) return;
    const key = "pdf-ofx-reloaded-for";
    if (atStart && sessionStorage.getItem(key) !== live) {
      sessionStorage.setItem(key, live);
      location.reload();
    } else {
      updateNotice = "Há uma versão nova do conversor: recarregue a página (Ctrl+F5) antes de converter.";
      status(updateNotice, false);
    }
  }

  window.localApi = localApi;
  window.pdfOfxPython = python;  // for debugging from the browser console
  checkForUpdate(true);
  // start loading Python right away so the first file is quicker
  python().catch(e => status("Não foi possível carregar o conversor: " + e.message, false));
  setInterval(() => checkForUpdate(false), 10 * 60 * 1000);
})();

// The tool windows' file list and PDF pane (Directional Survey, Geology),
// looking and working as the Lab's own do (index.html), so every tool
// handles its files the same way (#856):
//
//   - a "Files" heading over the list, with Clear all once there is a file
//     (the Lab's #clearall: .f2c-filehdr / .f2c-clr)
//   - a × on each file that takes it out of the list (the Lab's .del)
//   - under the readings, the picked file's PDF a page at a time, with
//     ‹ Page n / N › and Open PDF ↗ (the Lab's source-page bar); a file
//     that is not a PDF (a CSV or TXT table) says it has none, and offers
//     no Open PDF
//
//   F2CFiles.isPdf(file | name)        -> is it a PDF: its type, or its name
//   F2CFiles.noPdf(file | name)        -> null for a PDF, else the line the pane shows
//   F2CFiles.afterRemove(sel, i)       -> the picked row once row i is taken out
//                                         (-1: none, as the Lab's preview empties)
//   F2CFiles.del(onRemove)             -> a row's × button
//   F2CFiles.openPdf(file, page)       -> the PDF in a tab of its own, at a page
//   F2CFiles.pane(host)                -> the PDF pane: .show(file, {page}), .clear()
//
// The PDF is the File the window was given (dropped, picked, or handed over
// by the Lab's menu card): drawn with pdf.js from the app's own copy
// (vendor/), as the Lab's source-page view is, and opened from an object URL
// typed as a PDF, as the Lab's Open PDF is. Nothing is sent anywhere.
(function (root) {
  "use strict";

  const name = f => String((f && typeof f === "object" ? f.name : f) || "");
  function isPdf(f) {
    if (f && typeof f === "object" && f.type === "application/pdf") return true;
    return /\.pdf$/i.test(name(f).trim());
  }
  function noPdf(f) {
    if (!f) return "No file picked.";
    if (isPdf(f)) return null;
    const ext = (name(f).match(/\.([a-z0-9]{1,5})$/i) || [])[1];
    return "No PDF for this file" + (ext ? ` (a .${ext.toLowerCase()} table)` : "") + ".";
  }
  // The Lab's deleteEntry: taking out the open file empties the preview
  // rather than opening another; one above it moves the picked row up one.
  function afterRemove(sel, i) {
    if (sel === i || sel < 0) return -1;
    return sel > i ? sel - 1 : sel;
  }

  const api = { isPdf, noPdf, afterRemove };
  root.F2CFiles = api;
  if (typeof document === "undefined") return;        // node: the pure parts only

  const css = document.createElement("style");
  css.textContent = `
    .f2c-filehdr { display:flex; align-items:center; justify-content:space-between; gap:8px;
                   padding:9px 14px; font-size:10px; text-transform:uppercase; letter-spacing:.06em;
                   color:var(--mut); font-weight:700; border-top:1px solid var(--line); }
    .f2c-filehdr .f2c-clr { border:1px solid var(--line); background:none; color:var(--mut);
                   font-size:10px; text-transform:uppercase; letter-spacing:.05em; font-weight:700;
                   cursor:pointer; padding:3px 8px; border-radius:5px; }
    .f2c-filehdr .f2c-clr:hover { color:var(--carmine); border-color:var(--carmine); }
    .f2c-del { flex-shrink:0; align-self:center; margin-left:auto; border:none; background:none;
               cursor:pointer; color:var(--mut); font-size:15px; line-height:1; padding:2px 4px;
               border-radius:4px; opacity:.55; }
    .f2c-del:hover { opacity:1; color:var(--carmine); background:var(--panel2); }
    .f2c-pdf { margin-top:12px; background:var(--panel); border:1px solid var(--line);
               border-radius:10px; padding:10px; }
    .f2c-pdfhead { display:flex; align-items:center; gap:8px 12px; flex-wrap:wrap; margin-bottom:8px; }
    .f2c-pdft { flex:1 1 200px; min-width:0; font-size:12px; text-transform:uppercase; letter-spacing:.06em;
                color:var(--mut); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
    .f2c-pdft span { text-transform:none; letter-spacing:0; font-weight:400; font-family:var(--mono); }
    .f2c-pdfbar { display:flex; align-items:center; gap:8px; }
    .f2c-pdfbar .btn { padding:2px 9px; font-size:12px; }
    .f2c-pdfbar .btn:disabled { opacity:.35; pointer-events:none; }
    .f2c-pdflbl { min-width:118px; display:inline-block; text-align:center; white-space:nowrap;
                  overflow:hidden; text-overflow:ellipsis; font-size:11.5px; color:var(--mut);
                  font-family:var(--mono); }
    .f2c-pdf canvas { display:block; width:100%; height:auto; background:#fff;
                      border:1px solid var(--line); border-radius:8px; }
    .f2c-pdfnone { color:var(--mut); font-size:12.5px; padding:2px; }`;
  document.head.append(css);

  function del(onRemove) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "f2c-del";
    b.title = "Remove this file";
    b.textContent = "×";
    b.addEventListener("click", e => { e.stopPropagation(); onRemove(); });
    return b;
  }

  // a blob URL without the PDF type downloads instead of opening in the
  // browser's viewer: wrapped with it, as the Lab's Open PDF does
  function openPdf(file, page) {
    if (!file || !isPdf(file)) return null;
    const url = URL.createObjectURL(new Blob([file], { type: "application/pdf" }));
    const w = window.open(url + (page > 1 ? "#page=" + page : ""), "_blank");
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    return w;
  }

  // pdf.js: the copy shipped with the app, unpkg only when it is not there
  // (the Lab's loadPdfjs, #694)
  let pdfjsLoading = null;
  function loadPdfjs() {
    if (root.pdfjsLib) return Promise.resolve();
    if (pdfjsLoading) return pdfjsLoading;
    const add = (src, worker) => new Promise((res, rej) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => { root.pdfjsLib.GlobalWorkerOptions.workerSrc = worker; res(); };
      s.onerror = () => rej(new Error("pdf.js did not load"));
      document.head.appendChild(s);
    });
    const cdn = "https://unpkg.com/pdfjs-dist@3.11.174/build/";
    pdfjsLoading = add("vendor/pdf.min.js", "vendor/pdf.worker.min.js")
      .catch(() => add(cdn + "pdf.min.js", cdn + "pdf.worker.min.js"))
      .catch(e => { pdfjsLoading = null; throw e; });
    return pdfjsLoading;
  }

  // The pane: a heading with the Lab's ‹ Page n / N › Open PDF ↗ bar, and the
  // page drawn the width of the pane. show() on the file already shown keeps
  // the page the user went to, unless a different page is asked for.
  function pane(host) {
    host.classList.add("f2c-pdf");
    host.innerHTML = `<div class="f2c-pdfhead"><div class="f2c-pdft">PDF <span></span></div>
        <div class="f2c-pdfbar">
          <button type="button" class="btn" data-k="prev" title="Previous page">‹</button>
          <span class="f2c-pdflbl"></span>
          <button type="button" class="btn" data-k="next" title="Next page">›</button>
          <button type="button" class="btn" data-k="open"
                  title="Open the source PDF in a separate window">Open PDF ↗</button>
        </div></div>
      <div class="f2c-pdfnone" hidden></div>
      <canvas width="1000" height="0"></canvas>`;
    const q = k => host.querySelector(`[data-k="${k}"]`);
    const bar = host.querySelector(".f2c-pdfbar"), lbl = host.querySelector(".f2c-pdflbl");
    const none = host.querySelector(".f2c-pdfnone"), cv = host.querySelector("canvas");
    const nm = host.querySelector(".f2c-pdft span");
    const st = { file: null, asked: 0, doc: null, page: 1, n: 0, seq: 0 };

    function say(msg) {
      none.textContent = msg;
      none.hidden = !msg;
    }
    function drop() {
      st.seq++;
      if (st.doc) { try { st.doc.destroy(); } catch (e) { /* gone */ } }
      st.doc = null; st.n = 0;
    }
    function updateBar() {
      lbl.textContent = st.n ? `Page ${st.page} / ${st.n}` : "";
      q("prev").disabled = st.page <= 1;
      q("next").disabled = st.page >= st.n;
    }
    async function render() {
      updateBar();
      const my = ++st.seq;
      try {
        const page = await st.doc.getPage(st.page);
        if (my !== st.seq) return;
        let vp = page.getViewport({ scale: 1 });
        // the pane's width twice over, for a crisp page; no more than about
        // 16 million pixels, so a very long page cannot run the window out
        const want = Math.max(800, host.clientWidth || 0) * Math.max(1, Math.min(2, root.devicePixelRatio || 1));
        const scale = Math.min(want / vp.width, Math.sqrt(16e6 / (vp.width * vp.height)));
        vp = page.getViewport({ scale });
        const off = document.createElement("canvas");
        off.width = Math.ceil(vp.width); off.height = Math.ceil(vp.height);
        await page.render({ canvasContext: off.getContext("2d"), viewport: vp }).promise;
        if (my !== st.seq) return;
        cv.width = off.width; cv.height = off.height;
        const g = cv.getContext("2d");
        g.fillStyle = "#ffffff"; g.fillRect(0, 0, cv.width, cv.height);
        g.drawImage(off, 0, 0);
        cv.hidden = false;
        say("");
      } catch (e) {
        if (my !== st.seq) return;
        cv.hidden = true;
        say("Could not show page " + st.page + ": " + e.message);
      }
    }
    async function load(file, page) {
      drop();
      const my = st.seq;
      cv.hidden = true;
      updateBar();
      say("Opening the PDF…");
      try {
        await loadPdfjs();
        const data = new Uint8Array(await file.arrayBuffer());
        const doc = await root.pdfjsLib.getDocument({ data }).promise;
        if (my !== st.seq) { try { doc.destroy(); } catch (e) { /* gone */ } return; }
        st.doc = doc; st.n = doc.numPages;
        st.page = Math.max(1, Math.min(st.n, page || 1));
        await render();
      } catch (e) {
        if (my !== st.seq) return;
        cv.hidden = true;
        updateBar();
        say("Could not open the PDF: " + e.message);
      }
    }
    function go(d) {
      if (!st.doc) return;
      const p = Math.max(1, Math.min(st.n, st.page + d));
      if (p !== st.page) { st.page = p; render(); }
    }
    q("prev").addEventListener("click", () => go(-1));
    q("next").addEventListener("click", () => go(1));
    q("open").addEventListener("click", () => openPdf(st.file, st.page));

    function clear() {
      drop();
      st.file = null; st.asked = 0;
      host.hidden = true;
    }
    function show(file, opts) {
      if (!file) return clear();
      const page = (opts && opts.page) || 1;
      host.hidden = false;
      if (file === st.file && (page === st.asked || !opts || !opts.page)) return;
      if (file === st.file && st.doc) {                  // the same PDF, at the page now asked for
        st.asked = page;
        st.page = Math.max(1, Math.min(st.n, page));
        return render();
      }
      st.file = file; st.asked = page;
      nm.textContent = name(file);
      nm.title = name(file);
      const why = noPdf(file);
      bar.hidden = !!why;
      if (why) { drop(); updateBar(); cv.hidden = true; say(why); return; }
      return load(file, page);
    }
    clear();
    return {
      show, clear,
      get file() { return st.file; },
      get page() { return st.page; },
      get pages() { return st.n; },
    };
  }

  Object.assign(api, { del, openPdf, loadPdfjs, pane });
})(typeof window !== "undefined" ? window : globalThis);

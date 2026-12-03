// Flag Error for the tool windows (Directional Survey, Geology), sent the way
// the Lab's own Flag Error is: a description, the reading's details and a
// picture, turned into an issue on the project's tracker by /api/flag.
//
//   F2CFlag.open({ details: () => ({...}), picture: () => Promise<dataURL|null>,
//                  file: () => File | Blob (with .name) | null })
//   F2CFlag.upload(blob, name) -> {id, name, bytes}     (the Lab's Flag Error uses it too)
//
// details() gives what the issue lists (tool, file, UWI, counts, the
// reading's warnings as notes); picture() what the window shows, or null.
// Folder paths never leave the computer: only file names are sent, and any
// path typed into the description is cut down to its drive and folders.
//
// The file itself (the report, log or table the flag is about) can go with it,
// up to 4 MB. It is NOT put on the tracker, which is public: it is kept
// privately at frac2csv-flags.vercel.app, and the issue names it by its id.
(function () {
  "use strict";
  const REPORTER = "Carmine";
  const ENDPOINT = (location.hostname === "127.0.0.1" || location.hostname === "localhost")
    ? "https://carmines-lab.vercel.app/api/flag" : "/api/flag";
  const FILES = "https://frac2csv-flags.vercel.app/api/upload";
  const MAX_FILE = 4000000;
  const $ = id => document.getElementById(id);
  const size = n => n >= 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB";

  // the file to the private store -> {id, name, bytes}
  async function upload(blob, name) {
    const r = await fetch(FILES + "?name=" + encodeURIComponent(String(name || "file").split(/[\\/]/).pop()),
                          { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "the file could not be attached (" + r.status + ")");
    return j;
  }
  const attachedLine = a => `${a.name} (${size(a.bytes)}), kept privately at frac2csv-flags.vercel.app, id ${a.id}`;

  // the same scrubbing as the Lab's (shareablePath / scrubPaths in index.html)
  function shareablePath(p) {
    const s = String(p || "");
    let m;
    if (/^\/(private\/|tmp\/|var\/folders\/)/.test(s) || /\\(Temp|AppData)\\/i.test(s)) return s.split(/[\\/]/).pop();
    if ((m = s.match(/^\/Volumes\/(.+)$/))) return m[1];
    if ((m = s.match(/^\/Users\/[^/]+(?:\/(.*))?$/))) return "~/" + (m[1] || "");
    if ((m = s.match(/^[A-Za-z]:\\Users\\[^\\]+(?:\\(.*))?$/))) return "~\\" + (m[1] || "");
    return s;
  }
  function scrub(text) {
    const ROOT = "(?:\\/(?:Users|Volumes|private|tmp|var\\/folders)\\/|\\b[A-Za-z]:\\\\)";
    return String(text)
      .replace(new RegExp(ROOT + "[^|\\n]*?\\.pdf\\b", "gi"), shareablePath)
      .replace(new RegExp(ROOT + "[^\\s|]+", "g"), shareablePath);
  }
  const body = obj => JSON.stringify(obj, (k, v) => (typeof v === "string" && k !== "screenshot" ? scrub(v) : v));

  function build() {
    if ($("f2cf-back")) return;
    const css = document.createElement("style");
    css.textContent = `
      #f2cf-back { position:fixed; inset:0; z-index:210; background:rgba(10,14,20,.45); display:flex; align-items:center; justify-content:center; padding:16px; }
      #f2cf-back[hidden] { display:none; }
      #f2cf { width:min(520px, 100%); background:var(--panel, #fff); color:var(--ink, #16212a); border:1px solid var(--line, #d0d7de);
              border-radius:10px; box-shadow:0 12px 40px rgba(0,0,0,.25); font:14px/1.45 -apple-system, "Segoe UI", Roboto, sans-serif; }
      #f2cf .h { display:flex; align-items:center; padding:12px 16px; border-bottom:1px solid var(--line, #d0d7de); font-weight:600; }
      #f2cf .h span { flex:1; }
      #f2cf .h button { border:0; background:none; font-size:20px; line-height:1; cursor:pointer; color:inherit; }
      #f2cf .b { padding:14px 16px; display:grid; gap:8px; }
      #f2cf label { font-size:12.5px; font-weight:600; color:var(--mut, #5a6872); }
      #f2cf textarea { font:inherit; min-height:110px; resize:vertical; padding:8px; border:1px solid var(--line, #d0d7de); border-radius:6px; background:var(--bg, #fff); color:inherit; }
      #f2cf .note { font-size:12.5px; color:var(--mut, #5a6872); }
      #f2cf .att { display:flex; gap:8px; align-items:center; font-weight:400; color:var(--ink, #16212a); font-size:13px; }
      #f2cf .att[hidden] { display:none; }
      #f2cf .f { display:flex; gap:8px; align-items:center; justify-content:flex-end; padding:0 16px 14px; }
      #f2cf .f span { flex:1; font-size:12.5px; }
      #f2cf .f a { color:var(--carmine, #b42318); }
      #f2cf .go { background:var(--carmine, #b42318); border:1px solid var(--carmine, #b42318); color:#fff; border-radius:6px; padding:6px 14px; cursor:pointer; font:600 13px inherit; }
      #f2cf .go:disabled { opacity:.5; cursor:default; }`;
    document.head.append(css);
    const back = document.createElement("div");
    back.id = "f2cf-back";
    back.hidden = true;
    back.innerHTML = `
      <div id="f2cf" role="dialog" aria-modal="true" aria-labelledby="f2cf-t">
        <div class="h"><span id="f2cf-t">Flag an error</span><button type="button" id="f2cf-x" title="Close">&times;</button></div>
        <div class="b">
          <label for="f2cf-desc">What looks wrong?</label>
          <textarea id="f2cf-desc" spellcheck="true" placeholder="e.g. the inclination column was read as azimuth"></textarea>
          <div class="note" id="f2cf-what"></div>
          <label class="att" id="f2cf-attrow" hidden><input type="checkbox" id="f2cf-attach" checked> <span id="f2cf-attname"></span></label>
        </div>
        <div class="f"><span id="f2cf-status" aria-live="polite"></span><button type="button" class="go" id="f2cf-send">Send report</button></div>
      </div>`;
    document.body.append(back);
    $("f2cf-x").addEventListener("click", () => { back.hidden = true; });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && !back.hidden) back.hidden = true; });
  }

  let current = null, picture = null, file = null;
  async function open(o) {
    build();
    current = o;
    picture = null;
    file = null;
    try { file = o.file ? await o.file() : null; } catch (e) { file = null; }
    const row = $("f2cf-attrow"), box = $("f2cf-attach");
    row.hidden = !file;
    if (file) {
      const big = file.size > MAX_FILE;
      box.checked = !big;
      box.disabled = big;
      $("f2cf-attname").textContent = big
        ? `${file.name} is ${size(file.size)}: too large to attach (up to 4 MB).`
        : `Attach ${file.name} (${size(file.size)}). It is kept privately, not on the public tracker.`;
    }
    $("f2cf-status").textContent = "";
    $("f2cf-back").hidden = false;
    $("f2cf-desc").focus();
    $("f2cf-what").textContent = "Attached: the reading's details" + (o.picture ? " and a picture of this window" : "") + ".";
    try { picture = o.picture ? await o.picture() : null; } catch (e) { picture = null; }
    if (o.picture && !picture) $("f2cf-what").textContent = "Attached: the reading's details.";
  }

  async function send() {
    const desc = $("f2cf-desc").value.trim();
    if (!desc) { $("f2cf-status").textContent = "Please describe the problem."; return; }
    const btn = $("f2cf-send");
    btn.disabled = true;
    $("f2cf-status").textContent = "Sending…";
    const details = { ...(current && current.details ? current.details() : {}),
                      userAgent: navigator.userAgent, platform: navigator.platform };
    if (file && $("f2cf-attach").checked && !$("f2cf-attach").disabled) {
      $("f2cf-status").textContent = "Attaching " + file.name + "…";
      try { details.attached_file = attachedLine(await upload(file, file.name)); }
      catch (e) { $("f2cf-status").textContent = "The file could not be attached: " + e.message + ". Untick it to send without it."; btn.disabled = false; return; }
      $("f2cf-status").textContent = "Sending…";
    }
    let last = null;
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        const r = await fetch(ENDPOINT, { method: "POST", headers: { "Content-Type": "application/json" },
          body: body({ description: desc, reporter: REPORTER, diagnostics: details, screenshot: picture }) });
        const out = await r.json().catch(() => ({}));
        if (!r.ok) { const e = new Error(out.error || ("HTTP " + r.status)); e.status = r.status; throw e; }
        $("f2cf-status").innerHTML = out.url ? `Sent: <a href="${out.url}" target="_blank" rel="noopener">report #${out.number}</a>` : "Sent. Thank you.";
        $("f2cf-desc").value = "";
        last = null;
        setTimeout(() => { $("f2cf-back").hidden = true; }, 2500);
        break;
      } catch (e) {
        last = e;
        if ((e.status && e.status < 500) || attempt === 3) break;
        $("f2cf-status").textContent = `Service unavailable, trying again (${attempt} of 2)…`;
        await new Promise(res => setTimeout(res, 1500 * attempt));
      }
    }
    if (last) {
      const down = !last.status || last.status >= 500;
      $("f2cf-status").textContent = down
        ? `The report could not reach the tracker (${last.message}). It is still here: press Send again in a minute.`
        : "Could not send: " + last.message;
    }
    btn.disabled = false;
  }
  document.addEventListener("click", e => { if (e.target && e.target.id === "f2cf-send") send(); });

  // a picture of some of the window's SVG drawings, with their page styles
  // copied onto them (an SVG on its own loses the page's stylesheet)
  const PROPS = ["fill", "fill-opacity", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity", "opacity",
                 "font-size", "font-family", "font-weight", "text-anchor", "dominant-baseline", "visibility", "display"];
  async function svgPicture(svgs, title) {
    svgs = svgs.filter(s => s && s.getBoundingClientRect().width > 0);
    if (!svgs.length) return null;
    const scale = 2, pad = 12, head = title ? 28 : 0;
    const boxes = svgs.map(s => s.getBoundingClientRect());
    const W = Math.max(...boxes.map(b => b.width)) + 2 * pad;
    const H = boxes.reduce((h, b) => h + b.height + pad, pad + head);
    const cv = document.createElement("canvas");
    cv.width = Math.round(W * scale); cv.height = Math.round(H * scale);
    const ctx = cv.getContext("2d");
    ctx.scale(scale, scale);
    ctx.fillStyle = getComputedStyle(document.body).backgroundColor || "#fff";
    ctx.fillRect(0, 0, W, H);
    if (title) { ctx.fillStyle = getComputedStyle(document.body).color || "#000"; ctx.font = "600 13px sans-serif"; ctx.fillText(title, pad, pad + 14); }
    let y = pad + head;
    for (let i = 0; i < svgs.length; i++) {
      const src = svgs[i], copy = src.cloneNode(true), b = boxes[i];
      const a = [src, ...src.querySelectorAll("*")], c = [copy, ...copy.querySelectorAll("*")];
      a.forEach((el, k) => {
        const cs = getComputedStyle(el);
        c[k].setAttribute("style", PROPS.map(p => `${p}:${cs.getPropertyValue(p)}`).join(";"));
      });
      copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      copy.setAttribute("width", b.width); copy.setAttribute("height", b.height);
      const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: "image/svg+xml" }));
      try {
        const img = await new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = url; });
        ctx.drawImage(img, pad, y, b.width, b.height);
      } finally { URL.revokeObjectURL(url); }
      y += b.height + pad;
    }
    return cv.toDataURL("image/png");
  }

  window.F2CFlag = { open, svgPicture, scrub, upload, attachedLine, size, MAX_FILE };
})();

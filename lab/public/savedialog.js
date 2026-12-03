// Save as: one window for every tool's saves. The Lab's exports, a log's LAS
// and picture, and the Survey and Geology CSVs all ask here for the file's
// name and the folder it goes in.
//
//   F2CSave.ask({tool, title, name, exts, folder, many, note}) -> {name, folder} | null
//       name   the suggested name: the file's own name, its extension included,
//              or without one when exts lists the extensions written (".csv",
//              ".xlsx": one name, a file of each)
//       folder where it would go (the file's own folder); the last folder used
//              with this tool is offered first
//       many   a batch: no name asked (each file keeps its own), and an empty
//              folder means "beside each file"
//       placeholder  what an empty folder means, when not that (a file dropped
//              on a window has no folder of its own: it goes to Downloads)
//   F2CSave.write({folder, name, text | bytes, mime}) -> where it was written
//
// In the desktop app the folder is typed or picked with Browse… (the
// computer's own folder window), and a file already there is pointed out
// before it is replaced. In a browser there is no folder to choose: the file
// goes to the browser's downloads under the name given.
(function () {
  "use strict";
  const LS = "f2c.saveFolder.";
  let local = null;
  async function isLocal() {
    if (local === null) {
      try {
        const r = await fetch("/api/local-info");
        local = r.ok && !!(await r.json()).local;
      } catch (e) { local = false; }
    }
    return local;
  }
  const recall = tool => { try { return localStorage.getItem(LS + tool) || ""; } catch (e) { return ""; } };
  const keep = (tool, folder) => { try { localStorage.setItem(LS + tool, folder); } catch (e) { /* private mode */ } };
  const $ = id => document.getElementById(id);
  const esc = v => String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  function build() {
    if ($("f2cs-back")) return;
    const css = document.createElement("style");
    css.textContent = `
      #f2cs-back { position:fixed; inset:0; z-index:200; background:rgba(10,14,20,.45); display:flex; align-items:center; justify-content:center; padding:16px; }
      #f2cs-back[hidden] { display:none; }
      #f2cs { width:min(520px, 100%); background:var(--panel, #fff); color:var(--ink, #16212a); border:1px solid var(--line, #d0d7de);
              border-radius:10px; box-shadow:0 12px 40px rgba(0,0,0,.25); font:14px/1.45 -apple-system, "Segoe UI", Roboto, sans-serif; }
      #f2cs .h { display:flex; align-items:center; gap:8px; padding:12px 16px; border-bottom:1px solid var(--line, #d0d7de); font-weight:600; }
      #f2cs .h span { flex:1; }
      #f2cs .h button { border:0; background:none; font-size:20px; line-height:1; cursor:pointer; color:inherit; }
      #f2cs .b { padding:14px 16px; display:grid; gap:12px; }
      #f2cs label { display:grid; gap:4px; font-size:12.5px; font-weight:600; color:var(--mut, #5a6872); }
      #f2cs .row { display:flex; gap:8px; }
      #f2cs input[type=text] { flex:1; min-width:0; font:13.5px ui-monospace, Menlo, Consolas, monospace; padding:7px 9px; border:1px solid var(--line, #d0d7de);
              border-radius:6px; background:var(--bg, #fff); color:inherit; }
      #f2cs .note { font-size:12.5px; color:var(--mut, #5a6872); }
      #f2cs .warn { font-size:12.5px; color:#9a6a00; }
      #f2cs .bad { font-size:12.5px; color:var(--carmine, #b42318); }
      #f2cs .f { display:flex; gap:8px; justify-content:flex-end; padding:0 16px 14px; }
      #f2cs .btn2 { border:1px solid var(--line, #d0d7de); background:var(--panel, #fff); color:inherit; border-radius:6px; padding:6px 14px; cursor:pointer; font:600 13px inherit; }
      #f2cs .btn2.go { background:var(--carmine, #b42318); border-color:var(--carmine, #b42318); color:#fff; }
      #f2cs .btn2:disabled { opacity:.5; cursor:default; }`;
    document.head.append(css);
    const back = document.createElement("div");
    back.id = "f2cs-back";
    back.hidden = true;
    back.innerHTML = `
      <div id="f2cs" role="dialog" aria-modal="true" aria-labelledby="f2cs-title">
        <div class="h"><span id="f2cs-title">Save</span><button type="button" id="f2cs-x" title="Cancel">&times;</button></div>
        <div class="b">
          <label id="f2cs-namebox">File name
            <input type="text" id="f2cs-name" spellcheck="false" autocomplete="off"></label>
          <div class="note" id="f2cs-files"></div>
          <label id="f2cs-folderbox">Folder
            <span class="row"><input type="text" id="f2cs-folder" spellcheck="false" autocomplete="off">
            <button type="button" class="btn2" id="f2cs-browse">Browse…</button></span></label>
          <div class="note" id="f2cs-note"></div>
          <div class="warn" id="f2cs-warn"></div>
        </div>
        <div class="f"><button type="button" class="btn2" id="f2cs-cancel">Cancel</button>
          <button type="button" class="btn2 go" id="f2cs-go">Save</button></div>
      </div>`;
    document.body.append(back);
  }

  let pending = null, checkSeq = 0;
  function files(o) {
    const n = $("f2cs-name").value.trim();
    return o.exts && o.exts.length ? o.exts.map(x => n + x) : [n];
  }
  async function check(o) {
    const my = ++checkSeq, warn = $("f2cs-warn");
    warn.textContent = "";
    $("f2cs-go").disabled = !o.many && !$("f2cs-name").value.trim();
    if (o.exts && o.exts.length && !o.many) $("f2cs-files").textContent = "Writes " + files(o).join(" and ");
    if (!(await isLocal()) || o.many) return;
    const folder = $("f2cs-folder").value.trim();
    if (!folder) return;
    const there = [];
    for (const n of files(o)) {
      try {
        const r = await (await fetch("/api/save-check?folder=" + encodeURIComponent(folder) + "&name=" + encodeURIComponent(n))).json();
        if (my !== checkSeq) return;
        if (r.exists) there.push(n);
        if (r.writable === false) { warn.className = "bad"; warn.textContent = "That folder cannot be written to. Choose another."; return; }
      } catch (e) { return; }
    }
    warn.className = "warn";
    warn.textContent = there.length ? `${there.join(" and ")} ${there.length > 1 ? "are" : "is"} already there and will be replaced.` : "";
  }

  async function ask(o) {
    build();
    const desk = await isLocal();
    $("f2cs-title").textContent = o.title || "Save";
    $("f2cs-namebox").hidden = !!o.many;
    $("f2cs-name").value = o.many ? "" : (o.name || "");
    $("f2cs-files").textContent = "";
    $("f2cs-folderbox").hidden = !desk;
    $("f2cs-folder").value = desk ? (recall(o.tool) || o.folder || "") : "";
    $("f2cs-folder").placeholder = o.placeholder != null ? o.placeholder : (o.many ? "Beside each file" : "");
    $("f2cs-note").textContent = o.note || (desk ? (o.many ? "Each file keeps its own name. Leave the folder empty to save each beside its own file." : "")
                                                 : "Your browser saves the file to its downloads.");
    $("f2cs-back").hidden = false;
    const nameBox = $("f2cs-name");
    if (!o.many) {
      nameBox.focus();
      // select the name without its extension, so typing replaces just the name
      const dot = (o.exts && o.exts.length) ? -1 : nameBox.value.lastIndexOf(".");
      nameBox.setSelectionRange(0, dot > 0 ? dot : nameBox.value.length);
    }
    check(o);
    return new Promise(resolve => {
      const done = v => {
        $("f2cs-back").hidden = true;
        for (const [id, ev, fn] of handlers) $(id).removeEventListener(ev, fn);
        pending = null;
        resolve(v);
      };
      const go = () => {
        const name = $("f2cs-name").value.trim().replace(/[\\/:*?"<>|]+/g, "-");
        if (!o.many && !name) return;
        const folder = desk ? $("f2cs-folder").value.trim() : "";
        if (desk && folder) keep(o.tool, folder);
        done({ name, folder });
      };
      const browse = async () => {
        try {
          const r = await (await fetch("/api/pick-folder")).json();
          if (r.path) { $("f2cs-folder").value = r.path; check(o); }
        } catch (e) { /* the folder can still be typed */ }
      };
      const key = e => { if (e.key === "Enter") go(); if (e.key === "Escape") done(null); };
      const recheck = () => check(o);
      const handlers = [["f2cs-go", "click", go], ["f2cs-cancel", "click", () => done(null)], ["f2cs-x", "click", () => done(null)],
                        ["f2cs-browse", "click", browse], ["f2cs-name", "input", recheck], ["f2cs-folder", "input", recheck],
                        ["f2cs-name", "keydown", key], ["f2cs-folder", "keydown", key]];
      for (const [id, ev, fn] of handlers) $(id).addEventListener(ev, fn);
      pending = done;
    });
  }

  function b64(bytes) {
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  }
  async function write(o) {
    if (await isLocal()) {
      const body = { folder: o.folder, destFolder: o.folder, name: o.name };
      if (o.bytes) body.b64 = b64(o.bytes instanceof Uint8Array ? o.bytes : new Uint8Array(o.bytes));
      else body.text = o.text;
      const r = await fetch("/api/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      let j = {};
      try { j = await r.json(); } catch (e) { /* no body */ }
      if (!r.ok) throw new Error(j.error || "save failed");
      return j.written;
    }
    const blob = o.bytes ? new Blob([o.bytes], { type: o.mime || "application/octet-stream" })
                         : new Blob([o.text], { type: o.mime || "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = o.name;
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    return o.name;
  }

  // a file's name without its folder or extension: what a save is named after
  function stem(name) {
    return String(name || "").split(/[\\/]/).pop().replace(/\.[^.]+$/, "") || "export";
  }

  window.F2CSave = { ask, write, isLocal, stem, escape: esc };
})();

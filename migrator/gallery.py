"""
Interactive Visual HTML Review Dashboard Generator (`cleanup_review.html`)
--------------------------------------------------------------------------
Creates a zero-server, lazy-paginated browser gallery so users can visually
review quarantined screenshots, receipts, documents, memes, and side-by-side
visual duplicates on their computer monitor and rescue any keepers.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote


def _file_url(path_str: str) -> str:
    p = Path(path_str).resolve().as_posix()
    return "file:///" + quote(p, safe="/:")


def generate_review_html(quar_dir: Path, out_html: Path) -> Path:
    manifest_path = quar_dir / "restore_manifest.json"
    summary_path = quar_dir / "triage_summary.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else []
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {
        "kept_in_ready_for_iphone_count": 0,
        "kept_in_ready_for_iphone_gb": 0,
        "quarantined_total_count": 0,
        "quarantined_total_gb": 0,
    }

    items_js = [
        {
            "c": m["category"],
            "a": m["album"],
            "n": m["filename"],
            "u": _file_url(m["quarantine_path"]),
            "r": m["quarantine_rel"],
            "sz": round(m["size_bytes"] / 1024, 1),
            "wh": f'{m["width"]}x{m["height"]}' if m["width"] else "",
            "why": m["reason"],
            "dup": _file_url(m["duplicate_of"]) if m.get("duplicate_of") else "",
            "vid": Path(m["filename"]).suffix.lower() in {".mp4", ".mov", ".m4v", ".3gp"},
        }
        for m in manifest
    ]

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Android → iPhone Migration — Quarantined Media Reviewer</title>
<style>
  :root {{
    --bg: #0f172a; --panel: #1e293b; --border: #334155;
    --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; --green: #22c55e;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); }}
  header {{
    position: sticky; top: 0; z-index: 20; background: rgba(15, 23, 42, 0.95);
    backdrop-filter: blur(8px); border-bottom: 1px solid var(--border); padding: 14px 22px;
  }}
  .top-row {{ display: flex; flex-wrap: wrap; gap: 14px; align-items: center; justify-content: space-between; }}
  h1 {{ font-size: 18px; margin: 0; }}
  .stats {{ font-size: 13px; color: var(--muted); margin-top: 4px; }}
  .stats b {{ color: var(--green); }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }}
  .tab {{
    background: var(--panel); border: 1px solid var(--border); color: var(--text);
    padding: 7px 12px; border-radius: 8px; cursor: pointer; font-size: 13px;
  }}
  .tab.active {{ background: var(--accent); color: #0f172a; border-color: var(--accent); font-weight: 600; }}
  .controls {{ display: flex; gap: 10px; align-items: center; margin-top: 10px; flex-wrap: wrap; }}
  input[type="search"] {{
    background: var(--panel); border: 1px solid var(--border); color: var(--text);
    padding: 7px 12px; border-radius: 6px; width: 260px; font-size: 13px;
  }}
  button.btn {{
    background: var(--green); color: #052e16; border: none; padding: 7px 14px;
    border-radius: 6px; font-weight: 600; cursor: pointer; font-size: 13px;
  }}
  button.btn.sec {{ background: var(--panel); color: var(--text); border: 1px solid var(--border); }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 14px; padding: 20px; }}
  .card {{
    background: var(--panel); border: 2px solid var(--border); border-radius: 10px;
    overflow: hidden; display: flex; flex-direction: column;
  }}
  .card.selected {{ border-color: var(--green); box-shadow: 0 0 0 2px rgba(34,197,94,0.35); }}
  .thumb-wrap {{
    width: 100%; height: 190px; background: #020617; display: flex;
    align-items: center; justify-content: center; overflow: hidden; cursor: zoom-in;
  }}
  .thumb-wrap img, .thumb-wrap video {{ width: 100%; height: 100%; object-fit: contain; }}
  .meta {{ padding: 9px 10px; font-size: 11.5px; line-height: 1.4; flex: 1; }}
  .fname {{ font-weight: 600; word-break: break-all; color: #e2e8f0; }}
  .sub {{ color: var(--muted); margin-top: 3px; }}
  .actions {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 7px 10px; border-top: 1px solid var(--border); background: rgba(0,0,0,0.2);
  }}
  label.rescue-lbl {{ display: flex; align-items: center; gap: 6px; font-size: 12px; cursor: pointer; color: var(--green); font-weight: 600; }}
  .pager {{ display: flex; justify-content: center; gap: 10px; padding: 10px 20px 30px; align-items: center; }}
  #modal {{
    display: none; position: fixed; inset: 0; z-index: 100; background: rgba(0,0,0,0.9);
    align-items: center; justify-content: center; gap: 24px; padding: 30px;
  }}
  #modal.open {{ display: flex; }}
  .modal-box {{ max-width: 46vw; max-height: 88vh; text-align: center; }}
  .modal-box img, .modal-box video {{ max-width: 100%; max-height: 78vh; border-radius: 8px; }}
  .modal-cap {{ margin-top: 8px; font-size: 13px; color: #cbd5e1; }}
</style>
</head>
<body>
<header>
  <div class="top-row">
    <div>
      <h1>Quarantined Junk & Duplicate Reviewer (Saved Locally, Excluded from iPhone)</h1>
      <div class="stats">
        Clean & ready for iPhone: <b>{summary['kept_in_ready_for_iphone_count']} files ({summary['kept_in_ready_for_iphone_gb']} GB)</b>
        &nbsp;·&nbsp; Quarantined locally: <b>{summary['quarantined_total_count']} files ({summary['quarantined_total_gb']} GB)</b>
      </div>
    </div>
    <div>
      <button class="btn" onclick="exportRescueList()">Download Rescue List (<span id="selCount">0</span> selected)</button>
    </div>
  </div>
  <div class="tabs" id="tabs"></div>
  <div class="controls">
    <input type="search" id="search" placeholder="Filter by filename, album, or reason..." oninput="resetPage()">
    <button class="btn sec" onclick="selectPage()">Select All on Page</button>
    <button class="btn sec" onclick="clearSelection()">Clear Selection</button>
    <span id="pageInfo" style="font-size:13px; color:var(--muted);"></span>
  </div>
</header>
<div class="grid" id="grid"></div>
<div class="pager">
  <button class="btn sec" onclick="prevPage()">← Previous</button>
  <span id="pagerLbl" style="font-size:13px;"></span>
  <button class="btn sec" onclick="nextPage()">Next →</button>
</div>
<div id="modal" onclick="closeModal()">
  <div class="modal-box" id="modalMain"></div>
  <div class="modal-box" id="modalDup" style="display:none;"></div>
</div>
<script>
const ITEMS = {json.dumps(items_js)};
const PAGE_SIZE = 160;
let activeCat = "ALL", page = 0;
const selected = new Set();
const catCounts = {{}};
for (const it of ITEMS) catCounts[it.c] = (catCounts[it.c] || 0) + 1;
const cats = ["ALL", ...Object.keys(catCounts).sort()];

function renderTabs() {{
  const el = document.getElementById("tabs"); el.innerHTML = "";
  for (const c of cats) {{
    const b = document.createElement("button");
    b.className = "tab" + (c === activeCat ? " active" : "");
    const cnt = c === "ALL" ? ITEMS.length : catCounts[c];
    b.textContent = `${{c.replace(/^\\d+_/, "").replaceAll("_", " ")}} (${{cnt}})`;
    b.onclick = () => {{ activeCat = c; page = 0; renderTabs(); renderGrid(); }};
    el.appendChild(b);
  }}
}}
function filteredItems() {{
  const q = document.getElementById("search").value.trim().toLowerCase();
  return ITEMS.filter(it => (activeCat === "ALL" || it.c === activeCat) &&
    (!q || it.n.toLowerCase().includes(q) || it.a.toLowerCase().includes(q) || it.why.toLowerCase().includes(q)));
}}
function renderGrid() {{
  const list = filteredItems();
  const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  if (page >= totalPages) page = totalPages - 1;
  const slice = list.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  document.getElementById("pageInfo").textContent = `Showing ${{slice.length}} of ${{list.length}} items`;
  document.getElementById("pagerLbl").textContent = `Page ${{page + 1}} of ${{totalPages}}`;
  document.getElementById("selCount").textContent = selected.size;
  const grid = document.getElementById("grid"); grid.innerHTML = "";
  for (const it of slice) {{
    const card = document.createElement("div");
    card.className = "card" + (selected.has(it.r) ? " selected" : "");
    const tw = document.createElement("div"); tw.className = "thumb-wrap"; tw.onclick = () => openModal(it);
    tw.innerHTML = it.vid ? `<video src="${{it.u}}" preload="metadata" muted></video>` : `<img src="${{it.u}}" loading="lazy" alt="">`;
    const meta = document.createElement("div"); meta.className = "meta";
    meta.innerHTML = `<div class="fname">${{it.n}}</div><div class="sub">[${{it.a}}] ${{it.wh}} · ${{it.sz}} KB</div><div class="sub">${{it.why}}</div>`;
    const act = document.createElement("div"); act.className = "actions";
    const lbl = document.createElement("label"); lbl.className = "rescue-lbl";
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = selected.has(it.r);
    cb.onchange = () => {{ if (cb.checked) selected.add(it.r); else selected.delete(it.r); card.classList.toggle("selected", cb.checked); document.getElementById("selCount").textContent = selected.size; }};
    lbl.appendChild(cb); lbl.appendChild(document.createTextNode("Keep / Rescue"));
    act.appendChild(lbl); card.appendChild(tw); card.appendChild(meta); card.appendChild(act); grid.appendChild(card);
  }}
}}
function resetPage() {{ page = 0; renderGrid(); }}
function prevPage() {{ if (page > 0) {{ page--; renderGrid(); window.scrollTo(0, 0); }} }}
function nextPage() {{ page++; renderGrid(); window.scrollTo(0, 0); }}
function selectPage() {{ for (const it of filteredItems().slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)) selected.add(it.r); renderGrid(); }}
function clearSelection() {{ selected.clear(); renderGrid(); }}
function openModal(it) {{
  const m = document.getElementById("modal"), main = document.getElementById("modalMain"), dup = document.getElementById("modalDup");
  main.innerHTML = (it.vid ? `<video src="${{it.u}}" controls autoplay></video>` : `<img src="${{it.u}}">`) + `<div class="modal-cap"><b>Quarantined:</b> ${{it.n}} (${{it.wh}}, ${{it.sz}} KB)<br>${{it.why}}</div>`;
  if (it.dup) {{ dup.style.display = "block"; dup.innerHTML = `<img src="${{it.dup}}"><div class="modal-cap"><b>Kept Master Copy</b></div>`; }} else dup.style.display = "none";
  m.classList.add("open");
}}
function closeModal() {{ document.getElementById("modal").classList.remove("open"); document.getElementById("modalMain").innerHTML = ""; }}
function exportRescueList() {{
  if (!selected.size) {{ alert("Check 'Keep / Rescue' on items you want restored first!"); return; }}
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([Array.from(selected).join("\\n")], {{type: "text/plain"}}));
  a.download = "rescue_selected.txt"; a.click();
}}
renderTabs(); renderGrid();
</script>
</body>
</html>
"""
    out_html.write_text(html, encoding="utf-8")
    return out_html

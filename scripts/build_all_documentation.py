"""Build a single self-contained HTML bundle of all project documentation."""

from __future__ import annotations

import hashlib
import html
import re
import subprocess
from datetime import date
from pathlib import Path

import mistune

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ALL_DOCUMENTATION.html"

try:
    HEAD = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
except Exception:                                                # noqa: BLE001
    HEAD = "working tree"

root_docs = [ROOT / n for n in (
    "README.md", "BLUEPRINT.md", "DATA_ADDITION_SPEC.md", "MANIFEST.md")]
other_md = (
    sorted((ROOT / "configs").rglob("*.md"))
    + sorted((ROOT / "docs").rglob("*.md"))
    + sorted((ROOT / "reports").rglob("*.md")))
md_files = [p for p in root_docs + other_md if p.is_file() and p != OUT]
html_files = [p for p in sorted((ROOT / "docs").rglob("*.html"))
              + sorted((ROOT / "reports").rglob("*.html")) if p.is_file()]


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def group(p: Path) -> str:
    r = rel(p)
    if "/" not in r:
        return "Root"
    return r.split("/", 1)[0]


def unique(files: list[Path]) -> tuple[list[str], dict[str, dict]]:
    order: list[str] = []
    seen: dict[str, dict] = {}
    for p in files:
        h = sha(p)
        if h not in seen:
            seen[h] = {"paths": [], "path": p,
                       "text": p.read_text(encoding="utf-8", errors="replace")}
            order.append(h)
        seen[h]["paths"].append(rel(p))
    return order, seen


md_order, md_unique = unique(md_files)
html_order, html_unique = unique(html_files)
path_to_id: dict[str, str] = {}
for i, h in enumerate(md_order, 1):
    for p in md_unique[h]["paths"]:
        path_to_id[p] = f"doc-{i:03d}"
for j, h in enumerate(html_order, len(md_order) + 1):
    for p in html_unique[h]["paths"]:
        path_to_id[p] = f"doc-{j:03d}"

md = mistune.create_markdown(
    escape=True, plugins=["table", "strikethrough", "url", "task_lists"])
HREF_RE = re.compile(r'href="([^"]*)"')
SRC_RE = re.compile(r'src="([^"]*)"')


def rewrite_links(body: str, source: Path) -> str:
    def href_repl(m):
        val = html.unescape(m.group(1))
        if val.startswith(("http://", "https://", "mailto:", "#", "data:")):
            return m.group(0)
        path, _, anchor = val.partition("#")
        if not path:
            return m.group(0)
        if path.lower().endswith((".md", ".html")):
            target = (source.parent / path).resolve()
            try:
                key = target.relative_to(ROOT).as_posix()
            except ValueError:
                return m.group(0)
            if key in path_to_id:
                suffix = f"#{anchor}" if anchor else ""
                return f'href="#{path_to_id[key]}{suffix}"'
        try:
            target = (source.parent / path).resolve()
            key = target.relative_to(ROOT).as_posix()
            if target.exists():
                return f'href="{html.escape(key, quote=True)}"'
        except (ValueError, OSError):
            pass
        return m.group(0)

    def src_repl(m):
        val = html.unescape(m.group(1))
        if val.startswith(("http://", "https://", "data:")):
            return m.group(0)
        try:
            target = (source.parent / val).resolve()
            key = target.relative_to(ROOT).as_posix()
            if target.exists():
                return f'src="{html.escape(key, quote=True)}"'
        except (ValueError, OSError):
            pass
        return m.group(0)

    return SRC_RE.sub(src_repl, HREF_RE.sub(href_repl, body))


sections: list[str] = []
toc: list[str] = []
for i, h in enumerate(md_order, 1):
    rec = md_unique[h]
    sid = f"doc-{i:03d}"
    title = rec["paths"][0]
    aliases = rec["paths"][1:]
    alias_html = ""
    if aliases:
        alias_html = ('<p class="aliases"><strong>همچنین در:</strong> '
                      + " · ".join(f"<code>{html.escape(a)}</code>"
                                   for a in aliases) + "</p>")
    rendered = rewrite_links(md(rec["text"]), rec["path"])
    sections.append(f'''<details class="doc" id="{sid}">
<summary><span class="num">{i:03d}</span><span class="ptitle">{html.escape(title)}</span><span class="grp">{html.escape(group(rec["path"]))}</span></summary>
<div class="docbody">{alias_html}<article>{rendered}</article></div>
</details>''')
    toc.append(f'<li data-search="{html.escape((title+" "+" ".join(aliases)).lower())}"><a href="#{sid}"><span>{i:03d}</span> {html.escape(title)}</a></li>')

for j, h in enumerate(html_order, len(md_order) + 1):
    rec = html_unique[h]
    sid = f"doc-{j:03d}"
    title = rec["paths"][0]
    aliases = rec["paths"][1:]
    alias_html = ""
    if aliases:
        alias_html = ('<p class="aliases"><strong>همچنین در:</strong> '
                      + " · ".join(f"<code>{html.escape(a)}</code>"
                                   for a in aliases) + "</p>")
    sections.append(f'''<details class="doc html-source" id="{sid}">
<summary><span class="num">{j:03d}</span><span class="ptitle">{html.escape(title)}</span><span class="grp">HTML</span></summary>
<div class="docbody">{alias_html}<p class="note">متن کامل سند HTML مستقل در ادامه آمده است.</p><pre><code>{html.escape(rec["text"])}</code></pre></div>
</details>''')
    toc.append(f'<li data-search="{html.escape((title+" "+" ".join(aliases)).lower())}"><a href="#{sid}"><span>{j:03d}</span> {html.escape(title)}</a></li>')

doc = f'''<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ALL DOCUMENTATION — TSE Research</title>
<style>
:root{{--bg:#0f1115;--panel:#171a20;--panel2:#1c2028;--text:#e6e7eb;--muted:#a7adba;--line:#2a2f3a;--accent:#7aa2f7;--accent2:#9ece6a}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--text);font-family:Tahoma,Arial,sans-serif;line-height:1.7;font-size:14px}}
a{{color:var(--accent);text-decoration:none}} a:hover{{text-decoration:underline}}
.layout{{display:grid;grid-template-columns:320px 1fr;min-height:100vh}}
aside{{position:sticky;top:0;height:100vh;overflow:auto;background:var(--panel);border-left:1px solid var(--line);padding:16px}}
main{{padding:24px 30px 80px;max-width:1200px}}
h1{{font-size:22px;margin:0 0 6px}} h2{{font-size:18px;margin:26px 0 10px;border-bottom:1px solid var(--line);padding-bottom:6px}} h3{{font-size:16px;margin:18px 0 8px}}
.lead{{color:var(--muted);margin:0 0 16px}}
.bar{{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 22px}}
button,input{{font:inherit;background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:7px 10px}}
button{{cursor:pointer}} button:hover{{border-color:var(--accent)}}
input{{width:100%;margin-bottom:10px}}
.toc{{list-style:none;padding:0;margin:0;font-size:12.5px}}
.toc li{{padding:3px 0;border-bottom:1px dotted var(--line)}}
.toc a span{{color:var(--muted);font-family:monospace;margin-left:6px}}
.doc{{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin:10px 0;overflow:hidden}}
.doc>summary{{cursor:pointer;padding:11px 14px;background:var(--panel2);display:flex;gap:10px;align-items:center}}
.doc>summary::-webkit-details-marker{{display:none}}
.num{{font-family:monospace;color:var(--accent2);font-size:12px}}
.ptitle{{flex:1;font-family:monospace;color:var(--text);word-break:break-all}}
.grp{{color:var(--muted);font-size:11px;border:1px solid var(--line);border-radius:20px;padding:1px 8px}}
.docbody{{padding:14px 18px 22px;border-top:1px solid var(--line)}}
article table{{border-collapse:collapse;width:100%;margin:12px 0;display:block;overflow:auto}}
article th,article td{{border:1px solid var(--line);padding:6px 9px;text-align:right;vertical-align:top}}
article th{{background:var(--panel2)}}
article pre,pre{{background:#0b0d11;border:1px solid var(--line);border-radius:8px;padding:12px;overflow:auto;direction:ltr;text-align:left}}
article code{{font-family:Consolas,monospace;color:#c9d1d9}}
article blockquote{{border-right:3px solid var(--accent);margin:10px 0;padding:6px 12px;background:var(--panel2);color:var(--muted)}}
.aliases,.note{{color:var(--muted);font-size:12.5px}}
.cover{{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:18px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-top:12px}}
.kpi{{background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:10px}}
.kpi b{{display:block;color:var(--accent2);font-size:16px}}
@media(max-width:900px){{.layout{{grid-template-columns:1fr}}aside{{position:static;height:auto;border-left:0;border-bottom:1px solid var(--line)}}main{{padding:18px}}}}
</style>
</head>
<body>
<div class="layout">
<aside>
<h1>مستندات TSE</h1>
<p class="lead">یک فایل، تمام مستندات متنی و HTML پروژه</p>
<input id="q" placeholder="جستجو در فهرست...">
<div class="bar"><button id="expand">باز کردن همه</button><button id="collapse">بستن همه</button></div>
<ul class="toc" id="toc">{''.join(toc)}</ul>
</aside>
<main>
<div class="cover">
<h1>ALL DOCUMENTATION — TSE Research</h1>
<p class="lead">تولیدشده در {date.today().isoformat()} از کامیت <code>{HEAD}</code>. منابع اصلی همان فایل های داخل مخزناند؛ این نسخه فقط یک بستهٔ خواندنی و قابلجستجو است.</p>
<div class="kpis">
<div class="kpi"><b>{len(md_order)}</b> سند Markdown یکتا</div>
<div class="kpi"><b>{len(html_order)}</b> سند HTML یکتا</div>
<div class="kpi"><b>{len(md_files)}</b> مسیر Markdown منبع</div>
<div class="kpi"><b>{len(html_files)}</b> مسیر HTML منبع</div>
</div>
<p class="note">اسنادی که محتوای یکسان داشتند، یکبار آمدهاند و مسیر های تکراریشان در بالای همان بخش فهرست شدهاند. لینک های داخلی به اسناد موجود در همین فایل بازنویسی شدند.</p>
</div>
{''.join(sections)}
</main>
</div>
<script>
const q=document.getElementById('q');
q.addEventListener('input',()=>{{
 const v=q.value.trim().toLowerCase();
 document.querySelectorAll('#toc li').forEach(li=>li.hidden=!!v && !li.dataset.search.includes(v));
}});
document.getElementById('expand').onclick=()=>document.querySelectorAll('details.doc').forEach(d=>d.open=true);
document.getElementById('collapse').onclick=()=>document.querySelectorAll('details.doc').forEach(d=>d.open=false);
document.querySelectorAll('details.doc').forEach((d,i)=>{{if(i<3)d.open=true;}});
document.querySelectorAll('a[href^="#doc-"]').forEach(a=>a.addEventListener('click',()=>{{
 const t=document.querySelector(a.getAttribute('href'));
 if(t){{t.open=true;setTimeout(()=>t.scrollIntoView({{behavior:'smooth',block:'start'}}),30);}}
}}));
</script>
</body>
</html>'''
OUT.write_text(doc, encoding="utf-8")
print(OUT)
print("md_unique", len(md_order), "html_unique", len(html_order),
      "md_paths", len(md_files), "html_paths", len(html_files),
      "size", OUT.stat().st_size)

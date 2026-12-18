#!/usr/bin/env python3
"""Build the illustrative documentation assets for discord-intel.

Renders HTML/CSS/SVG pages with headless Google Chrome into PNG and GIF files.
All visuals are illustrative and use fictional demo data.

Usage: python3 build.py            # builds everything into ../
Requires: Google Chrome (or set CHROME_BIN) and ffmpeg (or set FFMPEG_BIN).
"""
import os
import shutil
import subprocess

SRC = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(SRC)
HTML = os.path.join(SRC, "html")
FRAMES = os.path.join(SRC, "frames")
CHROME = (
    os.environ.get("CHROME_BIN")
    or shutil.which("google-chrome")
    or shutil.which("chromium")
    or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
)
FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
if not FFMPEG:
    raise SystemExit("ffmpeg not found; install ffmpeg or set FFMPEG_BIN.")
os.makedirs(HTML, exist_ok=True)

# Simple Icons v16.41.0 discord.svg (CC0 1.0), viewBox 0 0 24 24.
with open(os.path.join(SRC, "brand/simple-icons-discord.svg"), encoding="utf-8") as handle:
    _discord_icon = handle.read()
SI = {
    "discord": _discord_icon.split('d="')[1].split('"')[0],
}

IC = {
 "server": '<rect x="3" y="4" width="18" height="6.5" rx="2"/><rect x="3" y="13.5" width="18" height="6.5" rx="2"/><path d="M7 7.25h.01M7 16.75h.01"/>',
 "bot": '<path d="M12 3v3M5 8h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2zM9 13h.01M15 13h.01"/>',
 "plug": '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>',
 "doc": '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/>',
 "lock": '<rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5M12 15v2"/>',
 "shield": '<path d="M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6z"/><path d="m9 12 2 2 4-4"/>',
 "db": '<path d="M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
 "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
 "send": '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4z"/>',
 "chart": '<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>',
 "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
 "globe": '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.4 3.4 5.3 3.4 8.5s-1 6.1-3.4 8.5c-2.4-2.4-3.4-5.3-3.4-8.5s1-6.1 3.4-8.5z"/>',
 "gauge": '<path d="M4 16a8 8 0 1 1 16 0M12 16l4-5M7 19.5h10"/>',
 "layers": '<path d="m12 3 9 5-9 5-9-5zM3 13l9 5 9-5"/>',
 "wave": '<circle cx="8" cy="12" r="2"/><path d="M13 7.5a6 6 0 0 1 0 9M16.5 4.5a10.5 10.5 0 0 1 0 15"/>',
 "arrow": '<path d="M5 12h14m-5-5 5 5-5 5"/>',
}
def ic(n, s=22, sw=1.7):
    return f'<svg class="ic" width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round">{IC[n]}</svg>'
def si(n, s=22):
    return f'<svg class="ic" width="{s}" height="{s}" viewBox="0 0 24 24" fill="currentColor"><path d="{SI[n]}"/></svg>'

# ------------------------------------------------------------------ per-project config
def k(t): return f'<i class="k">{t}</i>'
def s_(t): return f'<i class="s">{t}</i>'
def n_(t): return f'<i class="n">{t}</i>'
def c_(t): return f'<i class="c">{t}</i>'

# ------------------------------------------------------------------ config
C = dict(
title="Discord Intel",
tag="Outbound Discord webhook delivery and <span style=\"white-space:nowrap\">read-only</span> server inspection.",
chips=["Webhook client", "Rate limits & dedup", "Post-log reports", "Read-only inventory"],
a="#7b86ff", b="#b08cff", bg1="#0c0e1d", bg2="#141733", ink="#0b0d24",
flow_title="Deliver once. Log everything. Inspect read-only.",
nodes=[("Your code", "Embed or message payload", "bot"), ("Webhook delivery", "HTTPS · retry · Retry-After", "dc"),
       ("Rate limit + dedup", "Persistent SQLite state", "gauge"), ("Post log", "Append-only outcomes", "db"), ("Report / inventory", "Read-only · redacted", "eye")],
lp_title="mock delivery", lp_tag="loopback demo",
lp=[(0, c_("# synthetic payload · webhook URL comes from your env (never shown)")),
    (0, "{"), (0, f'  {k(chr(34)+"channel"+chr(34))}: {s_(chr(34)+"status"+chr(34))},'),
    (0, f'  {k(chr(34)+"embed"+chr(34))}: {{ {k(chr(34)+"title"+chr(34))}: {s_(chr(34)+"Example status notice"+chr(34))}, {k(chr(34)+"color"+chr(34))}: {n_("5793266")} }}'),
    (0, "}"), (1, ""),
    (1, f'attempt 1  → {n_("429")}  Retry-After: 1s'), (1, f'attempt 2  → {n_("204")}  delivered'),
    (2, f'resend      → {s_("duplicate")}  skipped (content hash claimed)'),
    (2, f'burst       → {s_("rate_limited")}  channel window full')],
rp_title="discord-intel report", rp_tag="--format json",
rp=[(3, c_("// append-only post log, aggregated read-only")),
    (3, "{"), (3, f'  {k(chr(34)+"channel"+chr(34))}: {s_(chr(34)+"status"+chr(34))},'),
    (3, f'  {k(chr(34)+"posted"+chr(34))}: {n_("2")}, {k(chr(34)+"duplicate"+chr(34))}: {n_("1")},'),
    (3, f'  {k(chr(34)+"rate_limited"+chr(34))}: {n_("1")}, {k(chr(34)+"failed"+chr(34))}: {n_("1")}'),
    (3, "}"), (4, ""),
    (4, c_("// inventory: GET-only, tokens and IDs redacted")),
    (4, "{"), (4, f'  {k(chr(34)+"guild"+chr(34))}: {s_(chr(34)+"[redacted]"+chr(34))},'),
    (4, f'  {k(chr(34)+"channels"+chr(34))}: {n_("6")}, {k(chr(34)+"roles"+chr(34))}: {n_("4")},'),
    (4, f'  {k(chr(34)+"webhook_url"+chr(34))}: {s_(chr(34)+"[redacted]"+chr(34))}'),
    (4, "}")],
foot="Illustrative visual · fictional demo data · Discord mark: Simple Icons (CC0); not affiliated with or endorsed by Discord")

# ------------------------------------------------------------------ marks
def mark_inner():
    a = C["a"]
    return (
        f'<rect x="96" y="150" width="168" height="212" rx="34" fill="none" stroke="{a}" stroke-opacity=".6" stroke-width="14"/>'
        f'<path d="M168 256H408M340 196l68 60-68 60" fill="none" stroke="url(#mg)" stroke-width="34" stroke-linecap="round" stroke-linejoin="round"/>'
    )
def mark_svg(size, tile=True):
    defs = f'<defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{C["a"]}"/><stop offset="1" stop-color="{C["b"]}"/></linearGradient><linearGradient id="tg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{C["bg2"]}"/><stop offset="1" stop-color="{C["bg1"]}"/></linearGradient></defs>'
    t = '<rect width="512" height="512" rx="112" fill="url(#tg)"/><rect x="2" y="2" width="508" height="508" rx="110" fill="none" stroke="#fff" stroke-opacity=".10" stroke-width="4"/>' if tile else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 512 512">{defs}{t}{mark_inner()}</svg>'

def motif():
    a = C["a"]
    hooks = "".join(f'<g transform="translate(330,{y})"><rect width="200" height="76" rx="18" fill="#12163a" stroke="{a}" stroke-opacity=".5"/><text x="22" y="34" fill="#e6e8ff" font-size="21" font-weight="580">#{n}</text><rect x="22" y="48" width="{w}" height="14" rx="7" fill="{col}" fill-opacity=".9"/><text x="{22+w/2}" y="59" text-anchor="middle" fill="#0b0d24" font-size="12" font-weight="700">{st}</text></g>' for y,n,st,w,col in [(120,"status","204 posted",100,"#7ee0a8"),(232,"alerts","duplicate",92,a),(344,"reports","429 → retry",110,"#f5c26b")])
    arrows = "".join(f'<path d="M190 280C250 280 270 {y+38} 326 {y+38}" stroke="{a}" stroke-opacity=".6" stroke-width="3" fill="none"/><path d="M318 {y+31}l10 7-10 7" stroke="{a}" stroke-width="3" fill="none" stroke-linecap="round"/>' for y in (120,232,344))
    return f'<rect x="40" y="200" width="150" height="160" rx="30" fill="#12163a" stroke="url(#mg)" stroke-width="3"/><text x="115" y="272" text-anchor="middle" fill="#e6e8ff" font-size="22" font-weight="620">client</text><text x="115" y="300" text-anchor="middle" fill="#9aa0d6" font-size="16">SQLite state</text>{arrows}{hooks}'

# ------------------------------------------------------------------ pages
FONT = "@font-face{font-family:Geist;src:url('../fonts/geist-latin-wght-normal.woff2') format('woff2');font-weight:100 900}"
BASE = FONT + """
*{box-sizing:border-box;margin:0;padding:0}
html,body{overflow:hidden}
body{font-family:Geist,ui-sans-serif,system-ui,sans-serif;color:#eef2fb;-webkit-font-smoothing:antialiased;letter-spacing:-.01em}
.mono,.code{font-family:ui-monospace,'SF Mono',Menlo,monospace}
"""
def bgcss(w, h):
    return f"""body{{width:{w}px;height:{h}px;background:radial-gradient({w*.55}px {h*.8}px at 80% 45%,{C['a']}2e,transparent 70%),radial-gradient({w*.5}px {h*.7}px at 85% 100%,{C['b']}26,transparent 70%),linear-gradient(135deg,{C['bg2']},{C['bg1']} 70%);position:relative}}
body:before{{content:"";position:absolute;inset:0;background-image:linear-gradient(#8ab7c9 1px,transparent 1px),linear-gradient(90deg,#8ab7c9 1px,transparent 1px);background-size:48px 48px;opacity:.045}}"""

def hero(w, h, u, tscale):
    chips = "".join(f'<span>{t}</span>' for t in C["chips"])
    return f"""<!doctype html><meta charset=utf-8><style>{BASE}{bgcss(w,h)}
.wrap{{position:absolute;left:{110*u}px;top:0;bottom:0;width:{(w-110*u)*0.54}px;display:flex;flex-direction:column;justify-content:center;gap:{26*u}px}}
.mk{{width:{84*u}px;height:{84*u}px}}
h1{{font-size:{104*u*tscale}px;line-height:1.0;font-weight:680;letter-spacing:-.035em;background:linear-gradient(100deg,#fff 30%,{C['a']});-webkit-background-clip:text;color:transparent}}
p{{font-size:{34*u*tscale}px;line-height:1.28;color:#b8c3dc;font-weight:420;max-width:{(w-110*u)*0.52}px;text-wrap:balance}}
.chips{{display:flex;flex-wrap:wrap;gap:{10*u}px}}
.chips span{{font-size:{18*u}px;padding:{6*u}px {14*u}px;border-radius:99px;border:1px solid {C['a']}55;color:#d9e6fb;background:#ffffff0a;font-weight:500}}
.art{{position:absolute;right:{70*u}px;top:50%;width:{560*u}px;height:{560*u}px;margin-top:{-280*u}px}}
.art svg{{width:100%;height:100%;font-family:Geist,sans-serif}}
.chips.hide{{display:none}}
</style><body>
<div class=wrap><div class=mk>{mark_svg(84*u)}</div><h1>{C['title']}</h1><p>{C['tag']}</p><div class="chips {'hide' if tscale>1 else ''}">{chips}</div></div>
<div class=art><svg viewBox="0 0 560 560"><defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{C['a']}"/><stop offset="1" stop-color="{C['b']}"/></linearGradient></defs>{motif()}</svg></div>
</body>"""

def icon_page():
    return f"<!doctype html><meta charset=utf-8><style>*{{margin:0}}html,body{{width:512px;height:512px;background:transparent;overflow:hidden}}</style><body>{mark_svg(512)}</body>"

def workflow_page():
    nodes = C["nodes"]
    N = len(nodes)
    ncards = ""
    for i, (t, sub, icn) in enumerate(nodes):
        icon_html = si("discord", 26) if icn == "dc" else ic(icn, 26)
        arrow = f'<div class="arr" data-s="{i+1}">{ic("arrow",26)}</div>' if i < N-1 else ""
        ncards += f'<div class="node" data-i="{i}"><div class="ni">{icon_html}</div><div class="nt">{t}</div><div class="ns">{sub}</div></div>{arrow}'
    def panel(title, tag, lines):
        body = "".join(f'<div class="ln" data-s="{st}">{t or "&nbsp;"}</div>' for st, t in lines)
        return f'<div class="panel"><div class="ph"><i></i><i></i><i></i><b>{title}</b><em>{tag}</em></div><pre class="code">{body}</pre></div>'
    mx = N  # final step
    return f"""<!doctype html><meta charset=utf-8><style>{BASE}{bgcss(1600,900)}
.hd{{position:absolute;left:70px;right:70px;top:46px;display:flex;align-items:center;gap:20px}}
.hd .m{{width:56px;height:56px}} .hd b{{font-size:30px;font-weight:650;letter-spacing:-.02em}} .hd span{{font-size:25px;color:#9fb0cf;margin-left:6px}}
.hd .pill{{margin-left:auto;font-size:17px;padding:7px 16px;border:1px solid {C['a']}55;border-radius:99px;color:#cfe0f7;background:#ffffff0a}}
.flow{{position:absolute;left:70px;right:70px;top:140px;height:200px;display:flex;align-items:center}}
.node{{flex:1;height:190px;border-radius:22px;background:#ffffff08;border:1px solid #ffffff1f;padding:22px 20px;display:flex;flex-direction:column;gap:8px;transition:none;opacity:.55}}
.node .ni{{width:50px;height:50px;border-radius:14px;display:grid;place-items:center;color:{C['a']};background:{C['a']}18;border:1px solid {C['a']}44;margin-bottom:6px}}
.node .nt{{font-size:24px;font-weight:620;letter-spacing:-.015em}} .node .ns{{font-size:16.5px;color:#a3b2cc;line-height:1.35}}
.node.on{{opacity:1;background:{C['a']}1c;border-color:{C['a']};box-shadow:0 0 0 4px {C['a']}22,0 18px 50px -18px {C['a']}88}}
.node.done{{opacity:1}}
.arr{{width:52px;display:grid;place-items:center;color:{C['a']};opacity:0}}
.arr.v{{opacity:.85}}
.panels{{position:absolute;left:70px;right:70px;top:372px;bottom:96px;display:grid;grid-template-columns:1fr 1fr;gap:26px}}
.panel{{border-radius:20px;background:#070b16f2;border:1px solid #ffffff1a;overflow:hidden;display:flex;flex-direction:column}}
.ph{{display:flex;align-items:center;gap:8px;padding:14px 20px;border-bottom:1px solid #ffffff12;background:#ffffff08}}
.ph i{{width:12px;height:12px;border-radius:50%;background:#ffffff26}} .ph b{{margin-left:10px;font-size:17px;font-weight:600;color:#e3ecfb}} .ph em{{margin-left:auto;font-style:normal;font-size:15px;color:{C['a']}}}
pre{{padding:16px 22px;font-size:16.5px;line-height:1.5;color:#d7e0f1;white-space:pre;overflow:hidden}}
.ln{{visibility:hidden;min-height:1.5em}} .ln.v{{visibility:visible}}
.k{{color:#9bbcff;font-style:normal}} .s{{color:#9be3b5;font-style:normal}} .n{{color:#ffcf8a;font-style:normal}} .c{{color:#6f80a0;font-style:normal}}
.ft{{position:absolute;left:70px;right:70px;bottom:36px;font-size:16.5px;color:#8798b8;display:flex;justify-content:space-between}}
</style><body>
<div class=hd><div class=m>{mark_svg(56)}</div><b>{C['title']}</b><span>{C['flow_title']}</span><div class=pill>illustrative · fictional data</div></div>
<div class=flow>{ncards}</div>
<div class=panels>{panel(C['lp_title'], C['lp_tag'], C['lp'])}{panel(C['rp_title'], C['rp_tag'], C['rp'])}</div>
<div class=ft><span>{C['foot']}</span></div>
<script>
const N={N}, MX={mx};
const q=new URLSearchParams(location.hash.slice(1)); const s=q.has('s')?+q.get('s'):MX;
document.querySelectorAll('.ln').forEach(e=>{{if(+e.dataset.s<=s)e.classList.add('v')}});
document.querySelectorAll('.node').forEach(e=>{{const i=+e.dataset.i; if(s>=MX)e.classList.add('done'); else if(i===s)e.classList.add('on'); else if(i<s)e.classList.add('done');}});
document.querySelectorAll('.arr').forEach(e=>{{if(+e.dataset.s<=s)e.classList.add('v')}});
</script></body>"""
# ------------------------------------------------------------------ render
def shot(html_name, out, w, h, frag=""):
    # headless Chrome screenshot; window height padded to avoid the viewport shrink quirk
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
           "--allow-file-access-from-files", "--default-background-color=00000000",
           f"--window-size={w},{h}", f"--screenshot={out}", f"file://{os.path.join(HTML, html_name)}{frag}"]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)

def write(name, html):
    with open(os.path.join(HTML, name), "w", encoding="utf-8") as handle:
        handle.write(html)

def main():
    write("banner.html", hero(1600, 800, 1.0, 1.0))
    write("social-preview.html", hero(1280, 640, 0.8, 1.12))
    write("icon.html", icon_page())
    write("workflow.html", workflow_page())
    shot("banner.html", f"{OUT}/banner.png", 1600, 800)
    shot("social-preview.html", f"{OUT}/social-preview.png", 1280, 640)
    shot("icon.html", f"{OUT}/icon.png", 512, 512)
    shot("workflow.html", f"{OUT}/workflow.png", 1600, 900)
    with open(os.path.join(SRC, "brand/mark.svg"), "w", encoding="utf-8") as handle:
        handle.write(mark_svg(512))
    # demo.gif: silent loop, stepping through the workflow
    os.makedirs(FRAMES, exist_ok=True)
    nsteps = len(C["nodes"]) + 1
    for i in range(nsteps):
        shot("workflow.html", f"{FRAMES}/f{i:02d}.png", 1600, 900, f"#s={i}")
    # each step 1.1s, final step held 2.6s
    lst = os.path.join(FRAMES, "list.txt")
    with open(lst, "w") as f:
        for i in range(nsteps):
            f.write(f"file 'f{i:02d}.png'\nduration {2.6 if i==nsteps-1 else 1.1}\n")
        f.write(f"file 'f{nsteps-1:02d}.png'\n")
    pal = os.path.join(FRAMES, "pal.png")
    vf = "scale=960:-1:flags=lanczos"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-i", lst, "-vf", f"{vf},palettegen=max_colors=96", pal], check=True)
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-i", lst, "-i", pal, "-lavfi", f"{vf}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4", "-loop", "0", f"{OUT}/demo.gif"], check=True)
    shutil.rmtree(FRAMES)
    for f in ("banner.png", "social-preview.png", "icon.png", "workflow.png", "demo.gif"):
        print(f, os.path.getsize(os.path.join(OUT, f)))

if __name__ == "__main__":
    main()

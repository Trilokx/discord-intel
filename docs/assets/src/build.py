#!/usr/bin/env python3
"""Build the illustrative documentation assets for discord-intel.

Renders HTML/CSS/SVG pages with headless Google Chrome into PNG and GIF files.
All visuals are illustrative and use fictional demo data.

Project selection: the output folder's basename is used when it matches a known
showcase project (discord-intel, omni-scraper-mcp or telegram-listener). This
repository keeps the sources in docs/assets/src, so an unrecognized folder name
such as docs/assets falls back to discord-intel; set SHOWCASE_PROJECT to
override it explicitly.

Usage: python3 build.py            # builds everything into ../
Requires: Google Chrome/Chromium (or set CHROME_BIN) and ffmpeg (or set
FFMPEG_BIN).
"""

import os
import shutil
import subprocess

SRC = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(SRC)
KEY = os.environ.get("SHOWCASE_PROJECT") or os.path.basename(OUT)
if KEY not in ("discord-intel", "omni-scraper-mcp", "telegram-listener"):
    KEY = "discord-intel"
HTML = os.path.join(SRC, "html")
FRAMES = os.path.join(SRC, "frames")
CHROME = (
    os.environ.get("CHROME_BIN")
    or shutil.which("google-chrome")
    or shutil.which("chromium")
    or shutil.which("chrome")
    or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
)
FFMPEG = (
    os.environ.get("FFMPEG_BIN")
    or shutil.which("ffmpeg")
    or "/opt/homebrew/bin/ffmpeg"
)
if not (os.path.isfile(CHROME) or shutil.which(CHROME)):
    raise SystemExit("Google Chrome/Chromium not found; install it or set CHROME_BIN.")
if not (os.path.isfile(FFMPEG) or shutil.which(FFMPEG)):
    raise SystemExit("ffmpeg not found; install ffmpeg or set FFMPEG_BIN.")
os.makedirs(HTML, exist_ok=True)


def _icon_path(filename):
    """Return the SVG path data for a bundled Simple Icons (CC0 1.0) glyph."""
    path = os.path.join(SRC, "brand", filename)
    with open(path, encoding="utf-8") as handle:
        return handle.read().split('d="')[1].split('"')[0]


# Simple Icons v16.41.0 glyphs, viewBox 0 0 24 24.
SI = {
    "telegram": _icon_path("simple-icons-telegram.svg") if KEY == "telegram-listener" else "",
    "discord": _icon_path("simple-icons-discord.svg") if KEY == "discord-intel" else "",
}

BRAND = {"telegram-listener": "#26A5E4", "discord-intel": "#5865F2"}.get(KEY, "")
GLYPH = {"telegram-listener": ("telegram", 15.0), "discord-intel": ("discord", 16.5)}.get(KEY)


def glyph(cx, cy, px, color=None, op=1):
    """Simple Icons glyph (viewBox 24) centred at cx,cy with total size px."""
    sc = px / 24.0
    return (
        f'<path transform="translate({cx-12*sc:.2f},{cy-12*sc:.2f}) scale({sc:.4f})" '
        f'd="{SI[GLYPH[0]]}" fill="{color or BRAND}" fill-opacity="{op}"/>'
    )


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
    return (
        f'<svg class="ic" width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="{sw}" stroke-linecap="round" '
        f'stroke-linejoin="round">{IC[n]}</svg>'
    )


def si(n, s=22):
    return (
        f'<svg class="ic" width="{s}" height="{s}" viewBox="0 0 24 24" '
        f'fill="{BRAND}"><path d="{SI[n]}"/></svg>'
    )


# ------------------------------------------------------------------ config
def k(t):
    return f'<i class="k">{t}</i>'


def s_(t):
    return f'<i class="s">{t}</i>'


def n_(t):
    return f'<i class="n">{t}</i>'


def c_(t):
    return f'<i class="c">{t}</i>'


Q = chr(34)
CFG = {
    "omni-scraper-mcp": dict(
        title="Omni Scraper MCP",
        tag='One local MCP server for <span style="white-space:nowrap">multi-source</span> research and data collection.',
        chips=["MCP stdio server", "14 stable tools", "Normalized evidence", "MIT"],
        a="#4de1ff", b="#8b6cff", bg1="#0b1020", bg2="#11182b", ink="#04121c",
        flow_title="One local server. Many sources. One evidence schema.",
        nodes=[("MCP client", "Agent calls a tool", "bot"), ("Omni Scraper MCP", "Local stdio server", "server"),
               ("Connectors", "Web · dev · papers · news · markets", "plug"), ("Evidence schema", "NormalizedDocument + dedup", "doc")],
        lp_title="tools/call", lp_tag="request",
        lp=[(0, c_("// 1 · MCP client sends a tool call over stdio")), (0, "{"),
            (1, f'  {k(Q + "method" + Q)}: {s_(Q + "tools/call" + Q)},'),
            (1, f'  {k(Q + "params" + Q)}: {{'),
            (1, f'    {k(Q + "name" + Q)}: {s_(Q + "run_omni_scraper" + Q)},'),
            (1, f'    {k(Q + "arguments" + Q)}: {{'),
            (1, f'      {k(Q + "query" + Q)}: {s_(Q + "model context protocol" + Q)},'),
            (2, f'      {k(Q + "sources" + Q)}: [{s_(Q + "hackernews" + Q)}, {s_(Q + "arxiv" + Q)}, {s_(Q + "github" + Q)}]'),
            (2, "    }"), (2, "  }"), (2, "}"),
            (2, ""), (2, c_("// 2 · connectors fetch in parallel; failures stay per-source")),
            (2, c_("//    keys are read from the environment, never from the call"))],
        rp_title="result · evidence", rp_tag="NormalizedDocument",
        rp=[(3, "{"), (3, f'  {k(Q + "documents" + Q)}: [{{'),
            (3, f'    {k(Q + "id" + Q)}: {s_(Q + "hackernews:0000001" + Q)},'),
            (3, f'    {k(Q + "source" + Q)}: {s_(Q + "hackernews" + Q)},'),
            (3, f'    {k(Q + "title" + Q)}: {s_(Q + "Example: building a local MCP server" + Q)},'),
            (3, f'    {k(Q + "url" + Q)}: {s_(Q + "https://example.invalid/hn/0000001" + Q)},'),
            (3, f'    {k(Q + "timestamp" + Q)}: {s_(Q + "2026-01-01T12:00:00Z" + Q)},'),
            (4, f'    {k(Q + "metrics" + Q)}: {{ {k(Q + "engagement" + Q)}: {n_("120.0")} }},'),
            (4, f'    {k(Q + "raw_metadata" + Q)}: {{ {k(Q + "points" + Q)}: {n_("100")} }}'),
            (4, "  }],"),
            (4, f'  {k(Q + "errors" + Q)}: [{{ {k(Q + "source" + Q)}: {s_(Q + "github" + Q)}, {k(Q + "retryable" + Q)}: {n_("true")} }}]'),
            (4, "}")],
        foot="Illustrative visual · fictional demo data · example.invalid URLs · no provider endorsement implied",
    ),
    "telegram-listener": dict(
        title="Telegram Listener",
        tag="Authenticated Telegram ingest, a durable pipeline and MCP access for the channels you choose.",
        chips=["MTProto gateway", "Authenticated webhooks", "Retention controls", "MCP server"],
        a="#26A5E4", b="#7aa2ff", bg1="#0a111b", bg2="#0f1a29", ink="#04131f",
        flow_title="From channel message to agent-readable briefing.",
        nodes=[("MTProto gateway", "One user session · 127.0.0.1", "tg"), ("Authenticated ingest", "Bearer-token webhook", "lock"),
               ("Intel pipeline", "Dedup · stories · scoring", "layers"), ("Retention", "Scheduled cleanup", "clock"), ("MCP server", "stdio · agent tools", "bot")],
        lp_title="POST /ingest", lp_tag="gateway → pipeline",
        lp=[(0, c_("# 1 · gateway receives a live event from a monitored channel")),
            (1, c_("# 2 · forwards it as an authenticated webhook")),
            (1, "POST /ingest HTTP/1.1"), (1, f'Authorization: Bearer {s_("••••••••")}'), (1, ""),
            (1, "{"),
            (1, f'  {k(Q + "source_id" + Q)}: {s_(Q + "demo-channel-01" + Q)},'),
            (1, f'  {k(Q + "message_hash" + Q)}: {s_(Q + "9f2c…e41a" + Q)},'),
            (1, f'  {k(Q + "text" + Q)}: {s_(Q + "Example: release notes for v1.2 are live" + Q)},'),
            (1, f'  {k(Q + "sent_at" + Q)}: {s_(Q + "2026-01-01T12:00:00Z" + Q)}'),
            (1, "}"), (2, ""),
            (2, c_("# 3 · dedup on (source_id, message_hash) → story → score")),
            (3, c_("# 4 · daily cleanup ages out old messages per retention config"))],
        rp_title="briefing_draft", rp_tag="MCP tool result",
        rp=[(4, c_("// 5 · agent reads the result through the MCP server")),
            (4, "{"), (4, f'  {k(Q + "group" + Q)}: {s_(Q + "demo-group" + Q)},'),
            (4, f'  {k(Q + "stories" + Q)}: [{{'),
            (4, f'    {k(Q + "headline" + Q)}: {s_(Q + "Example: v1.2 release announced" + Q)},'),
            (4, f'    {k(Q + "sources" + Q)}: {n_("2")}, {k(Q + "duplicates_merged" + Q)}: {n_("1")},'),
            (4, f'    {k(Q + "score" + Q)}: {n_("0.82")}'),
            (4, "  }],"),
            (4, f'  {k(Q + "retention_days" + Q)}: {n_("30")}'),
            (4, "}")],
        foot="Illustrative visual · fictional demo data · Telegram mark: Simple Icons (CC0); not affiliated with or endorsed by Telegram",
    ),
    "discord-intel": dict(
        title="Discord Intel",
        tag='Outbound Discord webhook delivery and <span style="white-space:nowrap">read-only</span> server inspection.',
        chips=["Webhook client", "Rate limits & dedup", "Post-log reports", "Read-only inventory"],
        a="#7b86ff", b="#b08cff", bg1="#0c0e1d", bg2="#141733", ink="#0b0d24",
        flow_title="Deliver once. Log everything. Inspect read-only.",
        nodes=[("Your code", "Embed or message payload", "bot"), ("Webhook delivery", "HTTPS · retry · Retry-After", "dc"),
               ("Rate limit + dedup", "Persistent SQLite state", "gauge"), ("Post log", "Append-only outcomes", "db"), ("Report / inventory", "Read-only · redacted", "eye")],
        lp_title="mock delivery", lp_tag="loopback demo",
        lp=[(0, c_("# synthetic payload · webhook URL comes from your env (never shown)")),
            (0, "{"), (0, f'  {k(Q + "channel" + Q)}: {s_(Q + "status" + Q)},'),
            (0, f'  {k(Q + "embed" + Q)}: {{ {k(Q + "title" + Q)}: {s_(Q + "Example status notice" + Q)}, {k(Q + "color" + Q)}: {n_("5793266")} }}'),
            (0, "}"), (1, ""),
            (1, f'attempt 1  → {n_("429")}  Retry-After: 1s'), (1, f'attempt 2  → {n_("204")}  delivered'),
            (2, f'resend      → {s_("duplicate")}  skipped (content hash claimed)'),
            (2, f'burst       → {s_("rate_limited")}  channel window full')],
        rp_title="discord-intel report", rp_tag="--format json",
        rp=[(3, c_("// append-only post log, aggregated read-only")),
            (3, "{"), (3, f'  {k(Q + "channel" + Q)}: {s_(Q + "status" + Q)},'),
            (3, f'  {k(Q + "posted" + Q)}: {n_("2")}, {k(Q + "duplicate" + Q)}: {n_("1")},'),
            (3, f'  {k(Q + "rate_limited" + Q)}: {n_("1")}, {k(Q + "failed" + Q)}: {n_("1")}'),
            (3, "}"), (4, ""),
            (4, c_("// inventory: GET-only, tokens and IDs redacted")),
            (4, "{"), (4, f'  {k(Q + "guild" + Q)}: {s_(Q + "[redacted]" + Q)},'),
            (4, f'  {k(Q + "channels" + Q)}: {n_("6")}, {k(Q + "roles" + Q)}: {n_("4")},'),
            (4, f'  {k(Q + "webhook_url" + Q)}: {s_(Q + "[redacted]" + Q)}'),
            (4, "}")],
        foot="Illustrative visual · fictional demo data · Discord mark: Simple Icons (CC0); not affiliated with or endorsed by Discord",
    ),
}
C = CFG[KEY]


# ------------------------------------------------------------------ marks
def mark_inner():
    a = C["a"]
    if KEY == "omni-scraper-mcp":
        pts = [(256, 96), (98, 168), (128, 372), (384, 372), (414, 168)]
        sp = "".join(
            f'<path d="M256 256L{x} {y}" stroke="{a}" stroke-opacity=".55" '
            f'stroke-width="10" stroke-linecap="round"/>'
            for x, y in pts
        )
        nd = "".join(f'<circle cx="{x}" cy="{y}" r="22" fill="{a}"/>' for x, y in pts)
        return (
            f'{sp}{nd}<circle cx="256" cy="256" r="52" fill="url(#mg)"/>'
            f'<circle cx="256" cy="256" r="52" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="4"/>'
        )
    if KEY in ("telegram-listener", "discord-intel"):
        glow = (
            f'<radialGradient id="gl" cx=".5" cy=".5" r=".5">'
            f'<stop offset="0" stop-color="{BRAND}" stop-opacity=".38"/>'
            f'<stop offset="1" stop-color="{BRAND}" stop-opacity="0"/></radialGradient>'
            f'<circle cx="256" cy="256" r="250" fill="url(#gl)"/>'
        )
        return glow + glyph(256, 256, 24 * GLYPH[1])
    return (
        f'<rect x="96" y="150" width="168" height="212" rx="34" fill="none" stroke="{a}" stroke-opacity=".6" stroke-width="14"/>'
        f'<path d="M168 256H408M340 196l68 60-68 60" fill="none" stroke="url(#mg)" stroke-width="34" stroke-linecap="round" stroke-linejoin="round"/>'
    )


def mark_svg(size, tile=True):
    defs = (
        f'<defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{C["a"]}"/><stop offset="1" stop-color="{C["b"]}"/></linearGradient>'
        f'<linearGradient id="tg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{C["bg2"]}"/><stop offset="1" stop-color="{C["bg1"]}"/></linearGradient></defs>'
    )
    t = (
        '<rect width="512" height="512" rx="112" fill="url(#tg)"/>'
        '<rect x="2" y="2" width="508" height="508" rx="110" fill="none" stroke="#fff" stroke-opacity=".10" stroke-width="4"/>'
        if tile
        else ""
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 512 512">'
        f'{defs}{t}{mark_inner()}</svg>'
    )


def motif():
    a, b = C["a"], C["b"]
    if KEY == "omni-scraper-mcp":
        pts = [(280, 60, "web"), (90, 170, "dev"), (130, 400, "papers"), (430, 400, "news"), (470, 170, "markets")]
        links = "".join(
            f'<path d="M280 280L{x} {y}" stroke="{a}" stroke-opacity=".4" stroke-width="2.5"/>'
            for x, y, _ in pts
        )
        labels = "".join(
            f'<g><rect x="{x-62}" y="{y-24}" width="124" height="48" rx="14" fill="#0e1628" '
            f'stroke="{a}" stroke-opacity=".5"/>'
            f'<text x="{x}" y="{y+7}" text-anchor="middle" fill="#dff8ff" font-size="21" font-weight="560">{t}</text></g>'
            for x, y, t in pts
        )
        core = (
            f'<circle cx="280" cy="280" r="150" fill="url(#hg)"/>'
            f'<circle cx="280" cy="280" r="58" fill="url(#mg)"/>'
            f'<circle cx="280" cy="280" r="58" fill="none" stroke="#fff" stroke-opacity=".3" stroke-width="3"/>'
            f'<text x="280" y="288" text-anchor="middle" fill="{C["ink"]}" font-size="22" font-weight="700">MCP</text>'
        )
        return (
            f'<defs><radialGradient id="hg"><stop offset="0" stop-color="{a}" stop-opacity=".35"/>'
            f'<stop offset="1" stop-color="{b}" stop-opacity="0"/></radialGradient></defs>{links}{core}{labels}'
        )
    if KEY == "telegram-listener":
        arcs = "".join(
            f'<path d="M{100+r*0.7071:.1f} {280-r*0.7071:.1f} A{r} {r} 0 0 1 '
            f'{100+r*0.7071:.1f} {280+r*0.7071:.1f}" fill="none" stroke="{a}" '
            f'stroke-width="5" stroke-opacity="{o}" stroke-linecap="round"/>'
            for r, o in [(70, .9), (130, .55), (190, .3)]
        )
        cards = "".join(
            f'<g transform="translate({322+i*12},{y})">'
            f'<rect width="200" height="64" rx="16" fill="#0e1a2b" stroke="{a}" stroke-opacity="{.6-i*.12}"/>'
            f'<rect x="20" y="20" width="{w}" height="9" rx="4.5" fill="{a}" fill-opacity=".7"/>'
            f'<rect x="20" y="38" width="{w-40}" height="9" rx="4.5" fill="#fff" fill-opacity=".25"/></g>'
            for i, (y, w) in enumerate([(130, 140), (228, 150), (326, 120)])
        )
        flow = (
            f'<path d="M162 280C230 280 260 162 330 162M162 280H330M162 280C230 280 260 358 330 358" '
            f'stroke="{a}" stroke-opacity=".45" stroke-width="2.5" fill="none" stroke-dasharray="6 8"/>'
        )
        src = (
            f'<circle cx="100" cy="280" r="62" fill="{BRAND}" fill-opacity=".14"/>'
            f'<circle cx="100" cy="280" r="62" fill="#0a111b" stroke="{BRAND}" stroke-width="3"/>'
            + glyph(100, 280, 78)
        )
        return f'{arcs}{flow}{cards}{src}'
    hooks = "".join(
        f'<g transform="translate(330,{y})"><rect width="200" height="76" rx="18" fill="#12163a" '
        f'stroke="{a}" stroke-opacity=".5"/><text x="22" y="34" fill="#e6e8ff" font-size="21" '
        f'font-weight="580">#{n}</text>{glyph(168, 34, 34)}<rect x="22" y="48" width="{w}" '
        f'height="14" rx="7" fill="{col}" fill-opacity=".9"/>'
        f'<text x="{22+w/2}" y="59" text-anchor="middle" fill="#0b0d24" font-size="12" '
        f'font-weight="700">{st}</text></g>'
        for y, n, st, w, col in [
            (120, "status", "204 posted", 100, "#7ee0a8"),
            (232, "alerts", "duplicate", 92, a),
            (344, "reports", "429 → retry", 110, "#f5c26b"),
        ]
    )
    arrows = "".join(
        f'<path d="M190 280C250 280 270 {y+38} 326 {y+38}" stroke="{a}" stroke-opacity=".6" '
        f'stroke-width="3" fill="none"/>'
        f'<path d="M318 {y+31}l10 7-10 7" stroke="{a}" stroke-width="3" fill="none" stroke-linecap="round"/>'
        for y in (120, 232, 344)
    )
    return (
        f'<rect x="40" y="200" width="150" height="160" rx="30" fill="#12163a" stroke="url(#mg)" stroke-width="3"/>'
        f'<text x="115" y="272" text-anchor="middle" fill="#e6e8ff" font-size="22" font-weight="620">client</text>'
        f'<text x="115" y="300" text-anchor="middle" fill="#9aa0d6" font-size="16">SQLite state</text>'
        f'{arrows}{hooks}'
    )


# ------------------------------------------------------------------ pages
FONT = "@font-face{font-family:Geist;src:url('../fonts/geist-latin-wght-normal.woff2') format('woff2');font-weight:100 900}"
BASE = FONT + """
*{box-sizing:border-box;margin:0;padding:0}
html,body{overflow:hidden}
body{font-family:Geist,ui-sans-serif,system-ui,sans-serif;color:#eef2fb;-webkit-font-smoothing:antialiased;letter-spacing:-.01em}
.mono,.code{font-family:ui-monospace,'SF Mono',Menlo,monospace}
"""


def bgcss(w, h):
    return (
        f"""body{{width:{w}px;height:{h}px;background:radial-gradient({w*.55}px {h*.8}px at 80% 45%,{C['a']}2e,transparent 70%),radial-gradient({w*.5}px {h*.7}px at 85% 100%,{C['b']}26,transparent 70%),linear-gradient(135deg,{C['bg2']},{C['bg1']} 70%);position:relative}}
body:before{{content:"";position:absolute;inset:0;background-image:linear-gradient(#8ab7c9 1px,transparent 1px),linear-gradient(90deg,#8ab7c9 1px,transparent 1px);background-size:48px 48px;opacity:.045}}"""
    )


def hero(w, h, u, tscale):
    chips = "".join(f"<span>{t}</span>" for t in C["chips"])
    return f"""<!doctype html><meta charset=utf-8><style>{BASE}{bgcss(w,h)}
.wrap{{position:absolute;left:{110*u}px;top:0;bottom:0;width:{(w-110*u)*0.54}px;display:flex;flex-direction:column;justify-content:center;gap:{22*u}px}}
.mk{{width:{140*u}px;height:{140*u}px;margin-bottom:{4*u}px}}
h1{{font-size:{104*u*tscale}px;line-height:1.0;font-weight:680;letter-spacing:-.035em;background:linear-gradient(100deg,#fff 30%,{C['a']});-webkit-background-clip:text;color:transparent}}
p{{font-size:{34*u*tscale}px;line-height:1.28;color:#b8c3dc;font-weight:420;max-width:{(w-110*u)*0.52}px;text-wrap:balance}}
.chips{{display:flex;flex-wrap:wrap;gap:{10*u}px}}
.chips span{{font-size:{18*u}px;padding:{6*u}px {14*u}px;border-radius:99px;border:1px solid {C['a']}55;color:#d9e6fb;background:#ffffff0a;font-weight:500}}
.art{{position:absolute;right:{70*u}px;top:50%;width:{560*u}px;height:{560*u}px;margin-top:{-280*u}px}}
.art svg{{width:100%;height:100%;font-family:Geist,sans-serif}}
.chips.hide{{display:none}}
</style><body>
<div class=wrap><div class=mk>{mark_svg(140*u)}</div><h1>{C['title']}</h1><p>{C['tag']}</p><div class="chips {'hide' if tscale>1 else ''}">{chips}</div></div>
<div class=art><svg viewBox="0 0 560 560"><defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{C['a']}"/><stop offset="1" stop-color="{C['b']}"/></linearGradient></defs>{motif()}</svg></div>
</body>"""


def icon_page():
    return (
        f"<!doctype html><meta charset=utf-8><style>*{{margin:0}}"
        f"html,body{{width:512px;height:512px;background:transparent;overflow:hidden}}</style>"
        f"<body>{mark_svg(512)}</body>"
    )


def workflow_page():
    nodes = C["nodes"]
    count = len(nodes)
    ncards = ""
    for i, (title, subtitle, icon_name) in enumerate(nodes):
        if icon_name == "tg":
            icon_html = si("telegram", 26)
        elif icon_name == "dc":
            icon_html = si("discord", 26)
        else:
            icon_html = ic(icon_name, 26)
        arrow = (
            f'<div class="arr" data-s="{i+1}">{ic("arrow", 26)}</div>'
            if i < count - 1
            else ""
        )
        badge = " br" if icon_name in ("tg", "dc") else ""
        ncards += (
            f'<div class="node" data-i="{i}"><div class="ni{badge}">{icon_html}</div>'
            f'<div class="nt">{title}</div><div class="ns">{subtitle}</div></div>{arrow}'
        )

    def panel(title, tag, lines):
        body = "".join(
            f'<div class="ln" data-s="{st}">{text or "&nbsp;"}</div>'
            for st, text in lines
        )
        return (
            f'<div class="panel"><div class="ph"><i></i><i></i><i></i><b>{title}</b>'
            f'<em>{tag}</em></div><pre class="code">{body}</pre></div>'
        )

    mx = count  # final step
    return f"""<!doctype html><meta charset=utf-8><style>{BASE}{bgcss(1600,900)}
.hd{{position:absolute;left:70px;right:70px;top:46px;display:flex;align-items:center;gap:20px}}
.hd .m{{width:64px;height:64px}} .hd b{{font-size:30px;font-weight:650;letter-spacing:-.02em}} .hd span{{font-size:25px;color:#9fb0cf;margin-left:6px}}
.hd .pill{{margin-left:auto;font-size:17px;padding:7px 16px;border:1px solid {C['a']}55;border-radius:99px;color:#cfe0f7;background:#ffffff0a}}
.flow{{position:absolute;left:70px;right:70px;top:140px;height:200px;display:flex;align-items:center}}
.node{{flex:1;height:190px;border-radius:22px;background:#ffffff08;border:1px solid #ffffff1f;padding:22px 20px;display:flex;flex-direction:column;gap:8px;transition:none;opacity:.55}}
.node .ni{{width:50px;height:50px;border-radius:14px;display:grid;place-items:center;color:{C['a']};background:{C['a']}18;border:1px solid {C['a']}44;margin-bottom:6px}} .node .ni.br{{background:{BRAND or '#fff'}22;border-color:{BRAND or '#fff'}88}}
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
<div class=hd><div class=m>{mark_svg(64)}</div><b>{C['title']}</b><span>{C['flow_title']}</span><div class=pill>illustrative · fictional data</div></div>
<div class=flow>{ncards}</div>
<div class=panels>{panel(C['lp_title'], C['lp_tag'], C['lp'])}{panel(C['rp_title'], C['rp_tag'], C['rp'])}</div>
<div class=ft><span>{C['foot']}</span></div>
<script>
const N={count}, MX={mx};
const q=new URLSearchParams(location.hash.slice(1)); const s=q.has('s')?+q.get('s'):MX;
document.querySelectorAll('.ln').forEach(e=>{{if(+e.dataset.s<=s)e.classList.add('v')}});
document.querySelectorAll('.node').forEach(e=>{{const i=+e.dataset.i; if(s>=MX)e.classList.add('done'); else if(i===s)e.classList.add('on'); else if(i<s)e.classList.add('done');}});
document.querySelectorAll('.arr').forEach(e=>{{if(+e.dataset.s<=s)e.classList.add('v')}});
</script></body>"""


# ------------------------------------------------------------------ render
def shot(html_name, out, w, h, frag=""):
    # Headless Chrome screenshot; window height padded to avoid the viewport shrink quirk.
    cmd = [
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--allow-file-access-from-files",
        "--default-background-color=00000000",
        f"--window-size={w},{h+120}",
        f"--screenshot={out}.tmp.png",
        f"file://{os.path.join(HTML, html_name)}{frag}",
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    # Crop to the exact size (headless Chrome's visible viewport can be shorter than the window).
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-loglevel",
            "error",
            "-i",
            f"{out}.tmp.png",
            "-vf",
            f"crop={w}:{h}:0:0",
            "-frames:v",
            "1",
            out,
        ],
        check=True,
    )
    os.remove(f"{out}.tmp.png")


def write(name, html):
    path = os.path.join(HTML, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(html)


def main():
    write("banner.html", hero(1600, 800, 1.0, 1.0))
    write("social-preview.html", hero(1280, 640, 0.8, 1.12))
    write("icon.html", icon_page())
    write("workflow.html", workflow_page())
    shot("banner.html", os.path.join(OUT, "banner.png"), 1600, 800)
    shot("social-preview.html", os.path.join(OUT, "social-preview.png"), 1280, 640)
    shot("icon.html", os.path.join(OUT, "icon.png"), 512, 512)
    shot("workflow.html", os.path.join(OUT, "workflow.png"), 1600, 900)
    with open(os.path.join(SRC, "brand", "mark.svg"), "w", encoding="utf-8") as handle:
        handle.write(mark_svg(512))
    # demo.gif: silent loop, stepping through the workflow.
    os.makedirs(FRAMES, exist_ok=True)
    nsteps = len(C["nodes"]) + 1
    for i in range(nsteps):
        shot("workflow.html", os.path.join(FRAMES, f"f{i:02d}.png"), 1600, 900, f"#s={i}")
    # Each step lasts 1.1s; the final step is held for 2.6s.
    lst = os.path.join(FRAMES, "list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for i in range(nsteps):
            duration = 2.6 if i == nsteps - 1 else 1.1
            f.write(f"file 'f{i:02d}.png'\nduration {duration}\n")
        f.write(f"file 'f{nsteps-1:02d}.png'\n")
    pal = os.path.join(FRAMES, "pal.png")
    vf = "scale=960:-1:flags=lanczos"
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-i", lst, "-vf", f"{vf},palettegen=max_colors=96", pal],
        check=True,
    )
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-i",
            lst,
            "-i",
            pal,
            "-lavfi",
            f"{vf}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4",
            "-loop",
            "0",
            os.path.join(OUT, "demo.gif"),
        ],
        check=True,
    )
    shutil.rmtree(FRAMES)
    for f in ("banner.png", "social-preview.png", "icon.png", "workflow.png", "demo.gif"):
        print(f, os.path.getsize(os.path.join(OUT, f)))


if __name__ == "__main__":
    main()

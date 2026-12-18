#!/usr/bin/env python3
"""Signature picture generator for Amir Dallal's open-source repos.

One spec (JSON) -> the repo's trademark picture in every form a README needs:

  .github/signature-light.svg   README picture, light theme
  .github/signature-dark.svg    README picture, dark theme
  .github/signature-narrow-*.svg  stacked versions the README shows on phones (light and dark)
  .github/signature-light.png   2x raster, the <img> fallback for npm, PyPI and anywhere SVG is refused
  .github/social-preview.png    1280x640, for Settings > Social preview
  .github/signature.txt         ASCII twin, for terminals, --help and plain-text docs
  .github/readme-snippet.md     the <picture> block to paste under the README title

Standard library only. PNGs need `rsvg-convert` on PATH; without it they are skipped and the script says so.

Usage: python make_signature.py signature.json --out .github --owner amirdallal --repo takeout-receipt
"""
import argparse, json, os, shutil, subprocess, sys
from xml.sax.saxutils import escape

W, H = 1200, 424
SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, 'Helvetica Neue', Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace"

THEMES = {
    "light": dict(panel="#ffffff", edge="#d5ddd9", ink="#14211d", soft="#55655f", grid="#e7ecea",
                  accent="#0f6e5c", on_accent="#ffffff", accent_soft="#cfe6df",
                  warn="#a85d00", warn_tint="#fdf3e6", ok="#1d7a3e", ok_tint="#e7f4eb", card="#f6f8f7"),
    "dark": dict(panel="#111a18", edge="#2a3a35", ink="#e6eeea", soft="#9db0a9", grid="#1b2725",
                 accent="#1f8f78", on_accent="#ffffff", accent_soft="#2f6b5d",
                 warn="#e3a04a", warn_tint="#2a2116", ok="#63c784", ok_tint="#15261b", card="#16211f"),
}

LIMITS = dict(name=28, tagline=60, subline=70, title=24, line=30, lines=3)


def fail(msg):
    sys.exit("signature: " + msg)


def uid(spec, theme, layout):
    return "sig-" + "".join(ch for ch in spec["name"] if ch.isalnum()) + "-" + theme[0] + layout + "-"


def check(spec):
    for k in ("name", "tagline", "before", "tool", "after"):
        if k not in spec:
            fail(f"spec is missing '{k}'")
    if len(spec["name"]) > LIMITS["name"]:
        fail(f"name over {LIMITS['name']} characters")
    if len(spec["tagline"]) > LIMITS["tagline"]:
        fail(f"tagline over {LIMITS['tagline']} characters: shorten it, the picture must stay readable on a phone")
    if len(spec.get("subline", "")) > LIMITS["subline"]:
        fail(f"subline over {LIMITS['subline']} characters")
    for part in ("before", "tool", "after"):
        p = spec[part]
        if len(p.get("title", "")) > LIMITS["title"]:
            fail(f"{part}.title over {LIMITS['title']} characters")
        lines = p.get("lines", [])
        if not 1 <= len(lines) <= LIMITS["lines"]:
            fail(f"{part} needs 1 to {LIMITS['lines']} lines")
        for ln in lines:
            if len(ln) > LIMITS["line"]:
                fail(f"{part} line over {LIMITS['line']} characters: '{ln}'")
    if spec.get("example") not in (None, True, False):
        fail("'example' must be true or false")


def t(x, y, s, size, fill, weight=400, family=SANS, anchor="start", spacing=None):
    ls = f' letter-spacing="{spacing}"' if spacing else ""
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}"{ls}>{escape(s)}</text>')


def marker(kind, cx, cy, c):
    if kind == "before":
        return (f'<circle cx="{cx}" cy="{cy}" r="10" fill="{c["warn_tint"]}" stroke="{c["warn"]}" stroke-width="2"/>'
                f'<path d="M{cx-4} {cy-4} L{cx+4} {cy+4} M{cx+4} {cy-4} L{cx-4} {cy+4}" stroke="{c["warn"]}" '
                f'stroke-width="2.2" stroke-linecap="round"/>')
    if kind == "after":
        return (f'<circle cx="{cx}" cy="{cy}" r="10" fill="{c["ok"]}"/>'
                f'<path d="M{cx-4.5} {cy+0.5} L{cx-1.2} {cy+3.8} L{cx+4.8} {cy-3.6}" fill="none" '
                f'stroke="{c["panel"]}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>')
    return f'<circle cx="{cx}" cy="{cy}" r="4.5" fill="{c["on_accent"]}"/>'


def card(kind, x, y, w, h, part, c, label, z=None):
    z = z or dict(pad=24, lab=12, lab_y=38, tit=22, tit_y=72, ln=17, ln_y=114, gap=36, mk=1.0)
    out = []
    if kind == "tool":
        out.append(f'<rect x="{x}" y="{y+6}" width="{w}" height="{h}" rx="18" fill="{c["accent_soft"]}" opacity="0.55"/>')
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="{c["accent"]}"/>')
        fg, sub = c["on_accent"], c["on_accent"]
    else:
        tint = c["warn_tint"] if kind == "before" else c["ok_tint"]
        tone = c["warn"] if kind == "before" else c["ok"]
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="{tint}" stroke="{tone}" stroke-opacity="0.45" stroke-width="1.5"/>')
        out.append(f'<rect x="{x+z["pad"]}" y="{y}" width="56" height="5" rx="2.5" fill="{tone}"/>')
        fg, sub = c["ink"], tone
    out.append(t(x + z["pad"], y + z["lab_y"], label, z["lab"], sub, 700, MONO, spacing="1.6"))
    out.append(t(x + z["pad"], y + z["tit_y"], part.get("title", ""), z["tit"], fg, 700))
    for i, ln in enumerate(part["lines"]):
        ly = y + z["ln_y"] + i * z["gap"]
        mx = x + z["pad"] + 10 * z["mk"]
        out.append(f'<g transform="translate({mx} {ly - z["ln"] * 0.35}) scale({z["mk"]})">' + marker(kind, 0, 0, c) + '</g>')
        out.append(t(x + z["pad"] + 32 * z["mk"], ly, ln, z["ln"], fg, 500 if kind == "tool" else 400))
    return "\n".join(out)


def arrow(x1, x2, y, c):
    mid = (x1 + x2) / 2
    return (f'<line x1="{x1+6}" y1="{y}" x2="{x2-14}" y2="{y}" stroke="{c["accent"]}" stroke-width="3" stroke-linecap="round"/>'
            f'<path d="M{x2-18} {y-8} L{x2-6} {y} L{x2-18} {y+8}" fill="none" stroke="{c["accent"]}" stroke-width="3" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
            f'<circle cx="{mid-4}" cy="{y}" r="0"/>')


def svg(spec, theme, owner):
    c = THEMES[theme]
    u = uid(spec, theme, "w")
    cy, ch = 102, 206
    side, center = 336, 364
    lx, cx = 36, 36 + side + 46
    rx = cx + center + 46
    body = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
        f'aria-labelledby="{u}t {u}d">',
        f'<title id="{u}t">{escape(spec["name"])}: {escape(spec["tagline"])}</title>',
        f'<desc id="{u}d">{escape(alt_text(spec))}</desc>',
        f'<defs><pattern id="{u}g" width="24" height="24" patternUnits="userSpaceOnUse">'
        f'<circle cx="2" cy="2" r="1.1" fill="{c["grid"]}"/></pattern></defs>',
        f'<rect x="1" y="1" width="{W-2}" height="{H-2}" rx="22" fill="{c["panel"]}" stroke="{c["edge"]}" stroke-width="1.5"/>',
        f'<rect x="1" y="1" width="{W-2}" height="{H-2}" rx="22" fill="url(#{u}g)"/>',
        # header: monogram, owner line, repo name
        f'<rect x="36" y="28" width="34" height="34" rx="9" fill="{c["accent"]}"/>',
        t(53, 51, "ad", 16, c["on_accent"], 800, anchor="middle"),
        t(84, 50, f"{spec.get('author', 'Amir Dallal').upper()} · OPEN SOURCE", 12, c["soft"], 600, MONO, spacing="1.8"),
        t(W - 36, 54, spec["name"], 26, c["ink"], 800, anchor="end"),
        f'<line x1="36" y1="80" x2="{W-36}" y2="80" stroke="{c["edge"]}" stroke-width="1"/>',
        card("before", lx, cy, side, ch, spec["before"], c, "WITHOUT IT"),
        arrow(lx + side, cx, cy + ch / 2, c),
        card("tool", cx, cy - 8, center, ch + 16, spec["tool"], c, "WHAT IT DOES"),
        arrow(cx + center, rx, cy + ch / 2, c),
        card("after", rx, cy, side, ch, spec["after"], c, "WITH IT"),
        t(36, 366, spec["tagline"], 30, c["ink"], 800),
    ]
    if spec.get("subline"):
        body.append(t(36, 398, spec["subline"], 15, c["soft"], 500, MONO))
    if spec.get("example"):
        body.append(t(W - 36, 398, "illustration", 12, c["soft"], 600, MONO, anchor="end", spacing="1.2"))
    body.append("</svg>")
    return "\n".join(body)


NW = 720


def wrap(text, n):
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        if len(cur) + len(w_) + (1 if cur else 0) > n:
            lines.append(cur); cur = w_
        else:
            cur = (cur + " " + w_).strip()
    if cur:
        lines.append(cur)
    return lines


def svg_narrow(spec, theme, owner):
    """Stacked layout for phones: GitHub scales the README picture to the screen, so text is drawn twice as large."""
    c = THEMES[theme]
    u = uid(spec, theme, "n")
    z = dict(pad=36, lab=15, lab_y=46, tit=30, tit_y=88, ln=25, ln_y=140, gap=44, mk=1.35)
    x, w = 36, NW - 72
    def card_h(part):
        return 140 + (len(part["lines"]) - 1) * 44 + 40
    y = 128
    parts = []
    for kind, key, label in (("before", "before", "WITHOUT IT"), ("tool", "tool", "WHAT IT DOES"), ("after", "after", "WITH IT")):
        h = card_h(spec[key])
        parts.append(card(kind, x, y, w, h, spec[key], c, label, z))
        y += h
        if kind != "after":
            ax = NW / 2
            parts.append(f'<line x1="{ax}" y1="{y+12}" x2="{ax}" y2="{y+48}" stroke="{c["accent"]}" stroke-width="4" stroke-linecap="round"/>'
                         f'<path d="M{ax-11} {y+38} L{ax} {y+52} L{ax+11} {y+38}" fill="none" stroke="{c["accent"]}" '
                         f'stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>')
            y += 66
    tag = wrap(spec["tagline"], 26)
    y += 70
    tag_svg = [t(36, y + i * 52, ln, 44, c["ink"], 800) for i, ln in enumerate(tag)]
    y += (len(tag) - 1) * 52
    sub_svg = []
    if spec.get("subline"):
        for i, ln in enumerate(wrap(spec["subline"], 40)):
            y += 38 if i == 0 else 30
            sub_svg.append(t(36, y, ln, 21, c["soft"], 500, MONO))
    h_total = int(y + 44)
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{NW}" height="{h_total}" viewBox="0 0 {NW} {h_total}" role="img" aria-labelledby="{u}t {u}d">',
        f'<title id="{u}t">{escape(spec["name"])}: {escape(spec["tagline"])}</title>',
        f'<desc id="{u}d">{escape(alt_text(spec))}</desc>',
        f'<defs><pattern id="{u}g" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.1" fill="{c["grid"]}"/></pattern></defs>',
        f'<rect x="1" y="1" width="{NW-2}" height="{h_total-2}" rx="26" fill="{c["panel"]}" stroke="{c["edge"]}" stroke-width="1.5"/>',
        f'<rect x="1" y="1" width="{NW-2}" height="{h_total-2}" rx="26" fill="url(#{u}g)"/>',
        f'<rect x="36" y="30" width="44" height="44" rx="11" fill="{c["accent"]}"/>',
        t(58, 60, "ad", 21, c["on_accent"], 800, anchor="middle"),
        t(96, 47, f"{spec.get('author', 'Amir Dallal').upper()} · OPEN SOURCE", 14, c["soft"], 600, MONO, spacing="1.6"),
        t(96, 76, spec["name"], 30, c["ink"], 800),
        f'<line x1="36" y1="100" x2="{NW-36}" y2="100" stroke="{c["edge"]}" stroke-width="1"/>',
    ]
    return "\n".join(head + parts + tag_svg + sub_svg + ["</svg>"])


def social(spec, owner, repo):
    c = THEMES["light"]
    inner = svg(spec, "light", owner).split("\n", 1)[1].rsplit("</svg>", 1)[0]
    url = f"github.com/{owner}/{repo}" if owner and repo else ""
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="640" viewBox="0 0 1280 640">',
        f'<rect width="1280" height="640" fill="#eef3f1"/>',
        f'<g transform="translate(40,80)">{inner}</g>',
        t(640, 600, url, 22, c["soft"], 600, MONO, anchor="middle"),
        "</svg>"])


def alt_text(spec):
    b, m, a = spec["before"], spec["tool"], spec["after"]
    return (f'{spec["name"]}: {spec["tagline"]} Without it: {"; ".join(b["lines"])}. '
            f'What it does: {"; ".join(m["lines"])}. With it: {"; ".join(a["lines"])}.')


def ascii_twin(spec):
    rows = []
    width = max(LIMITS["line"] + 4, len(spec["name"]) + 6, len(spec["tool"].get("title", "")) + 8) + 2

    def box(label, lines, mark):
        top = "╭─ " + label + " " + "─" * (width - len(label) - 4) + "╮"
        out = [top]
        for ln in lines:
            out.append("│ " + (mark + " " + ln).ljust(width - 2) + "│")
        out.append("╰" + "─" * (width - 1) + "╯")
        return out

    pad = " " * (width // 2)
    rows.append(f"{spec['name']}  ·  {spec['tagline']}")
    rows.append("")
    rows += box("WITHOUT IT", spec["before"]["lines"], "✗")
    rows += [pad + "│", pad + "▼"]
    rows += box(spec["tool"].get("title", spec["name"]).upper(), spec["tool"]["lines"], "•")
    rows += [pad + "│", pad + "▼"]
    rows += box("WITH IT", spec["after"]["lines"], "✓")
    if max(len(r) for r in rows) > 76:
        fail("ASCII twin is wider than 76 columns: shorten the tagline")
    return "\n".join(rows) + "\n"


def out_rel(out):
    """--out as a repo-root-relative path with forward slashes: `.github`, `./.github/` and `.\\.github` all give
    `.github`. (str.strip("./") ate the leading dot of `.github`.)"""
    rel = os.path.relpath(out).replace(os.sep, "/")
    return rel


def snippet(spec, owner, repo, branch, out_rel):
    base = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{out_rel}"
    alt = escape(alt_text(spec), {'"': "&quot;"})
    r = out_rel
    return (
        "<!-- Signature picture. Generated by make_signature.py from signature.json; do not edit by hand. -->\n"
        "<p align=\"center\">\n"
        "  <picture>\n"
        f"    <source media=\"(max-width: 700px) and (prefers-color-scheme: dark)\" srcset=\"{r}/signature-narrow-dark.svg\">\n"
        f"    <source media=\"(max-width: 700px)\" srcset=\"{r}/signature-narrow-light.svg\">\n"
        f"    <source media=\"(prefers-color-scheme: dark)\" srcset=\"{r}/signature-dark.svg\">\n"
        f"    <source media=\"(prefers-color-scheme: light)\" srcset=\"{r}/signature-light.svg\">\n"
        f"    <img src=\"{base}/signature-light.png\" width=\"900\" alt=\"{alt}\">\n"
        "  </picture>\n"
        "</p>\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--out", default=".github")
    ap.add_argument("--owner", default="")
    ap.add_argument("--repo", default="")
    ap.add_argument("--branch", default="main")
    a = ap.parse_args()
    spec = json.load(open(a.spec, encoding="utf-8"))
    check(spec)
    os.makedirs(a.out, exist_ok=True)

    def w(name, text):
        with open(os.path.join(a.out, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    w("signature-light.svg", svg(spec, "light", a.owner))
    w("signature-dark.svg", svg(spec, "dark", a.owner))
    w("signature-narrow-light.svg", svg_narrow(spec, "light", a.owner))
    w("signature-narrow-dark.svg", svg_narrow(spec, "dark", a.owner))
    w("signature.txt", ascii_twin(spec))
    w("readme-snippet.md", snippet(spec, a.owner, a.repo or spec["name"], a.branch, out_rel(a.out)))
    w("_social.svg", social(spec, a.owner, a.repo or spec["name"]))
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-z", "2", "-o", os.path.join(a.out, "signature-light.png"),
                        os.path.join(a.out, "signature-light.svg")], check=True)
        subprocess.run([rsvg, "-w", "1280", "-h", "640", "-o", os.path.join(a.out, "social-preview.png"),
                        os.path.join(a.out, "_social.svg")], check=True)
        os.remove(os.path.join(a.out, "_social.svg"))
        print("signature: wrote SVGs, PNGs, ASCII twin and snippet to", a.out)
    else:
        print("signature: rsvg-convert not found; PNGs skipped. _social.svg left for manual export.")


if __name__ == "__main__":
    main()

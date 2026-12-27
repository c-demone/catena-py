# SPDX-License-Identifier: AGPL-3.0-only
"""The drawing kit for the catena test plan's icons and diagrams.

Hand-placed shapes in the Catena Design System's light style: Ink and navy structure,
one cyan accent for whatever runs or is produced, Wash tiles, Inter type, radius 8 / 12,
no shadows. Text is measured with the real Inter metrics so labels sit where they should.
It began as the LUX white paper's kit, recoloured; make.py uses it.
"""
from pathlib import Path

from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
FONTS = HERE.parent / "fonts"
ICONS = HERE / "icons"

INK, SLATE, PAPER, CANVAS = "#0F1622", "#4E5D6E", "#F2F4F7", "#E6EBF2"
BORDER, RULE, QUIET = "#D0D8E4", "#C3CDDA", "#8A9AAB"
NAVY = "#213C5E"
# The accent keeps the kit's old names: LUMEN is catena cyan, LUMEN_TEXT the teal for text.
LUMEN, LUMEN_DARK, LUMEN_TEXT = "#18C3EF", "#0FA9D4", "#0A7396"
SUCCESS, INFO, ERROR = "#1E7A45", "#2C6FA3", "#C42B32"
SANS = "Inter"
MONO = "JetBrains Mono"

# ── text metrics ────────────────────────────────────────────────────────────
_metrics = {}


def _font(weight):
    name = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "Bold"}[weight]
    if weight not in _metrics:
        f = TTFont(FONTS / f"Inter-{name}.ttf")
        _metrics[weight] = (f.getBestCmap(), f["hmtx"], f["head"].unitsPerEm)
    return _metrics[weight]


def width(s, size, weight=400, mono=False):
    if mono:
        return len(s) * size * 0.6
    cmap, hmtx, upm = _font(weight)
    total = 0
    for ch in s:
        g = cmap.get(ord(ch))
        total += hmtx[g][0] if g else upm * 0.55
    return total * size / upm


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=13, weight=400, fill=INK, anchor="start", mono=False, spacing=0):
    fam = MONO if mono else SANS
    ls = f' letter-spacing="{spacing}"' if spacing else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}" font-size="{size}" '
            f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"{ls}>{esc(s)}</text>')


def lines(x, y, rows, size=12, weight=400, fill=SLATE, gap=None, anchor="start"):
    gap = gap or size * 1.4
    return "".join(text(x, y + i * gap, r, size, weight, fill, anchor) for i, r in enumerate(rows))


def overline(x, y, s, fill=SLATE, anchor="start", size=10.5):
    return text(x, y, s.upper(), size, 800, fill, anchor, spacing=1.2)


# ── icons ───────────────────────────────────────────────────────────────────
# 24 px grid, 2 px rounded strokes. Ink for structure, gold for the part that moves
# or lights up. Each icon is (ink paths, gold paths); "F:" marks a filled shape.
ICON = {
    "storage": (['<ellipse cx="12" cy="6" rx="7" ry="3"/>', '<path d="M5 6v12c0 1.66 3.13 3 7 3s7-1.34 7-3V6"/>'],
                ['<path d="M5 12c0 1.66 3.13 3 7 3s7-1.34 7-3"/>']),
    "cloud": (['<path d="M7.5 18.5h9.5a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 9.6 4.5 4.5 0 0 0 7.5 18.5z"/>'],
              ['<path d="M9.5 14.5h5"/>']),
    "server": (['<rect x="4" y="4" width="16" height="7" rx="2"/>', '<rect x="4" y="13" width="16" height="7" rx="2"/>',
                '<path d="M12 7.5h4"/>', '<path d="M12 16.5h4"/>'],
               ['F:<circle cx="8" cy="7.5" r="1.4"/>', 'F:<circle cx="8" cy="16.5" r="1.4"/>']),
    "agent": (['<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/>',
               '<path d="M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21"/>'],
              ['F:<rect x="10" y="10" width="4" height="4" rx="1"/>']),
    "terminal": (['<rect x="3" y="4.5" width="18" height="15" rx="3"/>', '<path d="M7 10l3 2.25L7 14.5"/>'],
                 ['<path d="M12.5 15h4.5"/>']),
    "shield": (['<path d="M12 3l7 2.8v5.4c0 4.3-2.9 7.9-7 9.8-4.1-1.9-7-5.5-7-9.8V5.8z"/>'],
               ['<path d="M9 12l2.2 2.2L15.5 10"/>']),
    "search": (['<circle cx="10.5" cy="10.5" r="6.5"/>'], ['<path d="M15.5 15.5L20.5 20.5"/>']),
    "layers": (['<path d="M4 13l8 4 8-4"/>', '<path d="M4 17l8 4 8-4"/>'], ['<path d="M12 3l8 4.5-8 4.5-8-4.5z"/>']),
    "transfer": (['<path d="M4 8h14"/>', '<path d="M15 5l3 3-3 3"/>'], ['<path d="M20 16H6"/>', '<path d="M9 13l-3 3 3 3"/>']),
    "bolt": ([], ['<path d="M13 3L5.5 13.5H11L10 21l7.5-10.5H12z"/>']),
    "gate": (['<path d="M5 21V5M19 21V5M3 21h18"/>'], ['<path d="M5 10L19 6"/>', 'F:<circle cx="19" cy="6" r="1.2"/>']),
    "folder": (['<path d="M3 7.5A2 2 0 0 1 5 5.5h4l2 2h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'],
               ['<path d="M7.5 13.5h6"/>']),
    "lock": (['<rect x="5" y="10.5" width="14" height="10" rx="2.5"/>', '<path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>'],
             ['F:<circle cx="12" cy="15.5" r="1.5"/>']),
    "ledger": (['<path d="M6 3.5h10.5A2.5 2.5 0 0 1 19 6v14.5H7.5A2.5 2.5 0 0 1 5 18V4.5a1 1 0 0 1 1-1z"/>', '<path d="M5 18a2.5 2.5 0 0 1 2.5-2.5H19"/>'],
               ['<path d="M9 7.5h6M9 11h4"/>']),
    "plug": (['<path d="M9 3v4.5M15 3v4.5"/>', '<path d="M6 7.5h12v3a6 6 0 0 1-12 0z"/>'], ['<path d="M12 16.5V21"/>']),
    "table": (['<rect x="3" y="4.5" width="18" height="15" rx="2.5"/>', '<path d="M3 9.5h18M9 9.5v10"/>'],
              ['<path d="M12.5 14.5h5"/>']),
    "reuse": (['<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/>', '<path d="M19.5 4v4h-4"/>'], ['F:<circle cx="12" cy="12" r="2.2"/>']),
    "helm": (['<circle cx="12" cy="12" r="7.5"/>', '<path d="M12 4.5V9M12 15v4.5M4.5 12H9M15 12h4.5"/>'],
             ['F:<circle cx="12" cy="12" r="2.2"/>']),
    "hash": (['<path d="M9.5 4L7.5 20M16.5 4l-2 16M4.5 15h15"/>'], ['<path d="M5.5 9h15"/>']),
    "eye": (['<path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12z"/>'],
            ['F:<circle cx="12" cy="12" r="2.6"/>']),
    "mount": (['<rect x="3" y="14" width="18" height="6.5" rx="2"/>', '<path d="M7 17.25h.01"/>'],
              ['<path d="M12 3v8"/>', '<path d="M8.5 8l3.5 3.5L15.5 8"/>']),
    "route": (['<circle cx="6" cy="18" r="2.2"/>', '<circle cx="18" cy="6" r="2.2"/>'],
              ['<path d="M8.2 18H12a4 4 0 0 0 4-4V8.2"/>']),
    "spark": ([], ['<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>', '<path d="M18.5 16v4M16.5 18h4"/>']),
    "flow": (['<rect x="3" y="4" width="7" height="6" rx="1.5"/>', '<rect x="14" y="14" width="7" height="6" rx="1.5"/>'],
             ['<path d="M6.5 10v3a2 2 0 0 0 2 2H14"/>']),
    "doc": (['<path d="M6 3h8l4 4v14H6z"/>', '<path d="M14 3v4h4"/>'], ['<path d="M9 12h6M9 16h4"/>']),
    "check": ([], []),  # drawn specially (success colour)
    "globe": (['<circle cx="12" cy="12" r="8.5"/>', '<path d="M3.5 12h17"/>'],
              ['<path d="M12 3.5c2.5 2.6 3.6 5.5 3.6 8.5s-1.1 5.9-3.6 8.5c-2.5-2.6-3.6-5.5-3.6-8.5S9.5 6.1 12 3.5z"/>']),
    "scale": (['<path d="M12 4v16M7 20h10M5 8h14"/>', '<path d="M5 8l-2.5 6a2.5 2.5 0 0 0 5 0z"/>'],
              ['<path d="M19 8l-2.5 6a2.5 2.5 0 0 0 5 0z"/>']),
    "compass": (['<circle cx="12" cy="12" r="8.5"/>'], ['<path d="M15.5 8.5l-2 5-5 2 2-5z"/>']),
    "flag": (['<path d="M5 21V4"/>'], ['<path d="M5 4.5h11l-2.5 4 2.5 4H5"/>']),
    "flask": (['<path d="M9.5 3.5h5"/>', '<path d="M10.5 3.5v5.2L5.2 18a2 2 0 0 0 1.7 3h10.2a2 2 0 0 0 1.7-3l-5.3-9.3V3.5"/>'],
              ['<path d="M7.6 15h8.8"/>']),
    "gauge": (['<path d="M4.5 17.5a8.5 8.5 0 1 1 15 0"/>'], ['<path d="M12 13.5l4-4.5"/>', 'F:<circle cx="12" cy="13.5" r="1.6"/>']),
    "coin": (['<circle cx="12" cy="12" r="8.5"/>'], ['<path d="M14.5 9.2c-.5-.8-1.4-1.2-2.5-1.2-1.5 0-2.5.8-2.5 1.9 0 2.6 5 1.4 5 4.1 0 1.1-1 1.9-2.5 1.9-1.1 0-2-.4-2.6-1.2"/>', '<path d="M12 6.5V8M12 16v1.5"/>']),
    "dag": (['<rect x="2.5" y="4" width="6" height="5" rx="1.5"/>', '<rect x="2.5" y="15" width="6" height="5" rx="1.5"/>', '<path d="M8.5 6.5h3a2 2 0 0 1 2 2v1.5M8.5 17.5h3a2 2 0 0 0 2-2V14"/>'],
            ['F:<rect x="15" y="9.5" width="6.5" height="5" rx="1.5"/>']),
    "grid": (['<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/>', '<rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/>', '<rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/>'],
             ['F:<rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>']),
    "pod": (['<path d="M12 2.8l7.8 4.5v9.4L12 21.2l-7.8-4.5V7.3z"/>'], ['<path d="M12 12l7.4-4.3M12 12v8.6M12 12L4.6 7.7"/>']),
    "lightbulb": (['<path d="M9 17.5h6M10 21h4"/>', '<path d="M8.2 14.2A6 6 0 1 1 15.8 14.2c-.8.7-1.3 1.6-1.3 2.6V17.5h-5v-.7c0-1-.5-1.9-1.3-2.6z"/>'], ['<path d="M12 7.5v4"/>']),
}


def icon_body(name, ink=NAVY, gold=LUMEN_DARK, sw=2):
    if name == "check":
        return (f'<circle cx="12" cy="12" r="9" fill="none" stroke="{SUCCESS}" stroke-width="{sw}"/>'
                f'<path d="M8 12.3l2.6 2.6L16 9.5" fill="none" stroke="{SUCCESS}" stroke-width="{sw}" '
                f'stroke-linecap="round" stroke-linejoin="round"/>')
    inks, golds = ICON[name]
    out = []
    for group, colour in ((inks, ink), (golds, gold)):
        for p in group:
            if p.startswith("F:"):
                out.append(p[2:].replace("/>", f' fill="{colour}" stroke="none"/>'))
            else:
                out.append(p.replace("/>", f' fill="none" stroke="{colour}" stroke-width="{sw}" '
                                            f'stroke-linecap="round" stroke-linejoin="round"/>'))
    return "".join(out)


def icon(name, x, y, size=22, ink=NAVY, gold=LUMEN_DARK):
    s = size / 24
    return f'<g transform="translate({x:.1f},{y:.1f}) scale({s:.4f})">{icon_body(name, ink, gold)}</g>'


def tile(name, x, y, size=34, fill=PAPER, gold=LUMEN_DARK):
    pad = size * 0.2
    return (f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{size * 0.28:.1f}" fill="{fill}"/>'
            + icon(name, x + pad, y + pad, size - 2 * pad, gold=gold))


def write_icons():
    ICONS.mkdir(exist_ok=True)
    for name in ICON:
        (ICONS / f"{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">{icon_body(name)}</svg>\n')
    # status marks, for chips: verified, in progress, open
    marks = {
        "mark-decided": f'<circle cx="12" cy="12" r="10" fill="{SUCCESS}"/><path d="M7.5 12.3l3 3 6-6.3" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>',
        "mark-proposed": f'<circle cx="12" cy="12" r="9" fill="none" stroke="{LUMEN_TEXT}" stroke-width="2.4"/><path d="M12 3a9 9 0 0 1 0 18z" fill="{LUMEN_TEXT}"/>',
        "mark-open": f'<circle cx="12" cy="12" r="9" fill="none" stroke="{SLATE}" stroke-width="2.4"/>',
    }
    for name, body in marks.items():
        (ICONS / f"{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">{body}</svg>\n')


# ── shapes ──────────────────────────────────────────────────────────────────
def rect(x, y, w, h, fill="#FFFFFF", stroke=RULE, sw=1.25, rx=12, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    st = f' stroke="{stroke}" stroke-width="{sw}"' if stroke else ""
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}"{st}{d}/>'


def card(x, y, w, h, title, sub=(), icon_name=None, accent=False, sub_size=11.5, title_size=13.5, fill="#FFFFFF",
         dashed=False, mono_sub=None):
    out = [rect(x, y, w, h, fill, LUMEN_DARK if accent else RULE, 2 if accent else 1.25,
                dash="5 4" if dashed else None)]
    tx, ty = x + 14, y + 25
    if icon_name:
        out.append(tile(icon_name, x + 12, y + 12, 30))
        tx = x + 52
        ty = y + 32
    out.append(text(tx, ty, title, title_size, 700))
    sy = (y + 60) if icon_name else (y + 44)
    if mono_sub:
        out.append(text(x + 14, sy, mono_sub, 11.5, 700, LUMEN_TEXT))
        sy += 18
    out.append(lines(x + 14, sy, list(sub), sub_size))
    return "".join(out)


def mini(x, y, w, h, title, sub=None, icon_name=None, accent=False, center=True, fill="#FFFFFF", title_size=12.5):
    """A small box: icon on the left, a title and an optional quiet second line."""
    out = [rect(x, y, w, h, fill, LUMEN_DARK if accent else RULE, 2 if accent else 1.25, rx=10)]
    if icon_name:
        isz = 22
        out.append(icon(icon_name, x + 10, y + (h - isz) / 2, isz))
        tx = x + 40
        anchor = "start"
    else:
        tx = x + w / 2 if center else x + 12
        anchor = "middle" if center else "start"
    if sub:
        out.append(text(tx, y + h / 2 - 2, title, title_size, 700, INK, anchor))
        out.append(text(tx, y + h / 2 + 13, sub, 10.5, 500, SLATE, anchor))
    else:
        out.append(text(tx, y + h / 2 + 4.5, title, title_size, 700, INK, anchor))
    return "".join(out)


def region(x, y, w, h, label, fill=PAPER, label_fill=SLATE, bottom=False):
    ly = y + h - 12 if bottom else y + 22
    return rect(x, y, w, h, fill, None, rx=16) + overline(x + 16, ly, label, label_fill)


def arrow(points, kind="ink", label=None, lx=None, ly=None, anchor="middle", both=False, dash=None):
    colour, sw, marker = {
        "ink": (INK, 1.6, "a-ink"), "gold": (LUMEN, 3.5, "a-gold"), "gold-thin": (LUMEN, 2.2, "a-gold"),
        "muted": (SLATE, 1.5, "a-muted"),
    }[kind]
    d = "M" + " L".join(f"{px:.1f} {py:.1f}" for px, py in points)
    start = f' marker-start="url(#{marker})"' if both else ""
    da = f' stroke-dasharray="{dash}"' if dash else ""
    out = [f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{sw}" stroke-linecap="round" '
           f'stroke-linejoin="round" marker-end="url(#{marker})"{start}{da}/>']
    if label:
        if lx is None:
            (x1, y1), (x2, y2) = points[0], points[-1]
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2 - 7
        out.append(label_chip(lx, ly, label, anchor, gold=kind.startswith("gold")))
    return "".join(out)


def label_chip(x, y, s, anchor="middle", gold=False, size=11):
    w = width(s, size, 700) + 12
    left = {"middle": x - w / 2, "start": x - 6, "end": x - w + 6}[anchor]
    return (rect(left, y - 12.5, w, 18, "#FFFFFF", None, rx=6)
            + text(x, y, s, size, 700, LUMEN_TEXT if gold else SLATE, anchor))


def step(x, y, n, r=11):
    return (f'<circle cx="{x}" cy="{y}" r="{r}" fill="{LUMEN}"/>'
            + text(x, y + 4.3, str(n), 12, 800, INK, "middle"))


def pill(x, y, s, fill=PAPER, fg=SLATE, size=10.5, anchor="start"):
    w = width(s, size, 700) + 16
    left = x if anchor == "start" else x - w / 2
    return rect(left, y, w, 20, fill, None, rx=10) + text(left + w / 2, y + 14, s, size, 700, fg, "middle")


def svg(w, h, body, label):
    defs = "".join(
        f'<marker id="{mid}" viewBox="0 0 10 10" refX="8" refY="5" markerUnits="userSpaceOnUse" '
        f'markerWidth="{mw}" markerHeight="{mw}" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{c}"/></marker>'
        for mid, c, mw in (("a-ink", INK, 10), ("a-gold", LUMEN_DARK, 12), ("a-muted", SLATE, 10)))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'role="img" aria-label="{esc(label)}"><title>{esc(label)}</title><defs>{defs}</defs>{body}</svg>\n')



"""Generate the Signavela logo files (SVG) from plain geometry. Run: python3 make_logo.py

The mark: two screens hinged like a pair of sails ("vela") above the small box that drives
them. The wordmark is drawn, not typeset: straight letters are polygons, S and G are arcs, and
the A has no crossbar; a coloured triangle sits in its place (teal in the first A, magenta in the
last), echoing the two screens.
"""
import math
import os

NAVY = "#0E2240"
TEAL = "#14A3A0"
TEAL_DARK = "#0C7C7A"
MAGENTA = "#D6266F"
LED = "#2BD46B"
LIGHT = "#EEF3F8"          # navy parts on dark backgrounds
OUT = os.path.dirname(os.path.abspath(__file__))


def f(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


def poly(pts, dx=0.0, fill="currentColor"):
    return '<path fill="%s" d="M%s Z"/>' % (fill, " L".join("%s %s" % (f(x + dx), f(y)) for x, y in pts))


def arc_pt(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


# --- wordmark: cap height 100, stroke ~18 -------------------------------------------------------
W = 18


def letter_S(dx, ink):
    cx, r1, r2 = 30.5, 19.5, 21.5
    c1, c2 = (cx, 9 + r1), (cx, 91 - r2)
    x0, y0 = arc_pt(*c1, r1, -32)
    x1, y1 = cx, 9 + 2 * r1
    x2, y2 = arc_pt(*c2, r2, 148)
    d = "M%s %s A%s %s 0 1 0 %s %s A%s %s 0 1 1 %s %s" % (
        f(x0 + dx), f(y0), f(r1), f(r1), f(x1 + dx), f(y1), f(r2), f(r2), f(x2 + dx), f(y2))
    return '<path fill="none" stroke="%s" stroke-width="%d" d="%s"/>' % (ink, W, d), 61


def letter_I(dx, ink):
    return poly([(0, 0), (W, 0), (W, 100), (0, 100)], dx, ink), W


def letter_G(dx, ink):
    r = 50 - W / 2
    x0, y0 = arc_pt(50, 50, r, -38)
    d = "M%s %s A%s %s 0 1 0 %s %s" % (f(x0 + dx), f(y0), f(r), f(r), f(50 + r + dx), "50")
    bar = poly([(52, 47), (100, 47), (100, 64), (52, 64)], dx, ink)
    return '<path fill="none" stroke="%s" stroke-width="%d" d="%s"/>' % (ink, W, d) + bar, 100


def letter_N(dx, ink):
    return poly([(0, 100), (0, 0), (20, 0), (62, 67), (62, 0), (80, 0), (80, 100), (60, 100),
                 (18, 33), (18, 100)], dx, ink), 80


def letter_A(dx, ink, accent):
    body = poly([(0, 100), (38, 0), (58, 0), (96, 100), (76, 100), (48, 26), (20, 100)], dx, ink)
    tri = poly([(30, 100), (48, 52.5), (66, 100)], dx, accent)
    return body + tri, 96


def letter_V(dx, ink):
    return poly([(0, 0), (20, 0), (48, 74), (76, 0), (96, 0), (58, 100), (38, 100)], dx, ink), 96


def letter_E(dx, ink):
    return poly([(0, 0), (64, 0), (64, 17), (W, 17), (W, 41.5), (58, 41.5), (58, 58.5), (W, 58.5),
                 (W, 83), (64, 83), (64, 100), (0, 100)], dx, ink), 64


def letter_L(dx, ink):
    return poly([(0, 0), (W, 0), (W, 83), (60, 83), (60, 100), (0, 100)], dx, ink), 60


def wordmark(ink):
    """Return (svg group content, width). Spacing is set per pair (A/V share a parallel edge)."""
    parts, x = [], 0.0
    seq = [(letter_S, 16), (letter_I, 16), (letter_G, 16), (letter_N, 16),
           ("A1", None), (letter_V, 10), (letter_E, 16), (letter_L, 8), ("A2", 0)]
    for item, gap in seq:
        if item == "A1":
            s, w = letter_A(x, ink, TEAL)
            parts.append(s)
            x = x + 58 + 16          # V's top-left sits 16 units after A's top-right (58)
            continue
        if item == "A2":
            s, w = letter_A(x, ink, MAGENTA)
        else:
            s, w = item(x, ink)
        parts.append(s)
        x += w + gap
    return "".join(parts), x


# --- mark: 100 x 100 -------------------------------------------------------------------------------

def mark(ink):
    left = [(6, 10), (45.5, 21), (45.5, 69), (6, 79)]
    right = [(54.5, 21), (94, 10), (94, 79), (54.5, 69)]
    rnd = 'stroke-linejoin="round" stroke-width="5"'
    s = []
    s.append('<path fill="%s" d="M45 58 L55 58 L58 86 L42 86 Z"/>' % ink)  # neck
    s.append('<path fill="%s" stroke="%s" %s d="M%s Z"/>' % (TEAL, TEAL, rnd, " L".join("%s %s" % p for p in left)))
    s.append('<path fill="%s" stroke="%s" %s d="M%s Z"/>' % (MAGENTA, MAGENTA, rnd, " L".join("%s %s" % p for p in right)))
    # left screen: a hill and a sun (darker teal), right screen: a play symbol (white)
    s.append('<path fill="%s" stroke="%s" %s d="M6 63 C15 53 22 53 30 59 C36 63 41 61 45.5 56 L45.5 69 L6 79 Z"/>'
             % (TEAL_DARK, TEAL_DARK, rnd))
    s.append('<circle cx="21" cy="34" r="5.5" fill="#FFFFFF"/>')
    s.append('<path fill="#FFFFFF" d="M67 35.5 L67 55.5 L84 45.5 Z" stroke="#FFFFFF" stroke-width="2.5" stroke-linejoin="round"/>')
    # the player box with its status light (the neck is drawn first, behind the screens)
    s.append('<rect x="30" y="84" width="40" height="13" rx="3.5" fill="%s"/>' % ink)
    s.append('<circle cx="62" cy="90.5" r="2.6" fill="%s"/>' % LED)
    return "".join(s)


def svg(view, body, title):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s" role="img" aria-label="%s">'
            '<title>%s</title>%s</svg>\n' % (view, title, title, body))


def decorative(view, body, cls):
    """Inline SVG for the web admin: navy parts follow the text colour (currentColor)."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s" class="%s" aria-hidden="true" '
            'focusable="false">%s</svg>\n' % (view, cls, body))


def write(name, text, folder=OUT):
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main():
    wm_body, wm_w = wordmark(NAVY)
    # mark alone
    write("signavela-mark.svg", svg("0 0 100 100", mark(NAVY), "Signavela"))
    write("signavela-mark-dark.svg", svg("0 0 100 100", mark(LIGHT), "Signavela"))
    # horizontal lockup: mark 100 high, wordmark cap height 38, centred on the screens
    s = 0.38
    gap = 22
    h_w = 100 + gap + wm_w * s
    for name, ink in (("signavela-logo.svg", NAVY), ("signavela-logo-dark.svg", LIGHT)):
        body, _ = wordmark(ink)
        g = '<g transform="translate(%s 31) scale(%s)">%s</g>' % (f(100 + gap), f(s), body)
        write(name, svg("0 0 %s 100" % f(h_w), mark(ink) + g, "Signavela"))
    # wordmark alone
    write("signavela-wordmark.svg", svg("0 0 %s 100" % f(wm_w), wm_body, "Signavela"))
    # web admin: inline partials (currentColor) and the favicon
    admin = os.path.join(OUT, "..", "..", "src", "lib", "signage_admin")
    tpl = os.path.join(admin, "templates")
    write("_brand_mark.svg", decorative("0 0 100 100", mark("currentColor"), "brand-mark"), tpl)
    write("_brand_wordmark.svg", decorative("0 0 %s 100" % f(wm_w), wordmark("currentColor")[0],
                                            "brand-word"), tpl)
    write("favicon.svg", svg("0 0 100 100", mark(NAVY), "Signavela"), os.path.join(admin, "static"))
    print("wordmark width %.1f, lockup width %.1f" % (wm_w, h_w))


if __name__ == "__main__":
    main()

"""Generate the animated Signavela splash (SVG) and the desktop wallpaper (SVG).

    python3 make_splash.py            # needs fontTools (pip install fonttools) to subset the font

The splash plays once (about 4 s) and then rests on the full logo; with "reduce motion" it shows
the final frame straight away. It is self-contained: the two lines of text use Atkinson
Hyperlegible (SIL OFL), subset to the letters used and embedded, so it renders the same in a
browser, in an <img>, on GitHub and on the Pi.

Outputs: signavela-splash.svg (also src/player/splash.svg, shown on the TVs at start-up),
signavela-wallpaper.svg, and src/player/mark.svg. The wallpaper PNG (signavela-wallpaper.png,
also src/share/) is a 1920 x 1080 browser screenshot of the SVG; re-export it after changes.
"""
import base64
import io
import os
import shutil

from make_logo import (LED, LIGHT, MAGENTA, NAVY, OUT, TEAL, TEAL_DARK, f, letter_G, letter_I,
                       letter_L, letter_N, letter_S, letter_V, letter_E, poly, wordmark, mark)

REPO = os.path.abspath(os.path.join(OUT, "..", ".."))
FONT = os.path.join(REPO, "src", "lib", "signage_admin", "static", "fonts", "AtkinsonHyperlegible-Regular.ttf")
TOP = "SajidLab presents…"
BOTTOM = "A Raspberry Pi based Kiosk"
MUTED = "#B6C3D6"
BG = NAVY


def font_face(text):
    from fontTools import subset
    from fontTools.ttLib import TTFont
    font = TTFont(FONT)
    opts = subset.Options()
    opts.layout_features = ["kern", "liga"]
    opts.name_IDs = ["*"]          # keep the copyright and licence names (OFL)
    sub = subset.Subsetter(opts)
    sub.populate(text=text)
    sub.subset(font)
    buf = io.BytesIO()
    font.save(buf)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    return ("@font-face{font-family:SvAtkinson;src:url(data:font/ttf;base64,%s) format('truetype');}" % data)


def wordmark_parts(ink):
    """Letters as separate groups (for the stagger), and the two A triangles on their own."""
    letters, tris, x = [], [], 0.0
    for fn, gap in ((letter_S, 16), (letter_I, 16), (letter_G, 16), (letter_N, 16)):
        s, w = fn(x, ink)
        letters.append(s)
        x += w + gap
    a_body = [(0, 100), (38, 0), (58, 0), (96, 100), (76, 100), (48, 26), (20, 100)]
    a_tri = [(30, 100), (48, 52.5), (66, 100)]
    letters.append(poly(a_body, x, ink))
    tris.append(poly(a_tri, x, TEAL))
    x += 58 + 16
    for fn, gap in ((letter_V, 10), (letter_E, 16), (letter_L, 8)):
        s, w = fn(x, ink)
        letters.append(s)
        x += w + gap
    letters.append(poly(a_body, x, ink))
    tris.append(poly(a_tri, x, MAGENTA))
    x += 96
    return letters, tris, x


def animated_mark(ink):
    left = [(6, 10), (45.5, 21), (45.5, 69), (6, 79)]
    right = [(54.5, 21), (94, 10), (94, 79), (54.5, 69)]
    rnd = 'stroke-linejoin="round" stroke-width="5"'
    pts = lambda p: " L".join("%s %s" % q for q in p)
    return (
        '<g class="box"><path fill="%s" d="M45 58 L55 58 L58 86 L42 86 Z"/>'
        '<rect x="30" y="84" width="40" height="13" rx="3.5" fill="%s"/>'
        '<circle class="led" cx="62" cy="90.5" r="2.6" fill="%s"/></g>' % (ink, ink, LED)
        + '<g class="scr-l"><path fill="%s" stroke="%s" %s d="M%s Z"/>' % (TEAL, TEAL, rnd, pts(left))
        + '<path class="hill" fill="%s" stroke="%s" %s d="M6 63 C15 53 22 53 30 59 C36 63 41 61 45.5 56 L45.5 69 L6 79 Z"/>'
        % (TEAL_DARK, TEAL_DARK, rnd)
        + '<circle class="sun" cx="21" cy="34" r="5.5" fill="#FFFFFF"/></g>'
        + '<g class="scr-r"><path fill="%s" stroke="%s" %s d="M%s Z"/>' % (MAGENTA, MAGENTA, rnd, pts(right))
        + '<path class="play" fill="#FFFFFF" d="M67 35.5 L67 55.5 L84 45.5 Z" stroke="#FFFFFF" stroke-width="2.5" '
          'stroke-linejoin="round"/></g>')


CSS = """
.pre,.tag{font-family:SvAtkinson,'Atkinson Hyperlegible',system-ui,sans-serif;fill:%(muted)s}
.pre,.tag,.box,.scr-l,.scr-r,.sun,.play,.hill,.w,.tri{animation-fill-mode:both;animation-timing-function:cubic-bezier(.2,.7,.2,1)}
.scr-l,.scr-r,.sun,.play,.hill,.box,.tri{transform-box:fill-box}
.pre{animation:rise .9s .1s both}
.box{transform-origin:50%% 100%%;animation:up .6s .6s both}
.scr-l{transform-origin:100%% 50%%;animation:unfold .8s 1.0s both}
.scr-r{transform-origin:0 50%%;animation:unfold .8s 1.2s both}
.hill{animation:rise .6s 1.75s both}
.sun,.play{transform-origin:50%% 50%%;animation:pop .5s both}
.sun{animation-delay:1.9s}.play{animation-delay:2.05s}
.led{animation:led .9s 2.2s both,glow 2.4s 4.4s ease-in-out infinite}
.w{animation:rise .55s both}
%(stagger)s
.tri{transform-origin:50%% 100%%;animation:drop .5s both}
.t1{animation-delay:3.15s}.t2{animation-delay:3.35s}
.tag{animation:rise .9s 3.6s both}
@keyframes rise{from{opacity:0;transform:translateY(18px)}to{opacity:1;transform:none}}
@keyframes up{from{opacity:0;transform:translateY(30px)}to{opacity:1;transform:none}}
@keyframes unfold{from{opacity:0;transform:scaleX(0)}40%%{opacity:1}to{opacity:1;transform:scaleX(1)}}
@keyframes pop{0%%{opacity:0;transform:scale(0)}70%%{opacity:1;transform:scale(1.18)}to{opacity:1;transform:scale(1)}}
@keyframes drop{from{opacity:0;transform:translateY(-60%%)}to{opacity:1;transform:none}}
@keyframes led{0%%,30%%,60%%{fill:#22324d}15%%,45%%,100%%{fill:%(led)s}}
@keyframes glow{0%%,100%%{opacity:1}50%%{opacity:.4}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
"""


def splash(ink=LIGHT, bg=BG, with_bg=True):
    W, H = 1200, 760
    letters, tris, wm_w = wordmark_parts(ink)
    stagger = "".join(".w%d{animation-delay:%.2fs}" % (i + 1, 2.45 + i * 0.07) for i in range(len(letters)))
    css = font_face(TOP + BOTTOM) + CSS % {"muted": MUTED, "led": LED, "stagger": stagger}
    ms = 3.3                                   # mark: 330 x 330
    mx, my = (W - 100 * ms) / 2, 150
    ws = 0.62                                  # wordmark: cap height 62
    wx, wy = (W - wm_w * ws) / 2, 520
    body = []
    if with_bg:
        body.append('<rect width="%d" height="%d" fill="%s"/>' % (W, H, bg))
    body.append('<text class="pre" x="%d" y="100" text-anchor="middle" font-size="40" letter-spacing=".5">%s</text>'
                % (W // 2, TOP))
    body.append('<g transform="translate(%s %s) scale(%s)">%s</g>' % (f(mx), f(my), f(ms), animated_mark(ink)))
    g = "".join('<g class="w w%d">%s</g>' % (i + 1, s) for i, s in enumerate(letters))
    g += "".join('<g class="tri t%d">%s</g>' % (i + 1, s) for i, s in enumerate(tris))
    body.append('<g transform="translate(%s %s) scale(%s)">%s</g>' % (f(wx), f(wy), f(ws), g))
    body.append('<text class="tag" x="%d" y="702" text-anchor="middle" font-size="38">%s</text>' % (W // 2, BOTTOM))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" '
            'aria-label="SajidLab presents Signavela, a Raspberry Pi based kiosk">'
            '<title>SajidLab presents Signavela: A Raspberry Pi based Kiosk</title>'
            '<style>%s</style>%s</svg>\n' % (W, H, css, "".join(body)))


def wallpaper():
    """1920 x 1080, flat: the two screens of the mark blown up and toned into the navy, the
    logo small in the lower left, and the teal/magenta stripe along the bottom."""
    W, H = 1920, 1080
    s = ['<rect width="%d" height="%d" fill="%s"/>' % (W, H, NAVY)]
    # the two screens of the mark, blown up on the right, toned into the navy
    k, ox, oy = 10.5, 830, -40
    left = "M6 10 L45.5 21 L45.5 69 L6 79 Z"
    right = "M54.5 21 L94 10 L94 79 L54.5 69 Z"
    rnd = 'stroke-linejoin="round" stroke-width="5"'
    g = []
    g.append('<path fill="#123A55" d="%s"/>' % left)
    g.append('<path fill="#2A2350" d="%s"/>' % right)
    g.append('<path fill="#0F3049" d="M6 63 C15 53 22 53 30 59 C36 63 41 61 45.5 56 L45.5 69 L6 79 Z"/>')
    g.append('<circle cx="21" cy="34" r="5.5" fill="#174A66"/>')
    g.append('<path fill="#3A2F66" stroke="#3A2F66" stroke-width="2.5" stroke-linejoin="round" d="M67 35.5 L67 55.5 L84 45.5 Z"/>')
    out = 'fill="none" stroke-width="3" stroke-opacity=".6" vector-effect="non-scaling-stroke" stroke-linejoin="round"'
    g.append('<path %s stroke="%s" d="%s"/>' % (out, TEAL, left))
    g.append('<path %s stroke="%s" d="%s"/>' % (out, MAGENTA, right))
    s.append('<g transform="translate(%s %s) scale(%s)">%s</g>' % (f(ox), f(oy), f(k), "".join(g)))
    # logo, lower left
    body, wm_w = wordmark(LIGHT)
    sc = 0.9
    s.append('<g transform="translate(96 820) scale(%s)">%s<g transform="translate(122 31) scale(.38)">%s</g></g>'
             % (f(sc), mark(LIGHT), body))
    s.append('<text x="98" y="958" font-family="SvAtkinson,system-ui,sans-serif" font-size="30" fill="%s">%s</text>'
             % (MUTED, BOTTOM))
    s.append('<rect x="0" y="%d" width="%d" height="8" fill="%s"/>' % (H - 8, W // 2, TEAL))
    s.append('<rect x="%d" y="%d" width="%d" height="8" fill="%s"/>' % (W // 2, H - 8, W - W // 2, MAGENTA))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d">'
            '<title>Signavela wallpaper</title><style>%s</style>%s</svg>\n'
            % (W, H, W, H, font_face(BOTTOM), "".join(s)))


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main():
    sp = splash()
    write(os.path.join(OUT, "signavela-splash.svg"), sp)
    write(os.path.join(REPO, "src", "player", "splash.svg"), sp)
    write(os.path.join(OUT, "signavela-wallpaper.svg"), wallpaper())
    shutil.copy(os.path.join(OUT, "signavela-mark-dark.svg"), os.path.join(REPO, "src", "player", "mark.svg"))
    print("splash %d bytes" % len(sp))


if __name__ == "__main__":
    main()

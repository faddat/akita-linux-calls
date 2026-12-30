# SPDX-License-Identifier: GPL-2.0-only
"""Jade Summit. Original vector art, evaluated at a time in seconds."""

from math import cos, sin, tau
from random import Random


def gradient(name, *stops):
    body = "".join(
        f'<stop offset="{at}" stop-color="#{color}" stop-opacity="{alpha}"/>'
        for at, color, alpha in stops
    )
    return f'<linearGradient id="{name}" x2="0" y2="1">{body}</linearGradient>'


DEFS = (
    gradient(
        "sky",
        (0, "0a6a80", 1),
        (0.42, "60c5bb", 1),
        (0.76, "ffe3a3", 1),
        (1, "f89b76", 1),
    )
    + gradient("sun", (0, "fffeda", 1), (1, "ffcb79", 1))
    + gradient("rock", (0, "157882", 1), (1, "54b7a8", 1))
    + gradient(
        "water", (0, "a5ead1", 0.34), (0.44, "168f92", 0.52), (1, "064955", 0.94)
    )
    + '<radialGradient id="glow"><stop stop-color="#ffde8a"/>'
    '<stop offset="1" stop-color="#ffffac" stop-opacity="0"/></radialGradient>'
)


def pine(x, y, h):
    # Branch tiers widen on the way down. Base of the trunk at (x,y).
    return (
        f'<path transform="translate({x:.1f} {y:.1f}) scale({h / 100:.3f})" '
        'd="M0-100l-8 27 4-2-9 21 6-2-10 20 6-3-11 25 8-3-5 9 17-4V0h4v-12'
        'l16 4-4-10 9 4-12-25 6 3-10-20 6 2-9-21 4 2Z"/>'
    )


def bank(rng, color, points, height):
    """A ribbon of trees following a hand-drawn shore."""
    trees = []
    for (x, y), (x2, y2) in zip(points, points[1:]):
        px = x
        while px < x2:
            py = y + (y2 - y) * (px - x) / (x2 - x)
            trees.append(pine(px, py + 2, height * rng.uniform(0.45, 1.15)))
            px += rng.uniform(0.12, 0.3) * height
    line = " ".join(f"{x} {y}" for x, y in points)
    return (
        f'<g fill="#{color}"><path d="M{line} V323 H{points[0][0]} Z"/>'
        + "".join(trees)
        + "</g>"
    )


def edge(rng, x, y, step, sign):
    """Conifers and a rocky point in the foreground."""
    parts = []
    for i, h in enumerate((132, 194, 124, 149, 80, 95, 54, 37, 30)):
        parts.append(pine(x + i * step * sign, y + i * 8, h * rng.uniform(0.88, 1.08)))
    return "".join(parts)


def sky(t):
    x, y = 267, 185 - t * 3
    parts = [
        '<rect width="800" height="323" fill="url(#sky)"/>',
        f'<circle cx="{x}" cy="{y}" r="191" fill="url(#glow)" opacity=".54"/>',
        f'<circle cx="{x}" cy="{y}" r="62" fill="url(#sun)"/>',
    ]
    # Long wind-sheared wisps drift at different depths.
    for x, y, scale in (
        (-83, 118, 1.15),
        (36, 84, 0.7),
        (275, 77, 0.52),
        (177, 195, 0.85),
        (635, 124, 1),
        (553, 62, 0.55),
    ):
        parts.append(
            f'<g transform="translate({x + t * 4 * scale:.1f} {y}) scale({scale})" '
            'fill="#ffedd0" opacity=".6">'
            '<path d="M0 0Q35-3 48-4Q52-10 72-9Q90-21 118-15L132-9Q168-9 175-4L259 0Z"/>'
            '<path d="M86 6L229 6L206 8L95 8Z M17 4H52L45 5H18Z"/></g>'
        )
    for x, y, scale, lag in (
        (108, 107, 0.7, 0),
        (82, 94, 0.48, 0.38),
        (67, 119, 0.54, 0.6),
    ):
        wing = 3.5 + 5 * sin(tau * (t * 1.3 + lag))
        parts.append(
            f'<path transform="translate({x + t * 27:.1f} {y - 3 * t + 3 * sin(3 * t + lag):.1f}) '
            f'scale({scale})" d="M-13 {-wing:.1f} Q-4 -6 0 0 Q5 -6 14 {-wing:.1f} '
            "Q5 -4 0 3 Q-5 -3 -13 " + f'{-wing:.1f}Z" fill="#0e5160"/>'
        )
    return "".join(parts)


PEAKS = """
<path fill="#8dbfaf" d="M0 244L140 194 203 229 240 207 260 219 285 206 292 211 330 192
    358 203 400 164 526 253H800V323H0Z"/>
<path fill="#66afa1" d="M0 210L86 143 128 176 143 171 169 192 197 203 248 250 298 227
    315 231 392 189 500 253 800 248V323H0Z"/>
<path fill="#469e99" d="M0 148L38 132 75 163 91 161 146 209 188 226 241 269 349 289
    215 323H0Z"/>
<path fill="#2e8187" d="M38 132L74 209 132 239 172 283 0 232V148Z"/>
<path fill="#e5f6d2" d="M38 132L75 163 91 161 108 176 94 170 80 175 84 187 57 157
    65 172 48 159Z"/>
<path fill="url(#rock)" d="M168 295L304 253 355 218 377 211 433 150 455 156
    480 128 489 128 530 71 565 107 574 106 620 149 651 129 685 149 692 145
    745 180 800 161V323H168Z"/>
<path fill="#97dfbd" d="M304 253L355 218 377 211 433 150 455 156 437 165 419 195
    406 199 382 231Z"/>
<path fill="#0e6273" d="M530 71L565 107 574 106 620 149 610 158 555 185 517 247
    525 208 506 220 535 155 525 138 532 130Z"/>
<path fill="#53c6aa" d="M421 209L480 128 489 128 530 71 516 125 482 176 501 166
    476 198 413 241 468 180Z"/>
<path fill="#fff5d0" d="M351 222L377 211 433 150 455 156 480 128 489 128
    530 71 517 123 503 132 504 119 481 150 478 142 462 166 448 168 421 194
    433 161 419 182 409 181 387 210Z"/>
<path fill="#b6ebd6" d="M530 71L565 107 574 106 620 149 592 132 575 118 580 137
    551 111 552 124 540 110 552 144 529 125 520 131Z"/>
<path fill="#338a89" d="M530 90L531 125 517 146 520 126Z M594 152L547 211 554 179Z"/>
<path fill="#227b80" d="M453 275L522 228 553 193 579 183 598 162 651 129 687 149
    694 145 750 181 800 156V323H395Z"/>
<path fill="#79c4ab" d="M512 235L553 193 579 183 598 162 651 129 617 172 603 176
    582 201 575 195Z"/>
<path fill="#ccecd3" d="M580 184L598 162 651 129 633 151 645 148 617 166 619 156Z"/>
<path fill="#44a69a" d="M0 235Q137 214 278 286L377 261 453 259 565 240 675 251
    800 199V323H0Z"/>
<path fill="#8fd7b8" opacity=".72" d="M32 269L243 277 408 266 516 268 618 262 533 276
    423 279 304 296Z"/>
"""


def ranges(rng):
    return (
        PEAKS
        + bank(
            rng,
            "328b87",
            [(0, 244), (132, 254), (239, 296), (388, 309), (594, 259), (800, 189)],
            10,
        )
        + bank(
            rng,
            "13696e",
            [(336, 323), (479, 307), (603, 272), (661, 277), (800, 230)],
            19,
        )
        + bank(rng, "10555e", [(0, 244), (73, 259), (196, 313), (295, 323)], 24)
        + bank(rng, "0b4a58", [(521, 322), (626, 306), (720, 310), (800, 275)], 25)
    )


def water(t, rng):
    parts = ['<rect y="323" width="800" height="177" fill="url(#water)"/>']
    for i in range(152):
        y = rng.uniform(324, 485)
        light = i < 57
        x = rng.gauss(267, 12 + (y - 323) * 0.19) if light else rng.uniform(0, 800)
        a = rng.random() * tau + t * rng.uniform(1.4, 2.5)
        size = rng.uniform(2, 16 if light else 40) * (1 + 0.42 * sin(a))
        color = "ffec98" if light else rng.choice(("91ede1", "056675"))
        parts.append(
            f'<path d="M{x + 4 * cos(a):.1f} {y + sin(a):.1f}h{size:.1f}" '
            f'stroke="#{color}" stroke-width="{rng.uniform(0.45, 1.8):.1f}" '
            f'opacity="{rng.uniform(0.47, 0.96) if light else rng.uniform(0.2, 0.5):.2f}"/>'
        )
    return "".join(parts)


def sail(t):
    x, y = 337 + 22 * t, 386 + 1.3 * sin(t * 2.4)
    return f"""
<g transform="translate({x:.1f} {y:.1f})">
  <path fill="#d7f5da" opacity=".8" d="M-31-2L-139-1-34 1-71 5-16 2 43-1 28-2Z"/>
  <path fill="#123848" opacity=".55" d="M-22 10L-31 3H33L12 10Z"/>
  <path fill="#fba467" opacity=".7" d="M3 13L25 12 20 17H4Z M-2 13H-25L-12 18H-5Z
      M-9 22H14L8 25H-13Z M-2 27H12L2 29Z"/>
  <g transform="rotate({2 * sin(t * 2.4):.1f})">
    <path fill="#402d33" d="M-35-8H35L22 0H-26Z"/>
    <path fill="#f87548" d="M-36-10H37L32-6H-31Z"/>
    <path stroke="#293b3b" stroke-width="1.7" d="M0-10V-80"/>
    <path fill="#fff6d2" d="M-2-77Q-30-52-29-14L-2-18Z"/>
    <path fill="#fb693e" d="M2-70Q23-55 27-14L2-18Z"/>
    <path fill="#e45135" d="M2-70L27-14 23-15Z M-1-80L-17-76-1-73Z"/>
  </g>
</g>"""


def scene(t):
    rng = Random(55)
    return f"""<svg xmlns="http://www.w3.org/2000/svg"
 xmlns:xlink="http://www.w3.org/1999/xlink" width="800" height="500" viewBox="0 0 800 500">
 <defs>{DEFS}<g id="valley">{sky(t)}{ranges(rng)}</g></defs>
 <use xlink:href="#valley"/>
 <use xlink:href="#valley" transform="translate(0 646) scale(1 -1)"/>
 {water(t, rng)}{sail(t)}
 <g fill="#063442">
  <path d="M0 383L54 406 89 429 132 448 168 471 240 483 311 500H0Z"/>
  {edge(rng, 2, 398, 16, 1)}
 </g>
 <g fill="#082d3b">
  <path d="M475 500L564 476 585 480 630 448 691 434 751 395 800 379V500Z"/>
  {edge(rng, 798, 391, 19, -1)}
 </g>
</svg>""".encode("ascii")

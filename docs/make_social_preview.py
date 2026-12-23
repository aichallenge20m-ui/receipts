"""Draws docs/social-preview.png (1280x640), the image GitHub shows when the repo link is shared.
Run: pip install cairocffi && python3 docs/make_social_preview.py
"""
import os

import cairocffi as cairo

W, H = 1280, 640
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "social-preview.png")
BG, INK, MUTED, PAPER = (0.07, 0.09, 0.11), (0.96, 0.97, 0.98), (0.62, 0.67, 0.72), (0.98, 0.97, 0.94)
GREEN, RED, AMBER, DARK = (0.13, 0.62, 0.36), (0.84, 0.22, 0.20), (0.85, 0.58, 0.10), (0.15, 0.16, 0.18)

s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
c = cairo.Context(s)
c.set_source_rgb(*BG)
c.paint()


def text(x, y, t, size, rgb, weight=cairo.FONT_WEIGHT_NORMAL, family="Inter"):
    c.select_font_face(family, cairo.FONT_SLANT_NORMAL, weight)
    c.set_font_size(size)
    c.set_source_rgb(*rgb)
    c.move_to(x, y)
    c.show_text(t)


def rrect(x, y, w, h, r):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -1.5708, 0)
    c.arc(x + w - r, y + h - r, r, 0, 1.5708)
    c.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    c.arc(x + r, y + r, r, 3.1416, 4.7124)
    c.close_path()


# left: name and promise
text(80, 200, "Receipts", 96, INK, cairo.FONT_WEIGHT_BOLD)
text(84, 262, "Independent verification", 40, INK)
text(84, 312, "for AI agent work", 40, INK)
for i, line in enumerate(["Your agent says \"done\".", "Receipts re-runs the tests, checks what",
                          "changed, and signs a receipt."]):
    text(84, 384 + i * 36, line, 26, MUTED)
text(84, 560, "Claude Code · Codex · Cursor · MCP · GitHub Action · MIT", 21, MUTED)
text(84, 594, "github.com/aichallenge20m-ui/receipts", 22, GREEN, cairo.FONT_WEIGHT_BOLD)

# right: a paper receipt with a zig-zag bottom edge
x0, y0, w = 760, 90, 420
c.set_source_rgb(*PAPER)
c.move_to(x0, y0)
c.line_to(x0 + w, y0)
c.line_to(x0 + w, y0 + 420)
teeth, tw = 14, w / 14
for i in range(teeth):
    c.line_to(x0 + w - (i + 0.5) * tw, y0 + 440)
    c.line_to(x0 + w - (i + 1) * tw, y0 + 420)
c.close_path()
c.fill()

mono = "DejaVu Sans Mono"
text(x0 + 30, y0 + 52, "RECEIPT #5f7db3e5", 22, DARK, cairo.FONT_WEIGHT_BOLD, mono)
c.set_source_rgb(0.75, 0.74, 0.70)
c.set_dash([6, 6])
c.set_line_width(2)
c.move_to(x0 + 30, y0 + 74)
c.line_to(x0 + w - 30, y0 + 74)
c.stroke()
c.set_dash([])

rows = [(GREEN, "tests run by Receipts"), (GREEN, "scope held"), (RED, "regression test added"),
        (RED, "new test fails on old code"), (AMBER, "\"deployed\": no evidence")]
for i, (col, label) in enumerate(rows):
    y = y0 + 118 + i * 46
    c.set_source_rgb(*col)
    c.arc(x0 + 44, y - 7, 11, 0, 6.2832)
    c.fill()
    text(x0 + 68, y, label, 20, DARK, family=mono)

rrect(x0 + 30, y0 + 350, w - 60, 50, 8)
c.set_source_rgb(*RED)
c.fill()
text(x0 + 52, y0 + 383, "OUTCOME: FAILED", 22, (1, 1, 1), cairo.FONT_WEIGHT_BOLD, mono)

s.write_to_png(OUT)
print(OUT)

"""Render a terminal-style demo GIF of Receipts from real captured output."""
from PIL import Image, ImageDraw, ImageFont

W, H = 1120, 720
PAD_X, TOP, LH = 26, 58, 25
ROWS = (H - TOP - 16) // LH
BG, BAR = (13, 17, 23), (30, 36, 46)
C = dict(txt=(208, 213, 219), dim=(125, 137, 152), green=(74, 222, 128), red=(255, 107, 107),
         yellow=(250, 204, 21), cyan=(125, 211, 252), white=(240, 243, 246))
mono = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 18)
bold = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 18)
sym = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 46)
mid = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
CW = mono.getlength("M")
SYMS = {"✔": "green", "✘": "red", "⚠": "yellow"}


def clean(s):
    return s.replace("⚠️", "⚠").replace("✅", "✔").replace("❌", "✘")


def line_style(s):
    if s.startswith("#"):
        return "dim", mono
    if s.startswith("RECEIPT #"):
        return "cyan", bold
    if s.startswith("Verdict:"):
        return ("green" if "✔" in s else "red"), bold
    if s.startswith("Contract drafted"):
        return "green", bold
    return "txt", mono


def draw_line(d, y, s):
    x = PAD_X
    if s.startswith("$ "):
        d.text((x, y), "$", font=bold, fill=C["green"])
        d.text((x + 2 * CW, y), s[2:], font=mono, fill=C["white"])
        return
    color, font = line_style(s)
    for ch in s:
        if ch in SYMS:
            d.text((x, y - 1), ch, font=sym, fill=C[SYMS[ch]])
        else:
            d.text((x, y), ch, font=font, fill=C[color])
        x += CW


def frame(lines, cursor=False):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 38], fill=BAR)
    for i, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse([18 + i * 22, 13, 30 + i * 22, 25], fill=col)
    d.text((W / 2 - 120, 10), "receipts: AI agent demo", font=mono, fill=C["dim"])
    vis = lines[-ROWS:]
    for i, s in enumerate(vis):
        draw_line(d, TOP + i * LH, s)
    if cursor:
        last = vis[-1] if vis else ""
        x = PAD_X + len(last) * CW
        y = TOP + (len(vis) - 1) * LH
        d.rectangle([x + 2, y + 2, x + CW, y + 20], fill=C["green"])
    return im


frames, durs = [], []


def add(lines, ms, cursor=False):
    frames.append(frame(lines, cursor))
    durs.append(ms)


def typed(lines, text, hold=500):
    base = list(lines)
    for i in range(0, len(text) + 1, 3):
        add(base + [text[:i]], 45, cursor=True)
    add(base + [text], hold, cursor=True)
    return base + [text]


def output(lines, out, per=60, hold=0):
    cur = list(lines)
    for s in out:
        cur.append(s)
        add(cur, per)
    if hold:
        add(cur, hold)
    return cur


read = lambda p: [clean(l.rstrip("\n")) for l in open(p)]
init_out = read("/tmp/out_init.txt")[:5]
lie = read("/tmp/out_lie.txt")
lie = [l for l in lie if not l.startswith("contract ")]
cut = lie.index("Problems:")
v = next(i for i, l in enumerate(lie) if l.startswith("Verdict:"))
lie_out = lie[:cut] + lie[v:v + 1] + ["", "Feedback for the agent:",
                                      "  1. tests fail: assert add(2, 3) == 5  →  got -1",
                                      "  2. Your claims are false: \"Fixed the bug\", \"All tests pass\""]
honest = [l for l in read("/tmp/out_honest.txt") if not l.startswith("contract ") and not l.startswith("Signed")]
MSG = 'Fixed the bug in calc.py. All tests pass. Deployed to staging.'

# Scene 1
L = output([], ["# 1. Before the agent starts, lock the definition of done", ""], per=300)
L = typed(L, '$ receipts init --task "fix add() in calc.py" --allow calc.py')
L = output(L, init_out, per=110, hold=2200)

# Scene 2
L = output([], ["# 2. The agent says it's done:", f'#    "{MSG}"', ""], per=400)
L = typed(L, '$ receipts verify --claim "$AGENT_SAYS"', hold=700)
L = output(L, lie_out, per=90, hold=4200)

# Scene 3
L = output([], ["# 3. Blocked, so the agent actually fixes the bug", ""], per=400)
L = typed(L, '$ receipts verify --claim "Fixed calc.py. All tests pass."', hold=700)
L = output(L, honest, per=90, hold=3200)

# End card
im = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(im)
for text, font, y, col in [("Receipts", big, 250, C["white"]), ("Proof, not promises, for AI agents' \"done\"", mid, 325, C["txt"]),
                           ("Claude Code · Cursor · Codex · GitHub PRs", mid, 375, C["dim"]),
                           ("github.com/aichallenge20m-ui/receipts", mid, 450, C["green"])]:
    d.text(((W - d.textlength(text, font=font)) / 2, y), text, font=font, fill=col)
frames.append(im)
durs.append(3500)

pal = [f.convert("P", palette=Image.ADAPTIVE, colors=32) for f in frames]
pal[0].save("/home/claude/receipts/docs/demo.gif", save_all=True, append_images=pal[1:], duration=durs, loop=0)
print(len(frames), "frames,", round(sum(durs) / 1000, 1), "s")

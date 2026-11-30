"""Render docs/images/forgetting-curve.svg from the project's FSRS scheduler.

Run from the repository root: python3 docs/images/forgetting-curve.py
"""
import sys
sys.path.insert(0, "src")
from english_memorizer.schedule import next_review, WEIGHTS, DAY

W, H = 720, 500
L, R_, T, B = 64, 24, 140, 60
X0, X1, Y0, Y1 = 0, 90, 0.5, 1.0
w20 = WEIGHTS[20]
factor = 0.9 ** (-1 / w20) - 1
def recall(t, s): return (1 + factor * t / s) ** -w20
def x(d): return L + (d - X0) / (X1 - X0) * (W - L - R_)
def y(r): return T + (Y1 - r) / (Y1 - Y0) * (H - T - B)

reviews, t, prev = [], 0, None
while t <= X1:
    n = next_review(prev, "yes", t * DAY)
    reviews.append((t, n["stability"]))
    prev = {**n, "reviewed": t * DAY}
    t = n["due"] // DAY

def path(points): return "M" + " L".join(f"{x(a):.1f},{y(b):.1f}" for a, b in points)
segs = []
for i, (start, s) in enumerate(reviews):
    end = reviews[i + 1][0] if i + 1 < len(reviews) else X1
    pts = [(start + k * (end - start) / 80, recall(k * (end - start) / 80, s)) for k in range(81)]
    segs.append(pts)
review_path = " ".join(path(p) for p in segs)
# vertical jumps back to 100% at each review
jumps = " ".join(f"M{x(a):.1f},{y(segs[i][-1][1]):.1f} L{x(a):.1f},{y(1):.1f}"
                 for i, (a, _) in enumerate(reviews[1:]))
s0 = reviews[0][1]
baseline = path([(k * X1 / 160, recall(k * X1 / 160, s0)) for k in range(161)])

grid = []
for r in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
    grid.append(f'<line class="grid" x1="{L}" x2="{W-R_}" y1="{y(r):.1f}" y2="{y(r):.1f}"/>'
                f'<text class="tick" x="{L-8}" y="{y(r)+4:.1f}" text-anchor="end">{int(r*100)}%</text>')
for d in range(0, 91, 15):
    grid.append(f'<text class="tick" x="{x(d):.1f}" y="{H-B+18}" text-anchor="middle">{d}</text>')
markers = "".join(
    f'<circle class="dot" cx="{x(a):.1f}" cy="{y(1):.1f}" r="5"><title>Review on day {a}: stability {s:.0f} days</title></circle>'
    + (f'<text class="lab" x="{x(a)+7:.1f}" y="{y(1)-9:.1f}">day {a}</text>' if a else '') for a, s in reviews)

svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-labelledby="t d">
<title id="t">Predicted recall of one word answered yes at every review</title>
<desc id="d">FSRS-6 forgetting curves from this project's scheduler. Reviews on days {", ".join(str(a) for a, _ in reviews)} each reset recall to 100%, and each later curve falls more slowly. Without reviews, recall falls below 90% after 2 days and to about {recall(X1, s0)*100:.0f}% by day {X1}.</desc>
<style>
  .bg {{ fill: #ffffff; }} .grid {{ stroke: #e6e6e6; stroke-width: 1; }}
  .tick, .axis {{ fill: #666666; font: 12px -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }}
  .axis {{ font-size: 13px; }} .lab {{ fill: #191919; font: 12px -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }}
  .head {{ fill: #191919; font: 600 15px -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }}
  .target {{ stroke: #9c9c9c; stroke-width: 1.5; stroke-dasharray: 5 4; }}
  .main {{ stroke: #257de0; stroke-width: 2; fill: none; stroke-linejoin: round; }}
  .jump {{ stroke: #257de0; stroke-width: 1; stroke-dasharray: 2 3; }}
  .base {{ stroke: #9c9c9c; stroke-width: 2; fill: none; stroke-dasharray: 6 4; }}
  .dot {{ fill: #257de0; stroke: #ffffff; stroke-width: 2; }}
  @media (prefers-color-scheme: dark) {{
    .bg {{ fill: #191919; }} .grid {{ stroke: #333333; }} .tick, .axis {{ fill: #9c9c9c; }}
    .lab, .head {{ fill: #efefef; }} .main, .jump {{ stroke: #338ced; }} .dot {{ fill: #338ced; stroke: #191919; }}
    .base, .target {{ stroke: #777777; }}
  }}
</style>
<rect class="bg" width="{W}" height="{H}" rx="8"/>
<text class="head" x="{L}" y="30">Each review flattens the forgetting curve</text>
<text class="head" x="{L}" y="54">每次复习都让遗忘曲线更平缓</text>
<line class="main" x1="{L}" x2="{L+22}" y1="80" y2="80"/><text class="tick" x="{L+30}" y="84">Reviewed when recall nears 90% · 按时复习</text>
<line class="base" x1="{L}" x2="{L+22}" y1="102" y2="102"/><text class="tick" x="{L+30}" y="106">Never reviewed · 不复习</text>
{"".join(grid)}
<line class="target" x1="{L}" x2="{W-R_}" y1="{y(0.9):.1f}" y2="{y(0.9):.1f}"/>
<text class="tick" x="{W-R_}" y="{y(0.9)-6:.1f}" text-anchor="end">90% target · 目标回忆率</text>
<path class="base" d="{baseline}"/>
<path class="jump" d="{jumps}"/>
<path class="main" d="{review_path}"/>
{markers}
<text class="axis" x="{(L+W-R_)/2:.0f}" y="{H-14}" text-anchor="middle">Days since first study · 首次学习后的天数</text>
<text class="axis" transform="translate(16 {(T+H-B)/2:.0f}) rotate(-90)" text-anchor="middle">Predicted recall · 预测回忆率</text>
</svg>
'''
open("docs/images/forgetting-curve.svg", "w").write(svg)
print(reviews, round(recall(X1, s0), 3))

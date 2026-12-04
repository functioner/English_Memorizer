"""Render the flow diagrams in docs/images/ as plain SVG.

GitHub's mobile app shows Mermaid source instead of a diagram, so the docs use
these SVG files. Run from the repository root after changing a diagram:

    python3 docs/images/diagrams.py
"""

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent
FONT = '-apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif'
STYLE = f"""
  .bg {{ fill: #ffffff; }}
  .box {{ fill: #f4f7fb; stroke: #257de0; stroke-width: 1.5; }}
  .store {{ fill: #eaf2fc; stroke: #257de0; stroke-width: 2; }}
  .ask {{ fill: #fff6e5; stroke: #d28e05; stroke-width: 1.5; }}
  .group {{ fill: none; stroke: #9c9c9c; stroke-width: 1; stroke-dasharray: 5 4; }}
  .en {{ fill: #191919; font: 600 13px {FONT}; }}
  .zh {{ fill: #444444; font: 13px {FONT}; }}
  .lab {{ fill: #555555; font: 12px {FONT}; }}
  .gtitle {{ fill: #666666; font: 600 12px {FONT}; }}
  .edge {{ stroke: #666666; stroke-width: 1.5; fill: none; }}
  .dash {{ stroke-dasharray: 5 4; }}
  .head {{ fill: #666666; }}
  @media (prefers-color-scheme: dark) {{
    .bg {{ fill: #191919; }}
    .box {{ fill: #22262c; stroke: #338ced; }}
    .store {{ fill: #1d2a3a; stroke: #338ced; }}
    .ask {{ fill: #2e2716; stroke: #d28e05; }}
    .group {{ stroke: #777777; }}
    .en {{ fill: #efefef; }} .zh {{ fill: #c8c8c8; }} .lab, .gtitle {{ fill: #9c9c9c; }}
    .edge {{ stroke: #9c9c9c; }} .head {{ fill: #9c9c9c; }}
  }}
"""


class Diagram:
    def __init__(self, width, height, title, desc):
        self.w, self.h, self.title, self.desc = width, height, title, desc
        self.parts = []

    def group(self, x, y, w, h, title):
        self.parts.append(f'<rect class="group" x="{x}" y="{y}" width="{w}" height="{h}" rx="10"/>'
                          f'<text class="gtitle" x="{x + 12}" y="{y + 18}">{escape(title)}</text>')

    def node(self, cx, cy, w, en, zh, kind="box", h=52):
        self.parts.append(f'<rect class="{kind}" x="{cx - w / 2}" y="{cy - h / 2}" width="{w}" '
                          f'height="{h}" rx="{h / 2 if kind == "ask" else 8}"/>')
        self.parts.append(f'<text class="en" x="{cx}" y="{cy - 4}" text-anchor="middle">{escape(en)}</text>')
        self.parts.append(f'<text class="zh" x="{cx}" y="{cy + 14}" text-anchor="middle">{escape(zh)}</text>')

    def edge(self, points, label=None, at=None, anchor="start", dashed=False):
        d = "M" + " L".join(f"{x},{y}" for x, y in points)
        self.parts.append(f'<path class="edge{" dash" if dashed else ""}" d="{d}"/>')
        (x1, y1), (x2, y2) = points[-2], points[-1]
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        left = (x2 - 9 * ux + 4.5 * uy, y2 - 9 * uy - 4.5 * ux)
        right = (x2 - 9 * ux - 4.5 * uy, y2 - 9 * uy + 4.5 * ux)
        self.parts.append(f'<path class="head" d="M{x2},{y2} L{left[0]:.1f},{left[1]:.1f} '
                          f'L{right[0]:.1f},{right[1]:.1f} Z"/>')
        if label:
            self.text(at, label, anchor)

    def line(self, points):
        self.parts.append('<path class="edge" d="M' + " L".join(f"{x},{y}" for x, y in points) + '"/>')

    def text(self, at, label, anchor="start"):
        x, y = at
        for i, line in enumerate(label.split("\n")):
            self.parts.append(f'<text class="lab" x="{x}" y="{y + i * 16}" text-anchor="{anchor}">'
                              f'{escape(line)}</text>')

    def save(self, name):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
               f'height="{self.h}" role="img" aria-labelledby="t d">\n'
               f'<title id="t">{escape(self.title)}</title>\n<desc id="d">{escape(self.desc)}</desc>\n'
               f'<style>{STYLE}</style>\n<rect class="bg" width="{self.w}" height="{self.h}" rx="10"/>\n'
               + "\n".join(self.parts) + "\n</svg>\n")
        (OUT / name).write_text(svg)


def pipeline():
    d = Diagram(680, 610, "How Agentic Vocabulary Builder works",
                "Seven GRE word lists provide GRE glosses and about 12,000 headwords. Headwords are fetched from "
                "Merriam-Webster and curated against the GRE meanings. GRE glosses, curated senses, and "
                "pronunciations from Wiktionary and ipa-dict are built into the study database, which drives "
                "chat study with FSRS. A wrong card feeds back into curation.")
    w = 200
    d.node(340, 40, w, "7 GRE word lists", "7 个 GRE 词表")
    d.node(120, 140, w, "GRE glosses", "词表原始释义")
    d.node(340, 140, w, "~12,000 headwords", "拼写审核后的词头")
    d.node(340, 240, w, "Merriam-Webster entries", "韦氏词典原始数据")
    d.node(120, 240, w, "Wiktionary · ipa-dict", "音标与真人发音")
    d.node(340, 340, w, "Senses matched to GRE", "按 GRE 考点对齐的义项")
    d.node(340, 450, w, "Study database", "学习数据库", kind="store")
    d.node(560, 450, 190, "Chat study with FSRS", "对话式复习")
    d.edge([(290, 66), (170, 114)], "seed", (196, 86))
    d.edge([(340, 66), (340, 114)])
    d.edge([(340, 166), (340, 214)], "fetch", (348, 194))
    d.edge([(340, 266), (340, 314)], "curate", (348, 294))
    d.edge([(340, 366), (340, 424)], "build", (348, 399))
    d.edge([(20, 140), (10, 140), (10, 462), (240, 462)])
    d.edge([(120, 266), (120, 440), (240, 440)])
    d.text((150, 433), "build")
    d.edge([(440, 450), (465, 450)])
    d.edge([(560, 424), (560, 340), (440, 340)], "wrong card?\n纠错", (568, 372), dashed=True)
    d.text((340, 520), "Study starts from the GRE glosses on day one.\n"
           "第一天就能用词表释义开始学，对齐后的韦氏义项随后替换进来。", anchor="middle")
    d.text((340, 570), "Rebuilding keeps every review · 重建数据库不会丢失学习进度", anchor="middle")
    d.save("how-it-works.svg")


def study_loop():
    d = Diagram(680, 560, "The study loop",
                "The agent asks one word with no hints. You answer yes, unsure, or no, and it reveals the "
                "meaning, IPA, and audio. FSRS reschedules the word: yes when recall nears 90%, unsure within "
                "24 hours, no in 10 minutes. A mistaken rating can be amended. Due words come first, then up "
                "to 10 new words a day.")
    w = 260
    d.node(360, 40, w, "Ask one word, no hints", "只显示单词")
    d.node(360, 140, w, "Do you remember it?", "还记得吗？", kind="ask")
    d.node(360, 250, w, "Reveal meaning, IPA, audio", "揭晓释义、音标、发音")
    d.node(360, 360, w, "FSRS reschedules", "FSRS 安排下次复习")
    d.node(360, 490, w, "Due queue", "待复习队列", kind="store")
    d.edge([(360, 66), (360, 114)])
    d.edge([(360, 166), (360, 224)], "yes 记得 · unsure 模糊 · no 忘了", (370, 199))
    d.edge([(360, 276), (360, 334)])
    d.edge([(360, 386), (360, 464)], "yes: when recall nears 90%\nunsure: within 24 h\nno: in 10 min",
           (370, 408))
    d.edge([(490, 250), (580, 250), (580, 360), (490, 360)],
           "Rated wrong?\n评错了？\namend 更正", (588, 290), dashed=True)
    d.edge([(230, 490), (40, 490), (40, 40), (230, 40)])
    d.text((52, 250), "Due words first,\nthen up to 10 new\n先复习到期词，\n再学新词")
    d.save("study-loop.svg")


def data_locations():
    d = Diagram(680, 590, "Where each kind of data lives",
                "The Merriam-Webster API fills raw lookups in the private submodule, and curation writes curated "
                "senses beside them. The typo audit checks raw lookups and records spelling decisions in the "
                "public repository, which holds headwords, source references, and those decisions. GRE glosses, pronunciations, the quota ledger, and the study database stay on the "
                "study host. Build reads curated senses, the public word files, GRE glosses, and pronunciations "
                "into the study database.")
    w = 250
    d.node(500, 34, 230, "Merriam-Webster API", "韦氏 API", h=44)
    d.group(60, 76, 600, 104, "Private submodule · 私有子模块")
    d.node(210, 136, w, "a.json … z.json", "curated senses 对齐后的义项")
    d.node(500, 136, w, "responses/", "raw lookups 原始查询结果")
    d.edge([(500, 56), (500, 110)], "fetch", (508, 86))
    d.edge([(375, 136), (335, 136)], "curate", (355, 126), anchor="middle")
    d.edge([(590, 162), (590, 250), (487, 250)], "audit 纠错", (598, 214))
    d.group(60, 196, 600, 92, "Public repo · 公开仓库")
    d.node(285, 250, 400, "words/ · headwords.json", "headwords, sources, spelling decisions 词头与拼写决定")
    d.group(60, 304, 600, 270, "Study host only · 仅学习主机")
    d.node(210, 366, w, "local/evidence", "GRE glosses 词表释义")
    d.node(500, 366, w, "local/pronunciations", "IPA, audio links 音标与发音")
    d.node(210, 486, w, "state/vocab.sqlite3", "reviews, comments 学习记录", kind="store")
    d.node(500, 486, w, "responses.sqlite3", "quota ledger, fetch only 配额记录")
    for y in (136, 250, 366):
        d.line([(85, y), (30, y)])
    d.edge([(30, 136), (30, 486), (85, 486)], "build", (36, 430))
    d.edge([(500, 392), (300, 460)])
    d.save("data-flow.svg")


def custom_list():
    d = Diagram(680, 470, "Study your own word list",
                "Give the agent your word list as CSV, a spreadsheet, or text. It writes headword files and "
                "gloss files into a separate data folder. Build loads them, with optional pronunciations, into "
                "a separate study database, and study works the same way as with the GRE list.")
    w = 300
    d.node(340, 40, w, "Your word list: CSV, Excel, text", "你的词表：TOEFL、雅思、考研……")
    d.node(340, 150, w, "words/ + local/evidence/", "词头文件 + 释义文件")
    d.node(340, 260, w, "Separate study database", "独立的学习数据库", kind="store")
    d.node(340, 370, w, "Same chat study", "同样的对话式复习")
    d.node(590, 205, 150, "Pronunciations", "音标与发音（可选）")
    d.edge([(340, 66), (340, 124)], "the agent converts it · AI 帮你转换", (350, 100))
    d.edge([(340, 176), (340, 234)], "build", (350, 210))
    d.edge([(590, 231), (590, 260), (490, 260)])
    d.edge([(340, 286), (340, 344)])
    d.text((340, 430), "GRE progress stays in its own database · GRE 的学习进度互不影响", anchor="middle")
    d.save("custom-list.svg")


def remote_study():
    d = Diagram(780, 470, "Study anywhere from one server",
                "The tool runs on your own server. From a phone, the Claude or Codex app connects to the agent "
                "on the server through remote control; from a laptop, Codex or Claude Code connects over SSH. "
                "The agent fetches entries from the Merriam-Webster API with your own key, curates them into "
                "dictionary data, rebuilds the study database, and runs study on it. The study database can be "
                "backed up, encrypted, to Google Drive. Every device continues the same progress.")
    d.node(300, 60, 220, "Phone: Claude, Codex apps", "手机：Claude / Codex App")
    d.node(560, 60, 220, "Laptop: Codex, Claude Code", "电脑：Codex、Claude Code")
    d.group(200, 150, 390, 260, "Your server · 你的服务器")
    d.node(390, 225, 320, "Claude Code or Codex in tmux", "常驻的 AI 智能体")
    d.node(285, 345, 150, "MW dictionary data", "韦氏词典数据")
    d.node(495, 345, 150, "Study database", "学习进度", kind="store")
    d.node(90, 345, 160, "Merriam-Webster API", "韦氏词典服务器")
    d.node(695, 345, 150, "Google Drive", "加密备份")
    d.edge([(380, 86), (380, 199)], "Remote Control", (388, 140))
    d.edge([(500, 86), (500, 199)], "SSH", (508, 140))
    d.edge([(285, 251), (285, 319)], "fetch · curate", (293, 289))
    d.edge([(495, 251), (495, 319)], "study", (503, 289))
    d.edge([(170, 345), (210, 345)])
    d.edge([(360, 345), (420, 345)], "rebuild", (390, 337), anchor="middle")
    d.edge([(570, 345), (620, 345)], "backup", (595, 337), anchor="middle", dashed=True)
    d.text((90, 392), "your own API key\n自备密钥", anchor="middle")
    d.text((695, 392), "optional · 可选", anchor="middle")
    d.text((390, 445), "Pick up where you left off on any device · 换设备也能接着学", anchor="middle")
    d.save("study-anywhere.svg")

if __name__ == "__main__":
    pipeline()
    study_loop()
    data_locations()
    custom_list()
    remote_study()

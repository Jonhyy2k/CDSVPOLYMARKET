"""Writes a page that shows every label next to the rules, for João to check: reports/label_check.html"""
from html import escape as e
from pathlib import Path

from cdspoly.cli import HOME
from cdspoly.llm.contract import EVENTS, LABELS
from score import accepted, load, load_names

MARK = {"counts": ("Yes", "yes"), "does not count": ("No", "no"), "unclear": ("?", "open")}
STYLE = """body{font:13px/1.4 Arial,sans-serif;margin:16px;color:#111}h1{font-size:18px}h2{font-size:14px;margin:22px 0 4px}table{border-collapse:collapse}
th,td{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:top}thead th{background:#111;color:#ffb000;font-size:11px;position:sticky;top:0}
.yes{background:#dcefdc}.no{background:#f3dcdc}.open{background:#eee}td.m{text-align:center;white-space:nowrap}td.d{white-space:nowrap}details{margin:4px 0;max-width:900px}
pre{white-space:pre-wrap;font:12px/1.4 Arial,sans-serif;background:#f7f7f7;padding:8px}summary{cursor:pointer}li{margin:2px 0}"""


def _cell(label):
    marks = [MARK[a] for a in accepted(label)]
    return f'<td class="m {marks[0][1]}">{" or ".join(m for m, _ in marks)}</td>'


def page(cases):
    either = lambda v: " or ".join(str(a) for a in accepted(v))
    head = "".join(f"<th>{e(LABELS[n])}</th>" for n in EVENTS)
    rows, texts = "", ""
    for n, c in enumerate(cases, 1):
        if "events" in c:
            rows += (f'<tr><td>{n}</td><td><a href="#r{n}">{e(c["question"])}</a></td><td>{e(either(c["kind"]))}</td><td>{e(either(c["company"]))}</td><td class="d">{c["deadline"]}</td><td class="d">{e(either(c["later"]))}</td><td>{e(str(c["cik"]))}</td>'
                     + "".join(_cell(c["events"][x]) for x in EVENTS) + "</tr>")
        else:
            rows += f'<tr><td>{n}</td><td><a href="#r{n}">{e(c["question"])}</a></td><td colspan="{5 + len(EVENTS)}">Not about a company\'s bankruptcy or default, so it must be refused</td></tr>'
        notes = "".join(f"<li>{e(x)}</li>" for x in c["notes"])
        texts += f'<details open id="r{n}"><summary><b>{n}. {e(c["question"])}</b></summary>{f"<ul>{notes}</ul>" if notes else ""}<pre>{e(c["rules"])}</pre></details>'
    named = "".join(f'<tr><td>{e(x["name"])}</td><td>{e(x["what"])}</td><td>{x["cik"]}</td></tr>' for x in load_names())
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Label check</title><style>{STYLE}</style></head><body>
<h1>Are these 25 readings right?</h1>
<p>Each column asks: if only this happens before the deadline, does the market pay YES? <span class="yes">Yes</span>, <span class="no">No</span>, or <span class="open">?</span> when the rules leave real doubt. Where two are given, both are accepted.</p>
<p><b>Rows 1 to 5, 6 to 8 and 9 to 12 are three groups with nearly the same rules.</b> Only small wording, dates, amounts and the sentence that defines the company differ, so read one of each group in full and only that sentence in the others. Click a market to jump to its rules. Reply with the row and column of anything that looks wrong.</p>
<table><thead><tr><th>#</th><th>Market</th><th>Kind</th><th>Company</th><th>Deadline</th><th>Later events until</th><th>SEC number</th>{head}</tr></thead><tbody>{rows}</tbody></table>
<h2>Rules, and why I chose a label where it is not obvious</h2>{texts}
<h2>Loosely named companies: which one in the SEC's list is it?</h2><table><thead><tr><th>Name</th><th>What it is</th><th>SEC number</th></tr></thead><tbody>{named}</tbody></table></body></html>"""


if __name__ == "__main__":
    path = HOME / "reports" / "label_check.html"
    path.parent.mkdir(exist_ok=True)
    path.write_text(page(load()), encoding="utf-8")
    print(path)

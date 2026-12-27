"""The workbook, rebuilt from scratch on every run. Formulas are live: change a blue cell on Inputs and everything follows.

Python writes the raw figures and the formulas. It does not write results, except where a cell says so.
"""
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.series import DataPoint
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as letter

from ..model.cds import accrued
from ..sources.edgar import FILING_DAYS
from ..llm.contract import EVENTS, LABELS
from .text import BY_CLAUDE, FLAGS, KINDS, SIDES, claude_sources, no_evidence, rewards_note, stamp

BLACK, AMBER, GREY, BLUE, GREEN, FAINT = "111111", "FFB000", "EDEDED", "0000FF", "008000", "666666"
PCT, PCT1, BP, USD, CENTS, SHARES, DAY = "0.00%;(0.00%);-", "0.0%;(0.0%);-", '#,##0" bp"', "$#,##0;($#,##0);-", "$#,##0.00;($#,##0.00);-", "#,##0.00;(#,##0.00);-", "d mmm yyyy"
MILLIONS = '$#,##0,,"m";($#,##0,,"m");-'
NEWTON_STEPS = 20           # recovers the rate to 12 digits for spreads from 6 to 40,000 bp
IMPOSSIBLE = "1E+99"        # stands in for infinity, so that medians still work
SPREADS = (25, 50, 100, 200, 300, 500, 1000, 1500, 2000, 3000)
ODDS = (0.005, 0.01, 0.02, 0.03, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3)

_LINE = Border(bottom=Side(style="thin", color="D9D9D9"))


def _percent(ref, digits=0):
    """Formula text for a percentage inside a sentence. FIXED follows the computer's decimal separator; TEXT("0.0%") does not."""
    return f'FIXED({ref}*100,{digits},TRUE)&"%"'


def _dollars(ref):
    return f'"$"&FIXED({ref},0,TRUE)'


class Page:
    def __init__(self, book, title, heading, subtitle, widths):
        self.sheet = s = book.create_sheet(title)
        book.pages.append(self)
        s.sheet_view.showGridLines = False
        s.column_dimensions["A"].width = 2
        for n, width in enumerate(widths, 2):
            s.column_dimensions[letter(n)].width = width
        self.headers = []
        for row in (1, 2):
            for n in range(1, max(len(widths) + 2, 22)):
                s.cell(row, n).fill = PatternFill("solid", fgColor=BLACK)
        s["B1"], s["B2"] = heading, subtitle
        s["B1"].font, s["B2"].font = Font(name="Arial", size=14, bold=True, color=AMBER), Font(name="Arial", size=9, color="DDDDDD")
        s.row_dimensions[1].height = 22
        s.page_setup.orientation, s.page_setup.fitToWidth, s.page_setup.fitToHeight = "landscape", 1, 0
        s.sheet_properties.pageSetUpPr.fitToPage = True

    def _style(self, ref, size, color, bold, fmt, wrap, line):
        c = self.sheet[ref]
        c.font = Font(name="Arial", size=size, bold=bold, color=color)
        c.alignment = Alignment(wrap_text=wrap, vertical="top" if wrap else None)
        if fmt:
            c.number_format = fmt
        if line:
            c.border = _LINE

    def text(self, ref, value, size=10, bold=False, wrap=False, color="000000", line=True):
        """Words, including ones from outside: a leading = stays a character and never becomes a formula."""
        c = self.sheet[ref]
        c.value = "".join(ch for ch in str(value) if ch.isprintable() or ch == "\n")[:32000]
        c.data_type = "s"
        self._style(ref, size, color, bold, None, wrap, line)
        if c.value in ("-", "none", "n/a", "not settled", "over the ceiling", "over ceiling", "not found"):
            c.alignment = Alignment(horizontal="right")

    def number(self, ref, value, fmt):
        self.sheet[ref] = value
        self._style(ref, 10, BLUE, False, fmt, False, True)

    def formula(self, ref, value, fmt=None, bold=False, size=10):
        self.sheet[ref] = value
        self._style(ref, size, FAINT if size <= 8 else GREEN if "!" in value else "000000", bold, fmt, False, size > 8)

    def working(self, ref, value, fmt="General"):
        self.sheet[ref] = value
        self._style(ref, 8, FAINT, False, fmt, False, False)

    def section(self, row, title):
        self.text(f"B{row}", title, size=11, bold=True, line=False)

    def heads(self, row, names, first=2, size=9):
        for n, name in enumerate(names, first):
            ref = f"{letter(n)}{row}"
            if str(name).startswith("="):
                self.formula(ref, name, bold=True, size=size)
            else:
                self.text(ref, name, size=size, bold=True, wrap=True)
            self.sheet[ref].fill = PatternFill("solid", fgColor=GREY)
            self.sheet[ref].alignment = Alignment(wrap_text=True, vertical="center")
            self.headers.append(ref)

    def line_up(self):
        """Headers sit over their numbers: right where the cell below holds a figure, left where it holds words."""
        for ref in self.headers:
            below = self.sheet[ref].offset(row=1)
            if below.number_format != "General" or below.alignment.horizontal == "right":
                self.sheet[ref].alignment = Alignment(wrap_text=True, vertical="center", horizontal="right")


def _chart_basics(chart, title):
    chart.title, chart.roundedCorners, chart.legend = title, False, None
    chart.title.overlay = False
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.y_axis.majorGridlines = None


# ---------- sheets, each returning the cells that others link to ----------
def _inputs(book, r):
    p = Page(book, "Inputs", "INPUTS", "Blue = typed or fetched figure you can change. Black = formula. Green = link to another sheet. Grey = working.", (44, 14, 14, 14, 14, 80))
    at, row = {}, 4

    def add(key, label, values, fmt, note):
        nonlocal row
        p.text(f"B{row}", label)
        for n, v in enumerate(values if isinstance(values, (list, tuple)) else [values]):
            ref = f"{letter(3 + n)}{row}"
            if isinstance(v, str) and v.startswith("="):
                p.formula(ref, v, fmt)
            elif isinstance(v, str):
                p.text(ref, v, color=BLUE)
            else:
                p.number(ref, v, fmt)
            at.setdefault(key, []).append(f"Inputs!$C${row}".replace("$C$", f"${letter(3 + n)}$"))
        p.text(f"G{row}", note, size=9)
        row += 1

    p.section(row, "Contract and rates"); row += 1
    add("asof", "Date of this report (US Eastern)", r.asof, DAY, f"Prices fetched {stamp(r.market.source.retrieved_at)}")
    add("cutoff", "Contract cut-off (US Eastern)", r.entry.cutoff, DAY, "registry.yaml. " + ("Confirmed" if r.entry.confirmed else "NOT CONFIRMED yet"))
    add("years", "Years to cut-off", f"=(C{row - 1}-C{row - 2})/365", "0.0000", "Days / 365")
    add("tbill", "1-year T-bill yield", r.tbill, "0.00%", f"FRED DGS1, {r.tbill_day:%d %b %Y}. Also the discount rate for CDS")
    add("growth", "Growth of $1 in a T-bill to the cut-off", f"=(1+C{row - 1})^C{row - 2}", "0.00000", "(1 + yield) ^ years")
    add("fee", "Polymarket taker fee rate", r.market.fee_rate, "0.00%;(0.00%);0.00%", "From this market's settings. Fee per share = rate x price x (1 - price)")
    w = r.rewards
    add("rewards", "Holding reward rate, a year", "not known" if w.pays is None or w.pays and w.rate is None else w.rate or 0, "0.00%;(0.00%);0.00%", rewards_note(r) if w.problem or not w.pays
        else "Polymarket's documentation. Paid on the middle price of the shares held. Polymarket can change or stop it at any time")
    row += 1
    p.section(row, "Credit"); row += 1
    add("method", "Method used", r.used.name if r.used else "None", None, "Type another method's name from the Credit sheet to switch: " + ", ".join(m.name for m in r.methods))
    add("base", "Base recovery", r.config.base, "0%", "Market convention for senior unsecured debt is 40%")
    add("levels", "Recovery levels tested", r.config.recoveries, "0%", "config.yaml")
    add("ratios", "Odds of YES as a multiple of the default odds", r.ratios, "0.00", f"config.yaml, {r.entry.kind} contract. A judgement, not an estimate from data")
    if r.used and any(m.name == "Rating history" for m in r.methods):
        add("rates", "S&P default rate for its rating: 1 year, 2 years", next(r.config.default_rates[b] for b in r.config.default_rates if f"for {b};" in r.methods[-1].detail), "0.00%", r.config.default_rates_source)
    row += 1
    p.section(row, "Orders"); row += 1
    add("sizes", "Order sizes, US$ including fee", r.config.sizes, USD, "config.yaml")
    add("round", "Order to buy and sell straight back, US$", r.config.round_trip, USD, "config.yaml")
    return {k: v if k in ("levels", "ratios", "sizes", "rates") else v[0] for k, v in at.items()}


def _credit(book, r, i):
    """Odds by method, the trades behind the CDS figure, and the working that turns an upfront into a default rate."""
    recoveries = [i["base"], *i["levels"], "0"]                 # the last column is the lowest odds any recovery allows
    n = len(recoveries)
    odds_col = lambda k: letter(6 + k)                          # F onwards
    heads = [f'="At "&{_percent(i["base"])}&" (base)"'] + [f'="At "&{_percent(l)}' for l in i["levels"]] + ["At 0%: lowest possible"]
    p = Page(book, "Credit", "DEFAULT ODDS", "Odds of default by the cut-off, by method and recovery rate", (24, 13, 13, 13) + (13,) * n + (13,) * 6)
    p.section(4, "All methods")
    p.heads(5, ["Method", "Grade", "Spread", "Dated"] + heads)
    top = 6
    last = top + max(len(r.methods), 1) - 1
    used_row = last + 1
    trades_row = used_row + len(r.methods) + 4
    trades = r.estimate.selection.trades if r.methods and r.methods[0].name == "CDS trades" else []
    signs = 1 if r.estimate.selection.sign_settled else 2
    lines = [(t, sign) for sign in range(signs) for t in trades]
    m = len(trades)
    first = trades_row + 2                                      # first trade line; after them one median line per sign
    medians = first + len(lines)
    work = medians + signs + 3

    if not r.methods:
        p.text(f"B{top}", no_evidence(r), line=False)
    for k, method in enumerate(r.methods):
        row = top + k
        p.text(f"B{row}", method.name); p.text(f"C{row}", method.grade); p.sheet[f"E{row}"] = method.dated
        p._style(f"E{row}", 10, BLUE, False, DAY, False, True)
        flags = f" Flags: {', '.join(method.flags)}." if method.flags else ""
        p.text(f"B{used_row + 2 + k}", f"{method.name}: {method.detail}.{flags} Source: {method.source}", size=9, line=False)
        if method.name == "CDS trades":
            if method.settled and method.spread is not None:
                p.formula(f"D{row}", f"=MEDIAN(K{first}:K{first + m - 1})*10000", BP)
            else:
                p.text(f"D{row}", "over the ceiling" if method.settled else "not settled")
            for c in range(n):
                if method.settled:
                    p.formula(f"{odds_col(c)}{row}", f"={letter(12 + c)}{medians}", PCT)
                else:
                    p.text(f"{odds_col(c)}{row}", "not settled")
        elif method.name == "Rating history":
            p.text(f"D{row}", "-")
            one, two = i["rates"]
            for c in range(n):
                p.formula(f"{odds_col(c)}{row}", f'=IF({i["years"]}<=1,1-(1-{one})^{i["years"]},IF({i["years"]}<=2,{one}+({two}-{one})*({i["years"]}-1),"past the table"))', PCT)
        else:
            p.number(f"D{row}", method.spread * 1e4, BP)
            for c, rec in enumerate(recoveries):
                p.formula(f"{odds_col(c)}{row}", f'=1-EXP(-D{row}/10000*{i["years"]}/(1-{rec}))', PCT)
    pick = lambda col: f'=IFERROR(INDEX({col}${top}:{col}${last},MATCH({i["method"]},$B${top}:$B${last},0)),"none")'
    p.text(f"B{used_row}", "Used", bold=True)
    p.formula(f"C{used_row}", pick("C"), bold=True)
    for c in range(n):
        p.formula(f"{odds_col(c)}{used_row}", pick(odds_col(c)), PCT, bold=True)
    at = {"grade": f"Credit!$C${used_row}", "base": f"Credit!$F${used_row}", "odds": [f"Credit!${odds_col(1 + k)}${used_row}" for k in range(len(i["levels"]))],
          "floor": f"Credit!${odds_col(n - 1)}${used_row}"}
    if not trades:
        p.section(trades_row, "No CDS trades are used")
        return at

    p.section(trades_row, "CDS trades used. An upfront is refitted at every recovery level; a reported spread is not")
    p.heads(trades_row + 1, ["Traded", "Matures", "Years", "Coupon", "Upfront paid", "Who paid", "Accrued interest", "Clean upfront to buyer", "Reported spread", "Quoted at 40% recovery"] + heads)
    steps_from = 9                                              # column I holds the first guess
    final = letter(steps_from + NEWTON_STEPS)
    pd_col = letter(steps_from + NEWTON_STEPS + 1)
    work_row = lambda level, line: work + 2 + level * (len(lines) + 1) + line
    for k, (t, sign) in enumerate(lines):
        row = first + k
        start = f"DATE(YEAR(B{row}),MONTH(B{row})-MOD(MONTH(B{row}),3),20)"
        earlier = f"DATE(YEAR(B{row}),MONTH(B{row})-MOD(MONTH(B{row}),3)-3,20)"
        p.number(f"B{row}", t.traded, DAY); p.number(f"C{row}", t.maturity, DAY)
        p.formula(f"D{row}", f"=(C{row}-B{row})/365", "0.00")
        if t.clean:
            buyer = t.clean[sign] > accrued(t.coupon, t.traded)
            p.number(f"E{row}", t.coupon, "0.00%"); p.number(f"F{row}", t.cash, "0.0000%")
            p.text(f"G{row}", "buyer" if buyer else "seller", color=BLUE)
            p.formula(f"H{row}", f"=E{row}*(B{row}-IF({start}>B{row},{earlier},{start})+1)/360", "0.0000%")
            p.formula(f"I{row}", f'=H{row}+IF(G{row}="buyer",F{row},-F{row})', "0.0000%;(0.0000%)")
            p.text(f"J{row}", "-")
        else:
            for col in "EFGHI":
                p.text(f"{col}{row}", "-")
            p.number(f"J{row}", t.reported_spread, "0.00%")
        if t.spreads[sign] is None:
            p.text(f"K{row}", "over the ceiling")
        else:
            p.number(f"K{row}", t.spreads[sign], "0.00%")
        for c in range(n):
            p.formula(f"{letter(12 + c)}{row}", f'=IF({pd_col}{work_row(c, k)}>1,"impossible",{pd_col}{work_row(c, k)})', PCT)
    for sign in range(signs):
        p.text(f"B{medians + sign}", "Median" if signs == 1 else ("Median if the lower value is right", "Median if the higher value is right")[sign], bold=True)
        for c in range(n):
            block = f"{pd_col}{work_row(c, sign * m)}:{pd_col}{work_row(c, sign * m + m - 1)}"
            p.formula(f"{letter(12 + c)}{medians + sign}", f'=IF(MEDIAN({block})>1,"impossible",MEDIAN({block}))', PCT, bold=True)

    p.text(f"B{work}", "Working: default rate per year that makes the contract worth its clean upfront, found with Newton's method. Nothing to change here.", size=8, color=FAINT, line=False)
    for c, rec in enumerate(recoveries):
        for col, name in zip(("B", "C", "D", "E", "F", "G", "H", "I", final, pd_col),
                             ("Trade line", "Recovery", "Clean upfront", "Coupon", "Years", "Discount rate", "Reported spread", "First guess", "Default rate", "Odds")):
            p.text(f"{col}{work_row(c, 0) - 1}", name, size=8, color=FAINT, line=False)
        for k, (t, _) in enumerate(lines):
            row, trade = work_row(c, k), first + k
            p.working(f"B{row}", f"=ROW(B{trade})"); p.working(f"C{row}", f"={rec}", "0%"); p.working(f"F{row}", f"=D{trade}", "0.00"); p.working(f"G{row}", f"={i['tbill']}", "0.00%")
            if not t.clean:
                p.working(f"H{row}", f"=J{trade}", "0.00%")
                p.working(f"{final}{row}", f"=H{row}/(1-C{row})", "0.000000")
            else:
                p.working(f"D{row}", f"=I{trade}", "0.0000%"); p.working(f"E{row}", f"=E{trade}", "0.00%"); p.working(f"I{row}", 0.0001, "0.000000")
                for step in range(NEWTON_STEPS):
                    h = f"{letter(steps_from + step)}{row}"
                    x, u, cpn, y = f"($G{row}+{h})", f"$D{row}", f"$E{row}", f"$F{row}"
                    a, k1 = f"((1-EXP(-{x}*{y}))/{x})", f"((1-$C{row})*{h}-{cpn})"
                    slope = f"((1-$C{row})*{a}+{k1}*({y}*EXP(-{x}*{y})-{a})/{x})"
                    p.working(f"{letter(steps_from + step + 1)}{row}", f"=IF({u}>=1-$C{row},{IMPOSSIBLE},{h}-({k1}*{a}-{u})/{slope})", "0.000000")
            p.working(f"{pd_col}{row}", f"=IF({final}{row}>1E+50,{IMPOSSIBLE},1-EXP(-{final}{row}*{i['years']}))", "0.0000%")
    return at


def _depth(book, r, i, credit):
    sizes = i["sizes"]
    k = len(sizes)
    width = 9 + k                                               # columns in each half
    p = Page(book, "Depth", "ORDER BOOK DEPTH", f"Every open order, {stamp(r.book.source.retrieved_at)}. Buying NO means hitting YES bids, because one YES plus one NO pays $1", (28,) + (14,) * (2 * width + 1))
    head = 11 + k + 4                                           # header row of the level tables
    first = head + 1
    p.heads(4, ["Fees included", "NO: average cost", "NO: share filled", "YES: average cost", "YES: share filled"])
    halves = {}
    for name, start, levels in (("NO", 2, sorted(r.book.bids, reverse=True)), ("YES", 2 + width + 1, sorted(r.book.asks))):
        col = lambda n, start=start: letter(start + n)
        end = first + max(len(levels), 1) - 1
        halves[name] = {"col": col, "end": end, "levels": levels, "range": lambda n, col=col, end=end: f"{col(n)}${first}:{col(n)}${end}"}
        p.text(f"{col(0)}{head - 1}", "Buy NO, or sell YES" if name == "NO" else "Buy YES, or sell NO", size=11, bold=True, line=False)
        p.heads(head, ["YES bid" if name == "NO" else "YES ask", "Shares", f"{name} price", f"{name} cost with fee", "$ at this level", "$ before it"]
                + [f'="Spent of "&{_dollars(s)}' for s in sizes] + [f'="Spent of "&{_dollars(i["round"])}&" (in and out)"', f"{'YES' if name == 'NO' else 'NO'} sold back here", "Received"], first=start)
    for name, other in (("NO", "YES"), ("YES", "NO")):
        h, col = halves[name], halves[name]["col"]
        if not h["levels"]:
            p.text(f"{col(0)}{first}", "no orders")
            continue
        for n, (price, shares) in enumerate(h["levels"]):
            row = first + n
            p.number(f"{col(0)}{row}", price, "0.000"); p.number(f"{col(1)}{row}", shares, SHARES)
            p.formula(f"{col(2)}{row}", f"=1-{col(0)}{row}" if name == "NO" else f"={col(0)}{row}", "0.000")
            p.formula(f"{col(3)}{row}", f"={col(2)}{row}+{i['fee']}*{col(2)}{row}*(1-{col(2)}{row})", "0.0000")
            p.formula(f"{col(4)}{row}", f"={col(3)}{row}*{col(1)}{row}", CENTS)
            p.formula(f"{col(5)}{row}", f"=SUM({col(4)}${first}:{col(4)}{row})-{col(4)}{row}", CENTS)
            for c, size in enumerate([*sizes, i["round"]]):
                p.formula(f"{col(6 + c)}{row}", f"=MAX(0,MIN({col(4)}{row},{size}-{col(5)}{row}))", CENTS)
            if halves[other]["levels"]:                         # shares bought on the other side are sold back into this one
                o = halves[other]
                bought = f"SUMPRODUCT({o['range'](6 + k)}/{o['range'](3)})"
                sell = f"{col(0)}{row}" if name == "NO" else f"(1-{col(0)}{row})"
                p.formula(f"{col(7 + k)}{row}", f"=MAX(0,MIN({col(1)}{row},{bought}-(SUM({col(1)}${first}:{col(1)}{row})-{col(1)}{row})))", SHARES)
                p.formula(f"{col(8 + k)}{row}", f"={col(7 + k)}{row}*({sell}-{i['fee']}*{sell}*(1-{sell}))", CENTS)
    at = {}
    for c, size in enumerate(sizes):
        p.formula(f"B{5 + c}", f"={size}", USD)
    rows = {"capacity": 5 + k, "reward": 6 + k, "capacity_with": 7 + k, "loss": 8 + k, "unsold": 9 + k}
    best, quotes = 10 + k, 11 + k
    for key, label in (("capacity", "Capacity: $ that still beat a T-bill"), ("reward", "Holding rewards, $ a share"), ("capacity_with", "Capacity with rewards"), ("loss", "Lost buying and selling back"), ("unsold", "Shares nobody would buy back")):
        p.text(f"B{rows[key]}", label)
    for name, column in (("NO", "C"), ("YES", "E")):
        h, o = halves[name], halves["YES" if name == "NO" else "NO"]
        R = h["range"]
        side = at[name] = {"price": f"Depth!${column}${best}", **{key: f"Depth!${column}${rows[key]}" for key in ("capacity", "reward", "capacity_with", "loss")}, "average": []}
        for c, size in enumerate(sizes):
            ref = f"{column}{5 + c}"
            side["average"].append(f"Depth!${column}${5 + c}")
            if h["levels"]:
                p.formula(ref, f"=SUM({R(6 + c)})/SUMPRODUCT({R(6 + c)}/{R(3)})", "0.0000")
                p.formula(f"{chr(ord(column) + 1)}{5 + c}", f"=SUM({R(6 + c)})/{size}", "0%")
            else:
                p.text(ref, "no orders"); p.text(f"{chr(ord(column) + 1)}{5 + c}", "-")
        middle = f"(C{quotes}+E{quotes})/2"
        p.formula(f"{column}{rows['reward']}", f'=IF({i["rewards"]}=0,0,IF(AND(ISNUMBER({i["rewards"]}),ISNUMBER(C{quotes}),ISNUMBER(E{quotes})),{i["rewards"]}*{i["years"]}*{f"(1-{middle})" if name == "NO" else middle},"-"))',
                  "0.0000;(0.0000);-")
        if h["levels"]:
            wins = f"(1-{credit['base']})" if name == "NO" else credit["base"]
            reward = f"{column}{rows['reward']}"
            p.formula(f"{column}{rows['capacity_with']}", f'=IF(AND(ISNUMBER({credit["base"]}),ISNUMBER({reward})),SUMPRODUCT(({R(3)}<({wins}+{reward})/{i["growth"]})*{R(4)}),"n/a")', USD)
            p.formula(f"{column}{rows['capacity']}", f'=IF(ISNUMBER({credit["base"]}),SUMPRODUCT(({R(3)}<{wins}/{i["growth"]})*{R(4)}),"n/a")', USD)
            p.formula(f"{column}{best}", f"=MIN({R(2)})", "0.000")
            back, sold = (f"SUM({o['range'](8 + k)})", f"SUM({o['range'](7 + k)})") if o["levels"] else ("0", "0")
            p.formula(f"{column}{rows['loss']}", f"=SUM({R(6 + k)})-{back}", CENTS)
            p.formula(f"{column}{rows['unsold']}", f"=SUMPRODUCT({R(6 + k)}/{R(3)})-{sold}", SHARES)
        else:
            p.text(f"{column}{best}", "none")
            for key in rows:
                if key != "reward":
                    p.text(f"{column}{rows[key]}", "n/a")
    p.text(f"B{best}", "Best price")
    bid, ask = halves["NO"], halves["YES"]
    p.text(f"B{quotes}", "Best YES bid, best YES ask")
    for column, h, f in (("C", bid, "MAX"), ("E", ask, "MIN")):
        if h["levels"]:
            p.formula(f"{column}{quotes}", f"={f}({h['range'](0)})", "0.0%")
        else:
            p.text(f"{column}{quotes}", "none")
    at["bid"], at["ask"] = f"Depth!$C${quotes}", f"Depth!$E${quotes}"
    return at


def _edge(book, r, i, credit, depth):
    n = len(i["ratios"])
    p = Page(book, "Edge", "EDGE AFTER COSTS", "Expected return over a T-bill, per dollar spent at the best price. A verdict describes the numbers; it is not advice to trade", (52,) + (14,) * (n + 2) + (60,))
    at, row = {}, 4
    for name in ("NO", "YES"):
        p.section(row, f"Buy {name}")
        labels = ["Best price", "Cost with fee", "True odds of YES at which it only matches a T-bill", "CDS spread at that point, base recovery", "Return over a T-bill at base recovery, multiple of 1",
                  "Harshest multiple for this side", "Verdict", "Return over a T-bill with holding rewards, base recovery", "Verdict with holding rewards"]
        price, cost, limit, spread, base, harsh, verdict, base_with, verdict_with = (f"C{row + 1 + k}" for k in range(len(labels)))
        for k, label in enumerate(labels):
            p.text(f"B{row + 1 + k}", label, bold=k in (6, 8))
        wins = lambda pd, ratio: f"(1-MIN(1,{pd}*{ratio}))" if name == "NO" else f"MIN(1,{pd}*{ratio})"
        ret = lambda pd, ratio: f'=IF(AND(ISNUMBER({pd}),ISNUMBER(${cost[0]}${cost[1:]})),{wins(pd, ratio)}/${cost[0]}${cost[1:]}-{i["growth"]},"-")'
        p.formula(price, f"={depth[name]['price']}", "0.000")
        p.formula(cost, f'=IF(ISNUMBER({price}),{price}+{i["fee"]}*{price}*(1-{price}),"none")', "0.0000")
        p.formula(limit, f'=IF(ISNUMBER({cost}),{"1-" if name == "NO" else ""}{cost}*{i["growth"]},"-")', PCT)
        p.formula(spread, f'=IF(ISNUMBER({limit}),IF(AND({limit}>0,{limit}<1),-LN(1-{limit})*(1-{i["base"]})/{i["years"]}*10000,"none"),"-")', '#,##0.0" bp"')
        p.formula(base, ret(credit["base"], 1), PCT)
        p.formula(harsh, f'={"MAX" if name == "NO" else "MIN"}({i["ratios"][0]}:{i["ratios"][-1].split("!")[1]})', "0.00")
        head = row + 11
        p.heads(head, ["Recovery (down), odds of YES as a multiple of default odds (across)"] + [f'="x"&FIXED({ratio},2,TRUE)' for ratio in i["ratios"]] + ["Harshest"])
        for k, (level, pd) in enumerate(zip(i["levels"], credit["odds"])):
            line = head + 1 + k
            p.formula(f"B{line}", f'={_percent(level)}&" recovery, default odds "&IF(ISNUMBER({pd}),{_percent(pd, 2)},{pd})')
            for c, ratio in enumerate([*i["ratios"], f"$C${harsh[1:]}"]):
                p.formula(f"{letter(3 + c)}{line}", ret(pd, ratio), PCT)
        column = letter(3 + n)
        block = f"{column}{head + 1}:{column}{head + len(i['levels'])}"
        judge = lambda more: f'IF(OR({credit["grade"]}="A",{credit["grade"]}="B"),IF(ISNUMBER({base}),IF({base}{more}<=0,"NO EDGE",IF(MIN({block}){more}>0,"ROBUST","BASE ONLY")),"NO VERDICT"),"NO VERDICT")'
        reward = depth[name]["reward"]
        p.formula(verdict, f"={judge('')}", bold=True)
        p.formula(base_with, f'=IF(AND(ISNUMBER({base}),ISNUMBER({reward})),{base}+{reward}/{cost},"-")', PCT)
        p.formula(verdict_with, f'=IF(ISNUMBER({reward}),{judge(f"+{reward}/{cost}")},"not known")', bold=True)
        at[name] = {**{key: f"Edge!${ref[0]}${ref[1:]}" for key, ref in (("verdict", verdict), ("verdict_with", verdict_with), ("base", base), ("base_with", base_with))}, "limit": f"Edge!${limit[0]}${limit[1:]}", "spread": f"Edge!${spread[0]}${spread[1:]}",
                    "grid": [[f"Edge!${letter(3 + c)}${head + 1 + k}" for c in range(n)] for k in range(len(i["levels"]))]}
        row = head + len(i["levels"]) + 3
    p.text(f"B{row}", "ROBUST: positive at every possible recovery level with the harshest multiple. BASE ONLY: positive at base recovery with a multiple of 1, but not at all levels.", size=9, line=False)
    p.text(f"B{row + 1}", "NO VERDICT: evidence below grade B, a payment whose direction is not settled, a price impossible at base recovery, or nothing for sale.", size=9, line=False)
    p.text(f"B{row + 2}", "Holding rewards are counted up to the cut-off at today's middle price. The main verdict and the tables leave them out, because Polymarket can change or stop them at any time.", size=9, line=False)
    return at


def _sensitivity(book, r, i, depth):
    p = Page(book, "Sensitivity", "SENSITIVITY", "How wrong can the inputs be before the edge disappears? Expected return over a T-bill", (30,) + (11,) * len(ODDS))
    cost = lambda price: f"({price}+{i['fee']}*({price})*(1-({price})))"
    row = 4
    for name in ("NO", "YES"):
        price = depth[name]["price"]
        p.section(row, f"Buy {name} at the best price: CDS spread (down) and recovery (across)")
        p.heads(row + 1, ["CDS spread"] + [f'={_percent(l)}' for l in i["levels"]])
        for k, spread in enumerate(SPREADS):
            line = row + 2 + k
            p.number(f"B{line}", spread, BP)
            for c, level in enumerate(i["levels"]):
                pd = f"(1-EXP(-$B{line}/10000*{i['years']}/(1-{level})))"
                p.formula(f"{letter(3 + c)}{line}", f'=IF(ISNUMBER({price}),({"1-" + pd if name == "NO" else pd})/{cost(price)}-{i["growth"]},"-")', PCT1)
        row += len(SPREADS) + 3
        p.section(row, f"Buy {name}: YES price (down) and true odds of YES (across)")
        p.heads(row + 1, ["YES price"])
        for c, odds in enumerate(ODDS):
            ref = f"{letter(3 + c)}{row + 1}"
            p.number(ref, odds, "0.0%")
            p.sheet[ref].fill = PatternFill("solid", fgColor=GREY)
        quote = depth["bid" if name == "NO" else "ask"]
        for k in range(-3, 4):
            line = row + 5 + k
            p.formula(f"B{line}", f'=IF(ISNUMBER({quote}),MIN(0.99,MAX(0.01,{quote}+({k}/100))),"-")', "0.0%")
            for c in range(len(ODDS)):
                odds, yes = f"{letter(3 + c)}${row + 1}", f"$B{line}"
                win, pay = (f"(1-{odds})", f"(1-{yes})") if name == "NO" else (odds, yes)
                p.formula(f"{letter(3 + c)}{line}", f'=IF(ISNUMBER({yes}),{win}/{cost(pay)}-{i["growth"]},"-")', PCT1)
        row += 11


def _contract(book, r):
    how = "Read by Claude; code checked that each quote is in the rules" if r.contract else "Terms were read by keyword only"
    p = Page(book, "Contract", "CONTRACT", f"{how}. Read the rules before relying on them", (34, 110))
    rows = [("Question", r.market.question), ("Address", f"https://polymarket.com/market/{r.market.slug}"), ("Condition ID", r.market.condition_id), ("Company", r.entry.company.name), ("Kind", KINDS[r.entry.kind]),
            ("Cut-off, US Eastern", f"{r.entry.cutoff:%d %b %Y} (registry.yaml)"), ("Cut-off found in the rules", f"{r.terms.cutoff:%d %b %Y}" if r.terms.cutoff else "not found"),
            ("Polymarket's end date", f"{r.market.api_end:%d %b %Y}")]
    rows += r.warnings + ([] if r.contract else [(flag, f"“{quote}”") for flag, quote in r.terms.flags])
    for n, (label, value) in enumerate(rows, 4):
        p.text(f"B{n}", label); p.text(f"C{n}", value, wrap=True)
    n = len(rows) + 5
    if r.contract:
        p.section(n, "Does it pay YES on this alone?")
        p.heads(n + 1, ["Event", "Answer, and the words in the rules"])
        n += 2
        for name in EVENTS:
            ruling = getattr(r.contract.value.events, name)
            p.text(f"B{n}", LABELS[name]); p.text(f"C{n}", "Unclear from the rules" if ruling.answer == "unclear" else f"{'Yes' if ruling.answer == 'counts' else 'No'}: “{' '.join(ruling.quote.split())}”", wrap=True)
            n += 1
        for u in r.contract.value.doubts:
            p.text(f"B{n}", "Doubt"); p.text(f"C{n}", f"{u.point} “{' '.join(u.quote.split())}”", wrap=True)
            n += 1
        n += 1
    p.section(n, "Rules, as published")
    for line in filter(None, (l.strip() for l in r.market.rules.splitlines())):
        n += 1
        p.text(f"C{n}", line, size=9, wrap=True)
        p.sheet.row_dimensions[n].height = min(400, 13 * (len(line) // 128 + 1))


def _case(book, r):
    p = Page(book, "Case", "CASE FOR AND AGAINST", BY_CLAUDE, (110, 70))
    if not r.case:
        p.text("B4", "Not available. The reason is on the Sources sheet", line=False)
        return
    n = 4
    for side, title in SIDES:
        p.section(n, title)
        p.heads(n + 1, ["Point", "Facts behind it"])
        n += 2
        for text, facts in getattr(r.case, side):
            p.text(f"B{n}", text, wrap=True); p.text(f"C{n}", "; ".join(facts) or "-", size=9, wrap=True)
            n += 1
        n += 1


def _trades(book, r):
    p = Page(book, "CDS", "CDS TRADES", f"Every DTCC report on this company in the last {r.config.limits.oldest_days} days, and why each one was or was not used", (22, 12, 12, 9, 15, 12, 12, 13, 13, 18, 46, 32, 9))
    p.heads(4, ["DTCC ID", "Traded", "Matures", "Coupon", "Notional", "Upfront paid", "Reported spread", "Spread, lower", "Spread, higher", "Status", "Reason not used", "Who paid the upfront", "Venue"])
    used = {t.id for t in r.estimate.selection.trades}
    for n, t in enumerate(sorted(r.trades, key=lambda t: t.executed, reverse=True), 5):
        p.text(f"B{n}", t.id, size=9)
        p.number(f"C{n}", t.traded, DAY)
        for col, value, fmt in (("D", t.maturity, DAY), ("E", t.coupon, "0.00%"), ("G", t.cash, "0.000%"), ("H", t.reported_spread and t.reported_spread * 1e4, BP)):
            p.number(f"{col}{n}", value, fmt) if value is not None else p.text(f"{col}{n}", "-")
        p.text(f"F{n}", t.notional)
        for col, s in (("I", t.spreads[0] if t.spreads else "-"), ("J", t.spreads[-1] if len(t.spreads) > 1 else "-")):
            p.text(f"{col}{n}", "over ceiling" if s is None else s) if s is None or s == "-" else p.number(f"{col}{n}", s * 1e4, BP)
        p.text(f"K{n}", "used" if t.id in used else "rejected" if t.rejected else "usable, not used")
        p.text(f"L{n}", t.rejected or "-"); p.text(f"M{n}", t.settled_by or ("-" if t.rejected else "not settled")); p.text(f"N{n}", t.venue or "-")
    p.sheet.freeze_panes = "C5"
    p.sheet.auto_filter.ref = f"B4:N{max(5, 4 + len(r.trades))}"


def _company(book, r):
    """Figures as filed, added up with formulas. Returns the cells holding the totals."""
    p = Page(book, "Company", "COMPANY", f"{r.entry.company.name}. As filed with the SEC. For reading alongside the odds; nothing here enters them", (46, 16, 14, 66, 9, 14, 24))
    c, row, at = r.company, 4, {}
    if not c or not c.figures:
        p.text("B4", "Figures not available", bold=True)
        reasons = [m for m in r.missing if m.startswith("Company figures")]
        for row, reason in enumerate(reasons, 5):
            p.text(f"B{row}", reason, line=False)
        row += 2
    else:
        f = c.figures

        def put(label, figure):
            nonlocal row
            p.text(f"B{row}", label)
            p.number(f"C{row}", figure.value, MILLIONS)
            p.number(f"D{row}", figure.end, DAY)
            for col, words in zip("EFH", (figure.tag, figure.form, figure.accession)):
                p.text(f"{col}{row}", words, size=9)
            p.number(f"G{row}", figure.filed, DAY)
            row += 1
            return f"C{row - 1}"

        def total(key, label, formula):
            nonlocal row
            p.text(f"B{row}", label, bold=True)
            p.formula(f"C{row}", formula, MILLIONS, bold=True) if formula else p.text(f"C{row}", "not found")
            if key:
                at[key] = f"Company!C{row}" if formula else None
            row += 1
            return f"C{row - 1}"

        def balance(label, name):
            return [put(label, part) for part in (f[name].parts or (f[name],))] if name in f else []

        def year(key, label, figure):
            """The cell with a 12-month figure, below the cells it is worked out from."""
            if figure is None:
                return total(key, f"{label}, last 12 months", None)
            if " + " in figure.tag:
                each = [year(None, f"{label} {n}", part) for n, part in enumerate(figure.parts, 1)]
                return total(key, f"{label}, last 12 months", plus(each))
            if not figure.parts:
                if key:
                    at[key] = f"Company!C{row}"
                return put(f"{label}, last 12 months", figure)
            full, now, before = (put(f"{label}, {span}", part) for span, part in zip(("last full year", "this year to date", "same period last year"), figure.parts))
            return total(key, f"{label}, last 12 months", f"={full}+{now}-{before}")

        plus = lambda cells: "=" + "+".join(cells)
        p.section(row, "Balance sheet"); row += 1
        p.heads(row, ["Measure", "US$", "Period end", "XBRL tag", "Form", "Filed", "SEC accession number"]); row += 1
        cash = balance("Cash", "cash")
        both = cash + (balance("Short-term investments", "investments") if cash else [])
        total("cash", "Cash and short-term investments" if len(both) > 1 else "Cash, no short-term investments found", plus(both) if cash else None)
        due = balance("Debt due within a year", "debt_due")
        due_all = due + (balance("Short-term borrowings", "short_debt") if due else [])
        due_total = total("debt_due", "All debt due within a year", plus(due_all) if due else None)
        later = balance("Debt due later", "debt_later")
        total("debt", "Debt", plus([due_total] + later) if due and later else None)
        row += 1
        p.section(row, "Cash flow"); row += 1
        p.heads(row, ["Measure", "US$", "Period end", "XBRL tag", "Form", "Filed", "SEC accession number"]); row += 1
        cash_flow, spending = year("cash_flow", "Operating cash flow", f.get("cash_flow")), year("capital_spending", "Capital spending", f.get("capital_spending"))
        total("free_cash_flow", "Free cash flow, last 12 months", f"={cash_flow}-{spending}" if c.free_cash_flow is not None else None)
        p.text(f"B{row}", "Debt is what the balance sheet calls debt. Operating leases are not in it.", size=9, line=False)
        row += 2
    p.section(row, f"8-Ks of the last {FILING_DAYS} days"); row += 1
    if c and c.filings:
        p.heads(row, ["What it reports", "Watched", "Filed", "Address", "Form"]); row += 1
        for filing in c.filings:
            p.text(f"B{row}", ", ".join(f"{meaning} ({number})" for number, meaning in filing.items) or "no items given", size=9, wrap=True)
            p.text(f"C{row}", "yes" if filing.watch else "-")
            p.number(f"D{row}", filing.filed, DAY)
            p.text(f"E{row}", filing.url, size=9, wrap=True); p.text(f"F{row}", filing.form, size=9)
            row += 1
    else:
        p.text(f"B{row}", "None" if c and c.filings is not None else "Not available", line=False)
    if r.events:
        row += 1
        p.section(row, "What Claude found in the watched ones. Code checked that each quote is in the filing"); row += 1
        p.heads(row, ["In plain words", "Kind", "Filed", "The words in the filing"]); row += 1
        for x in r.events:
            p.text(f"B{row}", x.fact.summary, size=9, wrap=True); p.text(f"C{row}", x.fact.event, size=9, wrap=True)
            p.number(f"D{row}", x.filing.filed, DAY)
            p.text(f"E{row}", " ".join(x.fact.quote.split()), size=9, wrap=True)
            row += 1
    return at


def _history(book, r, past):
    p = Page(book, "History", "HISTORY", "Every live run of this market, oldest first. Does Polymarket move towards credit?", (22, 11, 11, 11, 13, 16, 9, 14, 14, 14))
    p.heads(4, ["Time", "YES bid", "YES ask", "Mid", "Default odds, base", "Method", "Grade", "Mid less default odds", "Verdict on NO", "Verdict on YES"])
    for n, h in enumerate(past, 5):
        p.text(f"B{n}", stamp(h.time))
        for col, v in (("C", h.bid), ("D", h.ask), ("F", h.odds)):
            p.number(f"{col}{n}", v, PCT) if v is not None else p.text(f"{col}{n}", "-")
        p.formula(f"E{n}", f'=IF(COUNT(C{n}:D{n})=2,AVERAGE(C{n}:D{n}),"-")', PCT)
        p.formula(f"I{n}", f'=IF(COUNT(E{n}:F{n})=2,E{n}-F{n},"-")', "0.00%;-0.00%;0.00%")
        for col, v in (("G", h.method), ("H", h.grade), ("J", h.no), ("K", h.yes)):
            p.text(f"{col}{n}", v or "-")
    if len(past) > 1:
        chart = LineChart()
        _chart_basics(chart, "Odds of YES: Polymarket mid (black) and credit (amber)")
        for column, colour in ((5, BLACK), (6, "D08A00")):
            chart.add_data(Reference(p.sheet, min_col=column, min_row=4, max_row=4 + len(past)), titles_from_data=True)
            line = chart.series[-1]
            line.graphicalProperties.line.solidFill, line.graphicalProperties.line.width, line.smooth = colour, 22000, False
        chart.set_categories(Reference(p.sheet, min_col=2, min_row=5, max_row=4 + len(past)))
        chart.y_axis.number_format, chart.width, chart.height = "0%", 24, 9
        p.sheet.add_chart(chart, f"B{7 + len(past)}")


def _sources(book, r):
    p = Page(book, "Sources", "SOURCES", "Where each figure came from, when it was fetched, and how good it is", (30, 95, 24, 70))
    p.heads(4, ["What", "Where", "Fetched", "Quality"])
    times = sorted(s.retrieved_at for s in r.dtcc_sources)
    rows = [("Market, rules, fee", r.market.source.url, stamp(r.market.source.retrieved_at), "Direct from Polymarket"), ("Order book", r.book.source.url, stamp(r.book.source.retrieved_at), "Direct from Polymarket"),
            ("CDS trades", "https://pddata.dtcc.com", f"{stamp(times[0])}" if times else "-", f"{len(times)} daily files of public trade reports. Trades, not quotes"),
            ("T-bill yield", r.tbill_source.url, stamp(r.tbill_source.retrieved_at), f"FRED, value for {r.tbill_day:%d %b %Y}")]
    if r.rewards.source:
        rows.append(("Holding reward rate", r.rewards.source.url, stamp(r.rewards.source.retrieved_at), "Polymarket's documentation. Can change at any time"))
    for m in r.methods:
        fetched = stamp(r.index_source.retrieved_at) if m.name == "Index for its rating" else f"typed in, dated {m.dated:%d %b %Y}"
        if m.name != "CDS trades":
            rows.append((m.name, r.index_source.url if m.name == "Index for its rating" else m.source, fetched, f"Grade {m.grade}. {m.detail}"))
    rows += [(what, s.url, stamp(s.retrieved_at), "The company's own filings. Quarterly figures are not audited") for what, s in (r.company.sources if r.company else ())]
    rows += [(f"{what}, by Claude", model, stamp(time), "Quotes checked by code. The reading itself can be wrong") for what, model, time in claude_sources(r)]
    rows += [("Missing", text, "-", "-") for text in r.missing] + [("Missing", f"DTCC file for {d:%d %b %Y}", "-", "Not published when asked") for d in r.dtcc_missing]
    for n, line in enumerate(rows, 5):
        for col, value in zip("BCDE", line):
            p.text(f"{col}{n}", value, size=9, wrap=col in "CE")


def _summary(book, r, i, credit, depth, edge):
    p = Page(book, "Summary", "POLYMARKET AGAINST CREDIT", f"{r.entry.company.name}. {KINDS[r.entry.kind]} by {r.entry.cutoff:%d %b %Y}. As of {stamp(r.market.source.retrieved_at)}. Change the blue cells on Inputs; everything here follows",
             (40, 16, 16, 4, 34, 16, 16, 16))
    p.text("B4", r.market.question, size=12, bold=True, line=False)
    as_text = lambda ref, digits=1: f'IF(ISNUMBER({ref}),{_percent(ref, digits)},{ref})'
    p.formula("B5", f'="Polymarket: "&{as_text(depth["bid"])}&" bid, "&{as_text(depth["ask"])}&" ask. Credit: "&{as_text(credit["base"], 2)}&" at "&{_percent(i["base"])}&" recovery, grade "&{credit["grade"]}&"."')
    p.formula("B6", f'="Buying NO: "&{edge["NO"]["verdict"]}&". Buying YES: "&{edge["YES"]["verdict"]}&"."', bold=True)
    p.heads(8, ["Odds of YES", "Odds"])
    odds = [("Polymarket bid", depth["bid"]), ("Polymarket ask", depth["ask"])] + [(f'="Credit at "&{_percent(l)}&" recovery"', o) for l, o in zip(i["levels"], credit["odds"])]
    for n, (label, ref) in enumerate(odds, 9):
        p.formula(f"B{n}", label) if label.startswith("=") else p.text(f"B{n}", label)
        p.formula(f"C{n}", f"={ref}", PCT)
    end = 8 + len(odds)
    p.heads(8, ["Key figures", "NO", "YES"], first=6)
    rows = [("Verdict", "verdict", edge, None), ("Return over a T-bill, base", "base", edge, PCT), ("Verdict with holding rewards", "verdict_with", edge, None), ("Return with holding rewards, base", "base_with", edge, PCT), ("Matches a T-bill at true odds of", "limit", edge, PCT), ("Dollars that beat a T-bill", "capacity", depth, USD), ("The same with holding rewards", "capacity_with", depth, USD), ("Lost buying and selling back", "loss", depth, CENTS)]
    for n, (label, key, table, fmt) in enumerate(rows, 9):
        p.text(f"F{n}", label)
        for col, side in (("G", "NO"), ("H", "YES")):
            p.formula(f"{col}{n}", f"={table[side][key]}", fmt, bold=key.startswith("verdict"))
    n = max(end, 8 + len(rows)) + 2
    p.section(n, "Evidence")
    notes = [f"Method: {r.used.name}, grade {r.used.grade}. {r.used.detail}" if r.used else "No usable credit evidence"]
    limits = r.config.limits
    notes += [f"{f}: {FLAGS[f].format(recent=limits.recent_days, oldest=limits.oldest_days)}" for f in (r.used.flags if r.used else ())]
    notes += [f"{flag}: {text}" for flag, text in r.warnings] + [f"Missing. {t}" for t in r.missing] + ([] if r.rewards.problem else [rewards_note(r)])
    notes += ["CDS odds include a risk premium, so they tend to overstate real-world odds. Nothing here corrects for that.", "A verdict describes the numbers. It is not advice to trade."]
    for k, note in enumerate(notes, n + 1):
        p.text(f"B{k}", note, size=9, line=False)
    chart = BarChart()
    chart.type, chart.gapWidth, chart.width, chart.height = "bar", 60, 17, 7.5
    chart.add_data(Reference(p.sheet, min_col=3, min_row=9, max_row=end))
    chart.set_categories(Reference(p.sheet, min_col=2, min_row=9, max_row=end))
    _chart_basics(chart, "Odds of YES: Polymarket (black), credit (amber)")
    chart.x_axis.scaling.orientation, chart.y_axis.number_format, chart.y_axis.scaling.min = "maxMin", "0%", 0
    for k in range(len(odds)):
        point = DataPoint(idx=k)
        point.graphicalProperties.solidFill = BLACK if k < 2 else AMBER
        chart.series[0].dPt.append(point)
    chart.dataLabels = DataLabelList(showVal=True, showSerName=False, showCatName=False, showLegendKey=False)
    p.sheet.add_chart(chart, "K8")


ORDER = ("Summary", "Inputs", "Contract", "CDS", "Credit", "Company", "Case", "Edge", "Depth", "Sensitivity", "History", "Sources")


def build(r, past, path):
    """Write the workbook for one result and return where its key cells are. `past` holds the runs for the History sheet, this one included."""
    book = Workbook()
    book.remove(book.active)
    book.pages = []
    inputs = _inputs(book, r)
    credit = _credit(book, r, inputs)
    depth = _depth(book, r, inputs, credit)
    edge = _edge(book, r, inputs, credit, depth)
    _sensitivity(book, r, inputs, depth)
    company = _company(book, r)
    _contract(book, r); _case(book, r); _trades(book, r); _history(book, r, past); _sources(book, r)
    _summary(book, r, inputs, credit, depth, edge)
    for page in book.pages:
        page.line_up()
    book._sheets.sort(key=lambda s: ORDER.index(s.title))
    book.active = 0
    book.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return {"inputs": inputs, "credit": credit, "depth": depth, "edge": edge, "company": company}

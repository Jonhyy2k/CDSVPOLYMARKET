# CDSVPOLYMARKET

Compares the odds in a Polymarket bankruptcy or default market with the odds implied by single-name CDS trades. It only reads: it never logs in or trades.

## Run it

```
python run.py
```

Type the market's address, ID or slug. If an event has several markets, pick one from the list. The first time you use a market, the script shows which company it found and asks you to confirm it.
You get the report on screen, a one-page HTML file and an Excel workbook in `reports/{date}/`.

Claude reads the market's rules and the company's recent 8-Ks, and writes the case for and against. It never produces a number: code does, and code checks every quote. This needs `ANTHROPIC_API_KEY` in the environment and has cost under a cent a report. Without a key, or with `cdspoly report <market> --no-llm`, those parts are left out and the report says so.

Set it up once:

```
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

Company figures need a line in a file called `.env`: `SEC_CONTACT=Your Name your@email`. The SEC asks for it, and it goes to sec.gov only.

## Daily log

The log stores one observation a day for every confirmed market, to test later whether Polymarket moves towards CDS.

```
python run.py confirm                 confirm the markets in registry.yaml, once
.venv\Scripts\cdspoly log             store today's observations; safe to run twice
powershell -ExecutionPolicy Bypass -File tools\schedule_log.ps1      let Windows run it every day (-Check to preview, -Remove to stop)
```

To see past days too, run `.venv\Scripts\cdspoly rebuild`. It works out past gaps from public history in about 3 minutes and writes `past_gaps.xlsx`.
Then `.venv\Scripts\cdspoly predict` tests on those days whether the gap says where Polymarket goes over the next 5 and 20 days, and writes `gap_test.xlsx`. The rules are in section 8 of `PROJECT_BRIEF.md`.

`data/log.txt` says what each run did. `run.py` tells you if the log has missed a day.

## What to expect

A verdict needs credit evidence: recent CDS trades in the company, or a senior unsecured bond spread typed into `manual_inputs.yaml`. Without either, the report still shows the market, fees, depth, break-even odds and company figures, and says `NO VERDICT`.
Some markets pay holding rewards. There the report shows each verdict twice, without and with them. Polymarket can change or stop them at any time, so the first one is the verdict.
Companies outside the US, governments and markets that cover several companies are refused.

The full specification is in `PROJECT_BRIEF.md`.

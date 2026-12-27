"""Treasury yields from FRED."""
import csv
import io
from datetime import date

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"


def latest_yield(body, asof):
    """(yield as a fraction, its date) for the last published day on or before `asof`."""
    rows = csv.reader(io.StringIO(body.decode("utf-8")))
    next(rows)
    values = [(date.fromisoformat(day), float(value) / 100) for day, value in rows if value not in ("", ".")]
    day, value = max((d, v) for d, v in values if d <= asof)
    return round(value, 10), day

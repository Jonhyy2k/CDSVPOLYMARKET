"""Stage 2 with Claude: what a contract pays on. Claude gives an answer and a quote for each point; code checks the quotes and reads the dates."""
from pydantic import BaseModel, create_model

from .checks import Quote, find_quote, number_in, latest_date, read_date
from .client import choice

# name: what is asked. The report shows them in this order.
EVENTS = {
    "chapter_11": "the company itself files a petition under Chapter 11 of the US Bankruptcy Code",
    "chapter_7": "the company itself files a petition under Chapter 7 of the US Bankruptcy Code",
    "creditors_petition": "creditors file a petition against the company and a court grants it",
    "announcement": "the company announces that it has decided to file for bankruptcy, but has not filed",
    "foreign_case": "a court outside the United States opens a bankruptcy or insolvency case for the company",
    "missed_payment": "the company fails to make a payment on its debt when due, without any bankruptcy",
    "debt_exchange": "the company, in distress, swaps or restructures its debt out of court for less than it is worth",
    "covenant_breach": "the company breaches a covenant in its debt, without any bankruptcy",
    "receiver": "a receiver is appointed over the company's assets, or it makes an assignment for the benefit of creditors",
    "default_rating": "a rating agency downgrades the company to a default rating, without any bankruptcy",
    "subsidiary": "an ordinary subsidiary of the company files for bankruptcy: not named in the rules, and not holding substantially all of the business",
    "financing_vehicle": "a financing entity or special purpose vehicle of the company files for bankruptcy",
}
LABELS = {"chapter_11": "Chapter 11 filing", "chapter_7": "Chapter 7 filing", "creditors_petition": "Creditors' petition, once granted", "announcement": "Announcing a decision to file",
          "foreign_case": "Insolvency case abroad", "missed_payment": "Missed payment", "debt_exchange": "Distressed debt exchange", "covenant_breach": "Covenant breach",
          "receiver": "Receiver, or assignment to creditors", "default_rating": "Default rating", "subsidiary": "Filing by an ordinary subsidiary", "financing_vehicle": "Filing by a financing vehicle"}


class Ruling(BaseModel):
    answer: choice("counts", "does not count", "unclear")
    quote: Quote


class Later(BaseModel):
    answer: choice("yes", "no")
    quote: Quote


class Open(BaseModel):
    point: str
    quote: Quote


Events = create_model("Events", **{name: (Ruling, ...) for name in EVENTS})


class Contract(BaseModel):
    kind: choice("filing", "broad default", "neither")
    company: Quote
    deadline: Quote
    later: Later
    events: Events
    doubts: list[Open]


TASK = f"""You read the rules of a prediction market and report what makes it pay "Yes". Report only what the text says. Do not use outside knowledge, and do not guess.

A quote is a passage copied from the question or the rules exactly, character for character, without "..." and without joining separate passages. Use the shortest passage that settles the point, at most 40 words.

Fields:
- kind: "filing" if the market pays when a company files for bankruptcy or an insolvency case, or announces that it will. "broad default" if it also pays when the company defaults without any bankruptcy, such as by a missed payment or a debt restructuring. "neither" if the market is about anything else, or about a government; then leave every other text empty, answer "unclear" to every event and "no" to later.
- company: the company's full legal name, copied from the rules. If the rules give no legal name, the name they use.
- deadline: a quote with the last date on which the event can normally happen. If the rules only say "the listed date" or similar, quote the date from the question.
- later: can an event that happens after that deadline still make the market pay "Yes"? If yes, quote the passage that gives the later date. If the event itself must still happen by the deadline, and the extra time is only for it to become public, be confirmed, be rated or be decided, the answer is "no", with an empty quote. A statement made by the deadline that may become public later is also "no".
- events: for each one, does it make the market pay "Yes" if it is the only thing that happens before the deadline?
{chr(10).join(f'  - {name}: {what}.' for name, what in EVENTS.items())}
  Three answers are possible.
  "counts": the rules say or clearly imply that it is enough, also when conditions such as a minimum amount apply.
  "does not count": the rules exclude it by name, or what they ask for is plainly something else, or they list exactly what qualifies and it is not on the list. Quote the words that exclude it; if there are none, quote the sentence that says what the market asks for.
  "unclear": a careful reader could argue it either way, because the wording may or may not cover it, or because the full rules are elsewhere. Leave the quote empty.
- doubts: at most three points on which the rules leave real doubt about whether the market pays, each as one plain sentence without any numbers, with a quote. An empty list is a good answer."""

def check(c, question, rules, end):
    """What is wrong with an answer, or None."""
    if c.kind == "neither":
        return None
    text = f"{question}\n{rules}"
    quotes = [("company", c.company), ("deadline", c.deadline)] + [("later", c.later.quote)] * (c.later.answer == "yes")
    quotes += [(name, getattr(c.events, name).quote) for name in EVENTS if getattr(c.events, name).answer != "unclear"] + [("doubts", u.quote) for u in c.doubts]
    if wrong := [f'{name}: "{quote}"' for name, quote in quotes if not find_quote(quote, text)]:
        return "these quotes are not in the question or the rules word for word: " + "; ".join(wrong)
    if read_date(c.deadline, end) is None:
        return "the quote for deadline holds no date"
    if c.later.answer == "yes" and latest_date(c.later.quote, end) is None:
        return "the quote for later holds no date"
    if found := next((n for u in c.doubts if (n := number_in(u.point))), None):
        return f"a point under doubts holds a number: {found}"
    return None


def read(claude, question, rules, end):
    """An Answer holding a Contract. Raises Unavailable."""
    return claude.ask("contract", TASK, f"Question: {question}\n\nRules:\n{rules}", Contract, lambda c: check(c, question, rules, end), effort="medium", room=8000)

"""Numbers and quotes in text from Claude."""
import pytest
from pydantic import BaseModel

from cdspoly.llm.checks import Quote, number_in


@pytest.mark.parametrize("text, number", [("holders of the 2028 notes", "2028"), ("a $1,250.5 loan", "1,250.5"), ("sold for 5%", "5"), ("two lenders", "two"), ("Twenty banks", "Twenty"),
                                          ("one-time option", None), ("a weighty matter", None), ("fortnight", None), ("both sides", None)])
def test_the_whole_number_is_named(text, number):
    assert number_in(text) == number


@pytest.mark.parametrize("written, kept", [('"by May 31, 2025"', "by May 31, 2025"), ("“by May 31”", "by May 31"), ('"Xerox" refers to "Xerox Holdings"', '"Xerox" refers to "Xerox Holdings"'),
                                           ("by May 31", "by May 31"), ('"', '"'), ("", "")])
def test_marks_put_around_a_whole_quote_are_dropped(written, kept):
    class Holder(BaseModel):
        quote: Quote
    assert Holder(quote=written).quote == kept

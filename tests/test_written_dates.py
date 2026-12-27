from datetime import date

import pytest

from adapters.llm_client import extract_rule_based


@pytest.mark.parametrize("text", [
    "01 jan 2027 ko karna", "1st January", "Jan 1, 2027", "01/01/2027 please",
])
def test_written_dates_are_read(text):
    result = extract_rule_based(text, today=date(2026, 12, 29))
    assert (result.intent, result.preferred_date) == ("reschedule", "2027-01-01")

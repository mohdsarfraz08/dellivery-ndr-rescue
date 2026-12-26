from api.main import _reply_text


def test_reschedule_confirmation_names_day_and_slot():
    text = _reply_text("confirm_reschedule", {"delivery_date": "2026-12-29", "slot": "evening"})
    assert "Tuesday, 29 December" in text
    assert "evening" in text


def test_address_confirmation_names_address():
    pending = {"address": "Flat 4, MG Road", "landmark": "City Mall", "pincode": "560038"}
    text = _reply_text("confirm_address", pending)
    assert all(value in text for value in pending.values())


def test_return_confirmation_says_it_will_not_be_delivered():
    assert "will not be delivered" in _reply_text("confirm_rto", {"action": "mark_rto"})

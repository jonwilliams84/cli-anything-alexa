"""Behavioural tests for the wake-word write surface (0.20.0).

Two alexapy calls the harness read around but never wrapped:

* ``AlexaAPI.get_available_wake_words(login, serial, device_type,
  software_version)`` — the per-Echo, per-locale catalog (``/api/
  wake-words-locale``) the ``set-wake-word`` write resolves against (``echos
  wake-word-catalog``);
* ``AlexaAPI.set_wake_word(login, serial, wake_word)`` — the write, static
  like the equalizer / sounds / notification-volume surfaces, NOT a
  ``DeviceRef`` path.

The catalog is only knowable from a live read (the words depend on the
device model AND its locale), so the write resolves its target against a
**fresh** catalog read; alexapy's own write re-reads internally and answers
a plain bool, so the harness adds a one-shot re-read and reports ``ok``
three-valued (True agreement / False differs / None could-not-check) like
every other verify.  The reshape/resolve/verify helpers are pure and tested
directly; the live wrappers run against a fake ``AlexaAPI``.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cli_anything.alexa.core import devices_meta


def _run(coro):
    return asyncio.run(coro)


ECHO = {
    "serialNumber": "SN1",
    "accountName": "Kitchen",
    "deviceType": "DT1",
    "softwareVersion": "123456.7",
    "online": True,
}
NO_SW = {
    "serialNumber": "SN2",
    "accountName": "Plug",
    "deviceType": "DT2",
    # no softwareVersion — the catalog read cannot be asked
    "online": True,
}
CATALOG = ["ALEXA", "ECHO", "COMPUTER", "ZIGGY"]
ROSTER = [
    {"deviceSerialNumber": "SN1", "wakeWord": "alexa", "active": True},
    {"deviceSerialNumber": "SN2", "wakeWord": "echo", "active": True},
]

# ── normalize_wake_word ──────────────────────────────────────────────────


def test_normalize_wake_word_maps_to_amazon_s_upper_form():
    assert devices_meta.normalize_wake_word(" alexa ") == "ALEXA"
    assert devices_meta.normalize_wake_word("Computer") == "COMPUTER"


@pytest.mark.parametrize("value", ["", "   ", None, 5])
def test_normalize_wake_word_refuses_blank_and_junk(value):
    with pytest.raises(ValueError, match="a wake word is required"):
        devices_meta.normalize_wake_word(value)


# ── resolve_wake_word ────────────────────────────────────────────────────


def test_resolve_wake_word_matches_case_insensitively_and_returns_the_catalog_s_spelling():
    assert devices_meta.resolve_wake_word("computer", CATALOG) == "COMPUTER"
    assert devices_meta.resolve_wake_word(" ECHO ", CATALOG) == "ECHO"


def test_resolve_wake_word_refuses_an_unreadable_catalog():
    with pytest.raises(ValueError, match="could not be read"):
        devices_meta.resolve_wake_word("alexa", None)


def test_resolve_wake_word_refuses_an_unknown_word_with_the_catalog():
    with pytest.raises(
        ValueError, match="not supported by this device.*ALEXA, COMPUTER, ECHO, ZIGGY"
    ):
        devices_meta.resolve_wake_word("hey", CATALOG)


def test_resolve_wake_word_refuses_an_empty_catalog_without_listing_anything():
    with pytest.raises(ValueError, match="not supported by this device$"):
        devices_meta.resolve_wake_word("alexa", [])


def test_resolve_wake_word_refuses_a_blank_target():
    with pytest.raises(ValueError, match="a wake word is required"):
        devices_meta.resolve_wake_word("   ", CATALOG)


# ── observed_wake_word / verify_wake_word ────────────────────────────────


def test_observed_wake_word_keeps_the_word_verbatim():
    assert devices_meta.observed_wake_word({"wakeWords": ROSTER}, "SN1") == "alexa"


def test_observed_wake_word_is_none_when_the_read_answered_nothing():
    assert devices_meta.observed_wake_word({"wakeWords": ROSTER}, "GHOST") is None
    assert devices_meta.observed_wake_word(None, "SN1") is None
    assert devices_meta.observed_wake_word({"wakeWords": ROSTER}, None) is None
    assert (
        devices_meta.observed_wake_word({"wakeWords": [{"deviceSerialNumber": "SN3"}]}, "SN3")
        is None
    )


def test_verify_wake_word_true_when_amazon_kept_the_write():
    assert devices_meta.verify_wake_word("ALEXA", "alexa") is True
    assert devices_meta.verify_wake_word("ALEXA", "ALEXA") is True


def test_verify_wake_word_false_when_it_stored_something_else():
    assert devices_meta.verify_wake_word("ECHO", "alexa") is False


def test_verify_wake_word_none_when_it_could_not_check():
    assert devices_meta.verify_wake_word("ECHO", None) is None
    assert devices_meta.verify_wake_word("ECHO", "   ") is None
    assert devices_meta.verify_wake_word("ECHO", 5) is None


# ── catalog rows / detail / summary ──────────────────────────────────────


def test_wake_word_catalog_rows_marks_the_configured_word():
    rows = devices_meta.wake_word_catalog_rows(
        CATALOG, device="Kitchen", serial="SN1", current="alexa"
    )
    assert [r["wakeWord"] for r in rows] == CATALOG
    assert [r["current"] for r in rows] == [True, False, False, False]


def test_wake_word_catalog_rows_tolerates_none_and_junk():
    assert devices_meta.wake_word_catalog_rows(None, device="K", serial="SN1") == []
    assert devices_meta.wake_word_catalog_rows(["ALEXA", 5, ""], device="K", serial="SN1") == [
        {"device": "K", "serial": "SN1", "wakeWord": "ALEXA", "current": False}
    ]


def test_wake_word_detail_keeps_an_unreadable_catalog_visible_as_none():
    out = devices_meta.wake_word_detail(ECHO, None, None)
    assert out["words"] is None
    assert out["wakeWord"] is None


def test_wake_word_detail_marks_the_current_word():
    out = devices_meta.wake_word_detail(ECHO, CATALOG, "echo")
    assert [r["current"] for r in out["words"]] == [False, True, False, False]


def test_wake_word_summary_row_counts_words():
    row = devices_meta.wake_word_summary_row(ECHO, CATALOG, "alexa")
    assert row == {"device": "Kitchen", "serial": "SN1", "words": 4, "wakeWord": "alexa"}


def test_wake_word_summary_row_keeps_an_unaskable_device_visible():
    row = devices_meta.wake_word_summary_row(NO_SW, None, "echo")
    assert (row["words"], row["wakeWord"]) == (None, "echo")


# ── the live wrappers, against a fake AlexaAPI ───────────────────────────


def _fake(catalog: object, roster, word_before, word_after):
    """A MagicMock AlexaAPI: get_devices + the static wake-word calls."""
    fake = MagicMock()
    fake.get_devices = AsyncMock(return_value=[ECHO, NO_SW])
    fake.get_available_wake_words = AsyncMock(return_value=catalog)
    fake.get_wake_words = AsyncMock(
        side_effect=lambda login, **kw: word_after if kw.get("cached") is False else ROSTER
    )
    fake.set_wake_word = AsyncMock(return_value=True)
    fake.word_before = word_before
    return fake


def test_fetch_wake_word_catalog_details_one_device():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake):
        out = _run(devices_meta.fetch_wake_word_catalog(MagicMock(), "Kitchen"))
    assert out == {
        "device": "Kitchen",
        "serial": "SN1",
        "deviceType": "DT1",
        "wakeWord": "alexa",
        "words": [
            {"device": "Kitchen", "serial": "SN1", "wakeWord": w, "current": w == "ALEXA"}
            for w in CATALOG
        ],
    }
    args = fake.get_available_wake_words.await_args[0]
    assert (len(args), args[1:]) == (4, ("SN1", "DT1", "123456.7"))


def test_fetch_wake_word_catalog_roster_skips_only_the_unaskable():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake):
        rows = _run(devices_meta.fetch_wake_word_catalog(MagicMock()))
    assert [r["device"] for r in rows] == ["Kitchen", "Plug"]  # visible, not dropped
    assert (rows[0]["words"], rows[1]["words"]) == (4, None)
    assert fake.get_available_wake_words.await_count == 1  # the plug was never asked


def test_fetch_wake_word_catalog_refuses_an_unknown_device_locally():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no device matching"):
        _run(devices_meta.fetch_wake_word_catalog(MagicMock(), "Garage"))
    fake.get_available_wake_words.assert_not_awaited()


def test_fetch_wake_word_catalog_keeps_a_record_without_softwareversion_readable():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake):
        out = _run(devices_meta.fetch_wake_word_catalog(MagicMock(), "Plug"))
    assert out["words"] is None  # visible with None, never dropped
    assert out["wakeWord"] == "echo"


def test_set_wake_word_resolves_the_word_and_verifies_by_re_read():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    fake.set_wake_word = AsyncMock(return_value=True)
    with patch("alexapy.AlexaAPI", fake):
        result = _run(devices_meta.set_wake_word(MagicMock(), "Kitchen", "computer"))
    args = fake.set_wake_word.await_args[0]
    assert (len(args), args[1:]) == (3, ("SN1", "COMPUTER"))
    assert fake.get_wake_words.await_args[1] == {"cached": False}  # the verify re-read is uncached
    assert result == {
        "device": "Kitchen",
        "serial": "SN1",
        "wakeWord": "COMPUTER",
        "sent": True,
        "observed": "alexa",  # verbatim, as alexapy's read answers it
        "ok": False,  # Amazon holds the OLD word: differ, not guess
    }


def test_set_wake_word_reports_true_when_the_re_read_agrees():
    fake = _fake(CATALOG, ROSTER, "alexa", [{"deviceSerialNumber": "SN1", "wakeWord": "computer"}])
    with patch("alexapy.AlexaAPI", fake):
        result = _run(devices_meta.set_wake_word(MagicMock(), "Kitchen", "Computer"))
    assert result["ok"] is True


def test_set_wake_word_ok_is_none_when_the_verify_read_answers_nothing():
    fake = _fake(CATALOG, ROSTER, "alexa", [])
    with patch("alexapy.AlexaAPI", fake):
        result = _run(devices_meta.set_wake_word(MagicMock(), "Kitchen", "ECHO"))
    assert result["ok"] is None


def test_set_wake_word_refuses_a_word_outside_the_fresh_catalog_before_any_write():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="not supported"):
        _run(devices_meta.set_wake_word(MagicMock(), "Kitchen", "hey"))
    fake.set_wake_word.assert_not_awaited()


def test_set_wake_word_refuses_an_unreadable_catalog_before_any_write():
    fake = _fake(None, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="could not be read"):
        _run(devices_meta.set_wake_word(MagicMock(), "Kitchen", "ECHO"))
    fake.set_wake_word.assert_not_awaited()


def test_set_wake_word_refuses_a_device_without_softwareversion():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="softwareVersion"):
        _run(devices_meta.set_wake_word(MagicMock(), "Plug", "ECHO"))
    fake.set_wake_word.assert_not_awaited()


def test_set_wake_word_refuses_an_unknown_device_before_any_write():
    fake = _fake(CATALOG, ROSTER, "alexa", ROSTER)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no device matching"):
        _run(devices_meta.set_wake_word(MagicMock(), "Garage", "ECHO"))
    fake.set_wake_word.assert_not_awaited()
    fake.get_available_wake_words.assert_not_awaited()

"""Behavioural tests for the Echo notification-sound surface (0.17.0).

Three previously unwrapped alexapy calls:

* ``AlexaAPI.get_notification_sounds(login, serial, device_type,
  software_version, notification_type)`` — the per-Echo catalog read
  (``echos sounds``);
* ``AlexaAPI.get_default_notification_sound(...)`` — the current default
  (surfaced in the same two commands);
* ``AlexaAPI.set_default_notification_sound(...)`` — the write
  (``echos set-default-sound``), static like the equalizer surface, NOT a
  ``DeviceRef`` path.

Sound ids are only knowable from the catalog, so the write resolves its
target against a *fresh* read; the write itself answers ``True`` merely
because a response exists, so it is verified by re-read — three-valued like
every other verify.  The flatten/resolve/verify helpers are pure and tested
directly; the live wrappers run against a fake ``AlexaAPI``.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cli_anything.alexa.core import sounds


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

CATALOG = [
    {"soundId": {"id": "bd0001", "providerId": "ECHO"}, "displayName": "Bell"},
    {"soundId": "bd0002", "name": "Chime"},
]
DEFAULT_DOC = {"soundId": {"id": "bd0002"}, "displayName": "Chime"}

# ── normalize_alert_type ─────────────────────────────────────────────────


def test_normalize_alert_type_maps_both_alerts():
    assert sounds.normalize_alert_type("alarm") == "Alarm"
    assert sounds.normalize_alert_type("timer") == "Timer"


def test_normalize_alert_type_is_case_and_space_tolerant():
    assert sounds.normalize_alert_type(" Timer ") == "Timer"
    assert sounds.normalize_alert_type("ALARM") == "Alarm"


@pytest.mark.parametrize("value", ["", "reminder", "notification", None])
def test_normalize_alert_type_refuses_everything_else(value):
    with pytest.raises(ValueError, match="expected alarm / timer"):
        sounds.normalize_alert_type(value)


# ── flatten_sound / sound_rows ───────────────────────────────────────────


def test_flatten_sound_unwraps_a_nested_soundid():
    assert sounds.flatten_sound(CATALOG[0]) == {"id": "bd0001", "name": "Bell"}


def test_flatten_sound_accepts_a_bare_string_soundid_and_a_name_fallback():
    assert sounds.flatten_sound(CATALOG[1]) == {"id": "bd0002", "name": "Chime"}


def test_flatten_sound_skips_an_entry_without_an_id():
    assert sounds.flatten_sound({"displayName": "no id"}) is None
    assert sounds.flatten_sound("junk") is None


def test_sound_rows_kept_in_amazon_s_order_and_unusable_shapes_dropped():
    rows = sounds.sound_rows([*CATALOG, {"displayName": "no id"}, "junk"])
    assert [r["id"] for r in rows] == ["bd0001", "bd0002"]


def test_sound_rows_tolerates_none_and_junk():
    assert sounds.sound_rows(None) == []
    assert sounds.sound_rows("no") == []


# ── find_sound ───────────────────────────────────────────────────────────


def test_find_sound_matches_the_id_first_case_sensitively():
    assert sounds.find_sound(CATALOG, "bd0001")["name"] == "Bell"


def test_find_sound_falls_back_to_the_name_case_folded():
    assert sounds.find_sound(CATALOG, "chime")["id"] == "bd0002"
    assert sounds.find_sound(CATALOG, "Chime")["id"] == "bd0002"


def test_find_sound_refuses_an_ambiguous_name_with_the_matching_ids():
    doubled = [*CATALOG, {"soundId": "bd0003", "displayName": "Chime"}]
    with pytest.raises(ValueError, match="ambiguous — matches ids: bd0002, bd0003"):
        sounds.find_sound(doubled, "Chime")


def test_find_sound_refuses_an_unknown_sound():
    with pytest.raises(ValueError, match="no sound matching 'Organ'"):
        sounds.find_sound(CATALOG, "Organ")


def test_find_sound_refuses_an_empty_catalog():
    with pytest.raises(ValueError, match="empty or could not be read"):
        sounds.find_sound([], "Bell")


def test_find_sound_refuses_a_blank_target():
    with pytest.raises(ValueError, match="a sound is required"):
        sounds.find_sound(CATALOG, "   ")


# ── observed_default / verify_default_sound ──────────────────────────────


def test_observed_default_flattens_the_fresh_read():
    assert sounds.observed_default(DEFAULT_DOC) == {"id": "bd0002", "name": "Chime"}


def test_observed_default_is_none_when_the_read_answered_nothing():
    assert sounds.observed_default(None) is None
    assert sounds.observed_default("junk") is None


def test_verify_default_sound_true_when_amazon_kept_the_write():
    assert sounds.verify_default_sound("bd0002", DEFAULT_DOC) is True


def test_verify_default_sound_false_when_it_stored_something_else():
    assert sounds.verify_default_sound("bd0001", DEFAULT_DOC) is False


def test_verify_default_sound_none_when_it_could_not_check():
    assert sounds.verify_default_sound("bd0002", None) is None
    assert sounds.verify_default_sound("bd0002", {}) is None


# ── summary_row / detail ─────────────────────────────────────────────────


def test_summary_row_counts_sounds_and_names_the_default():
    row = sounds.summary_row(ECHO, CATALOG, DEFAULT_DOC, "Alarm")
    assert row == {
        "device": "Kitchen",
        "serial": "SN1",
        "type": "Alarm",
        "sounds": 2,
        "default": "Chime",
    }


def test_summary_row_keeps_an_unanswerable_device_visible():
    row = sounds.summary_row(NO_SW, None, None, "Timer")
    assert (row["sounds"], row["default"]) == (None, None)
    assert row["type"] == "Timer"


def test_detail_marks_the_current_default_in_the_catalog():
    out = sounds.detail(ECHO, CATALOG, DEFAULT_DOC, "Alarm")
    assert out["sounds"] == [
        {"id": "bd0001", "name": "Bell", "default": False},
        {"id": "bd0002", "name": "Chime", "default": True},
    ]
    assert out["default"] == {"id": "bd0002", "name": "Chime"}


def test_detail_shows_a_default_of_none_rather_than_guessing():
    out = sounds.detail(ECHO, CATALOG, None, "Timer")
    assert out["default"] is None
    assert [r["default"] for r in out["sounds"]] == [False, False]


# ── the live wrappers, against a fake AlexaAPI ───────────────────────────


def _fake(catalogs: dict, defaults: dict):
    """A MagicMock AlexaAPI: get_devices + the three static sound calls."""
    fake = MagicMock()
    fake.get_devices = AsyncMock(return_value=[ECHO, NO_SW])
    fake.get_notification_sounds = AsyncMock(
        side_effect=lambda login, serial, dtype, sw, alert: catalogs.get(serial)
    )
    fake.get_default_notification_sound = AsyncMock(
        side_effect=lambda login, serial, dtype, alert: defaults.get(serial)
    )
    writes: list[tuple] = []

    def _record_write(_login, serial, dtype, sound_id, alert):
        writes.append((serial, sound_id, alert))
        return True

    fake.set_default_notification_sound = AsyncMock(side_effect=_record_write)
    fake.writes = writes
    return fake


def test_fetch_sounds_summarises_the_roster_and_skips_only_the_unaskable():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake):
        rows = _run(sounds.fetch_sounds(MagicMock()))
    assert [r["device"] for r in rows] == ["Kitchen", "Plug"]  # visible, not dropped
    assert rows[0] == {
        "device": "Kitchen",
        "serial": "SN1",
        "type": "Alarm",
        "sounds": 2,
        "default": "Chime",
    }
    assert (rows[1]["sounds"], rows[1]["default"]) == (None, None)
    # the plug was never asked — its record has no softwareVersion
    assert fake.get_notification_sounds.await_count == 1
    assert fake.get_notification_sounds.await_args[0][4] == "Alarm"


def test_fetch_sounds_details_one_device_with_the_default_marked():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake):
        out = _run(sounds.fetch_sounds(MagicMock(), "Kitchen"))
    assert out["device"] == "Kitchen"
    assert out["type"] == "Alarm"
    assert [r["default"] for r in out["sounds"]] == [False, True]
    assert fake.get_notification_sounds.await_count == 1


def test_fetch_sounds_honours_the_timer_alert_type():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake):
        out = _run(sounds.fetch_sounds(MagicMock(), None, "timer"))
    assert out[0]["type"] == "Timer"
    assert fake.get_notification_sounds.await_args[0][4] == "Timer"


def test_fetch_sounds_refuses_an_unknown_alert_type_before_any_network():
    with pytest.raises(ValueError, match="expected alarm / timer"):
        _run(sounds.fetch_sounds(MagicMock(), alert_type="reminder"))


def test_fetch_sounds_refuses_an_unknown_device_locally():
    fake = _fake({}, {})
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no device matching"):
        _run(sounds.fetch_sounds(MagicMock(), "Garage"))


def test_set_default_sound_resolves_the_name_and_verifies_by_re_read():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake):
        result = _run(sounds.set_default_sound(MagicMock(), "Kitchen", "bell"))
    assert fake.writes == [("SN1", "bd0001", "Alarm")]
    assert result["sound_id"] == "bd0001"
    assert result["sent"] is True
    assert result["observed"] == {"id": "bd0002", "name": "Chime"}
    assert result["ok"] is False  # Amazon holds the OLD default: differ, not guess


def test_set_default_sound_reports_true_when_the_re_read_agrees():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    fake.get_default_notification_sound = AsyncMock(
        return_value={"soundId": {"id": "bd0001"}, "displayName": "Bell"}
    )
    with patch("alexapy.AlexaAPI", fake):
        result = _run(sounds.set_default_sound(MagicMock(), "Kitchen", "bd0001"))
    assert result["ok"] is True


def test_set_default_sound_ok_is_none_when_the_verify_read_answered_nothing():
    fake = _fake({"SN1": CATALOG}, {"SN1": None})
    with patch("alexapy.AlexaAPI", fake):
        result = _run(sounds.set_default_sound(MagicMock(), "Kitchen", "bd0001"))
    assert result["ok"] is None


def test_set_default_sound_refuses_an_unknown_sound_before_any_write():
    fake = _fake({"SN1": CATALOG}, {"SN1": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no sound matching"):
        _run(sounds.set_default_sound(MagicMock(), "Kitchen", "Organ"))
    fake.set_default_notification_sound.assert_not_awaited()


def test_set_default_sound_refuses_a_device_without_softwareversion():
    fake = _fake({"SN2": CATALOG}, {"SN2": DEFAULT_DOC})
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="softwareVersion"):
        _run(sounds.set_default_sound(MagicMock(), "Plug", "bd0001"))
    fake.set_default_notification_sound.assert_not_awaited()


def test_set_default_sound_refuses_an_unknown_device_before_any_write():
    fake = _fake({}, {})
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no device matching"):
        _run(sounds.set_default_sound(MagicMock(), "Garage", "bd0001"))
    fake.set_default_notification_sound.assert_not_awaited()
    fake.get_notification_sounds.assert_not_awaited()

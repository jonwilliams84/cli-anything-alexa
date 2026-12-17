"""Behavioural tests for the whole-home-audio (multiroom music group) surface (0.19.0).

The five previously unwrapped alexapy calls — ``get_multiroom_music_groups``,
``get_multiroom_grouping_devices``, ``get_multiroom_spaces``,
``create_multiroom_music_group`` and ``delete_multiroom_music_group`` —
behind the new ``multiroom`` command group.

The plan/flatten/resolve helpers are pure and tested directly; the live
wrappers run against a fake ``AlexaAPI`` (a state machine for the three
reads + the create's before/after semantics, matching alexapy's own
post-create re-read identification and the delete's verify-by-absence).
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cli_anything.alexa.core import multiroom


def _run(coro):
    return asyncio.run(coro)


GROUPS = [
    {
        "id": "amzn1.group.1",
        "name": "Everywhere",
        "clusterType": "A3C9PE6TNYLTCH",
        "members": [
            {"dsn": "SN1", "deviceType": "DT1", "speakerChannel": "ALL"},
            {"dsn": "SN2", "deviceType": "DT2", "speakerChannel": "ALL"},
        ],
        "spaceId": "amzn1.space.1",
    },
    {
        "id": "amzn1.group.2",
        "name": "Downstairs",
        "clusterType": "A3C9PE6TNYLTCH",
        "members": [{"dsn": "SN3", "deviceType": "DT3", "speakerChannel": "ALL"}],
    },
]

CANDIDATES_DOC = {
    "devices": [
        {"dsn": "SN1", "deviceType": "DT1", "deviceName": "Kitchen"},
        {"dsn": "SN2", "deviceType": "DT2", "accountName": "Study"},
        {"dsn": "SN3", "deviceType": "DT3", "friendlyName": {"value": {"text": "Garage"}}},
        {"dsn": "SN4", "deviceType": "DT4"},  # no name at all — still a member candidate
        "junk",  # non-dict entries are skipped
    ]
}

SPACES = [
    {"id": "amzn1.endpointGroup.1.space", "name": "Downstairs", "spaceId": "space"},
    {"id": "amzn1.endpointGroup.2.space", "name": "Upstairs", "spaceId": "space2"},
]


# ── group_row / group_rows ────────────────────────────────────────────────


def test_group_row_flattens_members_to_speakers():
    assert multiroom.group_row(GROUPS[0]) == {
        "id": "amzn1.group.1",
        "name": "Everywhere",
        "cluster": "A3C9PE6TNYLTCH",
        "speakers": ["SN1", "SN2"],
        "space": "amzn1.space.1",
    }


def test_group_rows_skips_unaddressable_records():
    assert [g["id"] for g in multiroom.group_rows(GROUPS + ["junk", {}])] == [
        "amzn1.group.1",
        "amzn1.group.2",
    ]


def test_group_rows_on_nothing_is_empty():
    assert multiroom.group_rows(None) == []


def test_group_row_keeps_a_nameless_group_visible():
    row = multiroom.group_row({"id": "amzn1.group.9", "members": []})
    assert row["name"] is None
    assert row["speakers"] == []


# ── device_rows ───────────────────────────────────────────────────────────


def test_device_rows_unwraps_the_document_and_the_three_name_shapes():
    assert multiroom.device_rows(CANDIDATES_DOC) == [
        {"name": "Kitchen", "serial": "SN1", "device_type": "DT1"},
        {"name": "Study", "serial": "SN2", "device_type": "DT2"},
        {"name": "Garage", "serial": "SN3", "device_type": "DT3"},
        {"name": None, "serial": "SN4", "device_type": "DT4"},
    ]


def test_device_rows_accepts_a_bare_list_payload():
    assert [r["serial"] for r in multiroom.device_rows([{"dsn": "SN9"}])] == ["SN9"]


def test_device_rows_skips_entries_carrying_neither_name_nor_serial():
    assert multiroom.device_rows({"devices": [{"deviceType": "DT7"}, {"dsn": "SN9"}]}) == [
        {"name": None, "serial": "SN9", "device_type": None}
    ]


def test_device_rows_tolerates_junk_payloads():
    assert multiroom.device_rows(None) == []
    assert multiroom.device_rows({"unexpected": 1}) == []
    assert multiroom.device_rows("html") == []


# ── space rows / resolution ───────────────────────────────────────────────


def test_space_rows_flattens_and_skips_spaceless_rows():
    assert multiroom.space_rows(SPACES + [{"id": "amzn1.x"}, "junk", None]) == [
        {"id": "amzn1.endpointGroup.1.space", "name": "Downstairs", "space_id": "space"},
        {"id": "amzn1.endpointGroup.2.space", "name": "Upstairs", "space_id": "space2"},
    ]


def test_resolve_space_by_exact_spaceid_then_by_name_casefolded():
    assert multiroom.resolve_space(SPACES, "space2")["name"] == "Upstairs"
    assert multiroom.resolve_space(SPACES, "upstairs")["space_id"] == "space2"


def test_resolve_space_refuses_blanks_ambiguity_and_no_match():
    with pytest.raises(ValueError, match="a space is required"):
        multiroom.resolve_space(SPACES, "  ")
    with pytest.raises(ValueError, match="no space matching"):
        multiroom.resolve_space(SPACES, "garage")
    ambiguous = [dict(SPACES[1]), {"id": "x", "name": "Upstairs", "spaceId": "s3"}]
    with pytest.raises(ValueError, match="multiple spaces named"):
        multiroom.resolve_space(ambiguous, "upstairs")
    with pytest.raises(ValueError, match="no device-group spaces"):
        multiroom.resolve_space([], "s")


# ── resolve_group ─────────────────────────────────────────────────────────


def test_resolve_group_by_exact_id_then_name_casefolded():
    assert multiroom.resolve_group(GROUPS, "amzn1.group.2")["name"] == "Downstairs"
    assert multiroom.resolve_group(GROUPS, "everywhere")["id"] == "amzn1.group.1"


def test_resolve_group_refuses_blanks_ambiguity_and_no_match():
    with pytest.raises(ValueError, match="a group is required"):
        multiroom.resolve_group(GROUPS, "")
    with pytest.raises(ValueError, match="no music groups on the account"):
        multiroom.resolve_group([], "x")
    ambiguous = [dict(GROUPS[0]), dict(GROUPS[0])]
    ambiguous[1]["id"] = "amzn1.group.3"
    with pytest.raises(ValueError, match="pick an id"):
        multiroom.resolve_group(ambiguous, "everywhere")
    with pytest.raises(ValueError, match="no music group matching"):
        multiroom.resolve_group(GROUPS, "attic")


# ── resolve_members / build_member_payloads ──────────────────────────────


CANDIDATE_ROWS = multiroom.device_rows(CANDIDATES_DOC)


def test_resolve_members_matches_by_serial_then_by_name_casefolded():
    assert [m["serial"] for m in multiroom.resolve_members(CANDIDATE_ROWS, ["sn1", "Garage"])] == [
        "SN1",
        "SN3",
    ]


def test_resolve_members_refuses_unknown_targets_and_blanks():
    with pytest.raises(ValueError, match="no multiroom-capable device matching 'attic'"):
        multiroom.resolve_members(CANDIDATE_ROWS, ["SN1", "attic"])
    with pytest.raises(ValueError, match="repeat --member per speaker"):
        multiroom.resolve_members(CANDIDATE_ROWS, ["SN1", " "])
    with pytest.raises(ValueError, match="repeat --member per speaker"):
        multiroom.resolve_members(CANDIDATE_ROWS, [None])


def test_resolve_members_refuses_a_speaker_that_cannot_enter_the_payload():
    typeless = [dict(CANDIDATES_DOC["devices"][2]) | {"dsn": "SN5", "deviceType": None}]
    with pytest.raises(ValueError, match="no deviceType"):
        multiroom.resolve_members(multiroom.device_rows(typeless), ["SN5"])


def test_resolve_members_refuses_the_same_speaker_twice():
    with pytest.raises(ValueError, match="listed twice"):
        multiroom.resolve_members(CANDIDATE_ROWS, ["SN1", "Kitchen"])


def test_build_member_payloads_rides_the_all_channel():
    members = multiroom.resolve_members(CANDIDATE_ROWS, ["SN1", "Study"])
    assert multiroom.build_member_payloads(members) == [
        {"dsn": "SN1", "deviceType": "DT1", "speakerChannel": "ALL"},
        {"dsn": "SN2", "deviceType": "DT2", "speakerChannel": "ALL"},
    ]


# ── create_plan (the local gate, no network) ─────────────────────────────


def test_create_plan_pins_the_inputs_verbatim():
    assert multiroom.create_plan(" Everywhere ", ["SN1", "SN2"], " space ") == {
        "name": "Everywhere",
        "members": ["SN1", "SN2"],
        "space": "space",
        "max_members": 10,
    }


def test_create_plan_refuses_a_blank_name_space_or_member_before_any_network():
    with pytest.raises(ValueError, match="a group name is required"):
        multiroom.create_plan(" ", ["SN1", "SN2"], "space")
    with pytest.raises(ValueError, match="a space is required"):
        multiroom.create_plan("Everywhere", ["SN1", "SN2"], "")
    with pytest.raises(ValueError, match="blank"):
        multiroom.create_plan("Everywhere", ["SN1", "  "], "space")


@pytest.mark.parametrize("count", [1, 2])
def test_create_plan_enforces_the_two_member_minimum(count):
    if count == 1:
        with pytest.raises(ValueError, match="at least 2 speakers"):
            multiroom.create_plan("Everywhere", ["SN1"], "space")
    else:
        pass  # 2 is exactly the minimum, covered by the pinning test


def test_create_plan_enforces_the_ten_member_maximum():
    targets = [f"SN{n}" for n in range(1, 12)]
    with pytest.raises(ValueError, match="at most 10 speakers"):
        multiroom.create_plan("Everywhere", targets, "space")


# ── the live wrappers, against a fake AlexaAPI ──────────────────────────


def _fake(groups=GROUPS, devices=CANDIDATES_DOC, spaces=SPACES):
    fake = MagicMock()
    fake.get_multiroom_music_groups = AsyncMock(return_value=groups)
    fake.get_multiroom_grouping_devices = AsyncMock(return_value=devices)
    fake.get_multiroom_spaces = AsyncMock(return_value=spaces)
    fake.create_multiroom_music_group = AsyncMock(return_value=dict(GROUPS[0]))
    fake.delete_multiroom_music_group = AsyncMock(return_value=True)
    return fake


def test_fetch_groups_flattens_and_refuses_an_empty_answer():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake):
        rows = _run(multiroom.fetch_groups(MagicMock()))
    assert [r["name"] for r in rows] == ["Everywhere", "Downstairs"]

    fake = _fake(groups=None)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="answered nothing"):
        _run(multiroom.fetch_groups(MagicMock()))


def test_fetch_devices_passes_the_premise_and_refuses_an_empty_answer():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake):
        rows = _run(multiroom.fetch_devices(MagicMock(), premise_id="p1"))
    assert fake.get_multiroom_grouping_devices.await_args.kwargs == {"premise_id": "p1"}
    assert rows[0]["name"] == "Kitchen"

    fake = _fake(devices=None)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="answered nothing"):
        _run(multiroom.fetch_devices(MagicMock()))


def test_fetch_spaces_refuses_an_empty_answer():
    fake = _fake(spaces=None)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="answered nothing"):
        _run(multiroom.fetch_spaces(MagicMock()))


# ── the create, end-to-end against the fake ─────────────────────────────


def test_create_resolves_every_input_against_fresh_reads():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake):
        out = _run(
            multiroom.create_multiroom_group(
                MagicMock(), "Everywhere", ["SN1", "garage"], "downstairs"
            )
        )
    # members were resolved from the devices read, serial + deviceType intact
    assert fake.create_multiroom_music_group.await_args.kwargs["space_id"] == "space"
    members = fake.create_multiroom_music_group.await_args.args[2]
    assert members == [
        {"dsn": "SN1", "deviceType": "DT1", "speakerChannel": "ALL"},
        {"dsn": "SN3", "deviceType": "DT3", "speakerChannel": "ALL"},
    ]
    assert out["created"]["name"] == "Everywhere"
    assert out["space_id"] == "space"
    assert out["ok"] is True


def test_create_ok_is_none_when_the_created_group_could_not_be_identified():
    fake = _fake()
    fake.create_multiroom_music_group = AsyncMock(return_value=None)
    with patch("alexapy.AlexaAPI", fake):
        out = _run(
            multiroom.create_multiroom_group(MagicMock(), "Everywhere", ["SN1", "SN2"], "space")
        )
    assert out["created"] is None
    assert out["ok"] is None  # never reported as a quiet success


def test_create_validates_the_plan_before_any_network():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="at least 2 speakers"):
        _run(multiroom.create_multiroom_group(MagicMock(), "Everywhere", ["SN1"], "space"))
    fake.get_multiroom_grouping_devices.assert_not_awaited()
    fake.create_multiroom_music_group.assert_not_awaited()


def test_create_refuses_an_unknown_member_before_the_write():
    fake = _fake()
    with (
        patch("alexapy.AlexaAPI", fake),
        pytest.raises(ValueError, match="no multiroom-capable device"),
    ):
        _run(multiroom.create_multiroom_group(MagicMock(), "x", ["SN1", "attic"], "space"))
    fake.get_multiroom_spaces.assert_not_awaited()
    fake.create_multiroom_music_group.assert_not_awaited()


def test_create_refuses_an_unknown_space_before_the_write():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no space matching"):
        _run(multiroom.create_multiroom_group(MagicMock(), "x", ["SN1", "SN2"], "attic"))
    fake.create_multiroom_music_group.assert_not_awaited()


def test_create_refuses_when_the_spaces_read_answered_nothing():
    fake = _fake(spaces=None)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="answered nothing"):
        _run(multiroom.create_multiroom_group(MagicMock(), "x", ["SN1", "SN2"], "space"))
    fake.create_multiroom_music_group.assert_not_awaited()


# ── the delete, end-to-end against the fake ─────────────────────────────


def test_delete_resolves_by_name_and_surfaces_the_verify_bool():
    fake = _fake()
    with patch("alexapy.AlexaAPI", fake):
        out = _run(multiroom.delete_multiroom_group(MagicMock(), "everywhere"))
    assert fake.delete_multiroom_music_group.await_args.args[1] == "amzn1.group.1"
    assert out == {"group": "Everywhere", "group_id": "amzn1.group.1", "ok": True}


def test_delete_surfaces_a_false_when_the_reread_sees_the_group():
    fake = _fake()
    fake.delete_multiroom_music_group = AsyncMock(return_value=False)
    with patch("alexapy.AlexaAPI", fake):
        out = _run(multiroom.delete_multiroom_group(MagicMock(), "amzn1.group.1"))
    assert out["ok"] is False


def test_delete_refuses_a_group_read_that_answered_nothing():
    fake = _fake(groups=None)
    with patch("alexapy.AlexaAPI", fake), pytest.raises(ValueError, match="no music groups"):
        _run(multiroom.delete_multiroom_group(MagicMock(), "x"))
    fake.delete_multiroom_music_group.assert_not_awaited()


def test_delete_refuses_an_unmatched_target_without_a_write():
    fake = _fake()
    with (
        patch("alexapy.AlexaAPI", fake),
        pytest.raises(ValueError, match="no music group matching"),
    ):
        _run(multiroom.delete_multiroom_group(MagicMock(), "attic"))
    fake.delete_multiroom_music_group.assert_not_awaited()


def test_delete_refuses_a_draft_group_before_the_write():
    fake = _fake(
        groups=[{"id": "draft", "name": "Unsaved", "clusterType": "A3C9PE6TNYLTCH", "members": []}]
    )
    with (
        patch("alexapy.AlexaAPI", fake),
        pytest.raises(ValueError, match="draft group"),
    ):
        _run(multiroom.delete_multiroom_group(MagicMock(), "draft"))
    fake.delete_multiroom_music_group.assert_not_awaited()


def test_device_row_reads_a_graphql_friendlyname_blob():
    assert multiroom.device_row(
        {"dsn": "SN9", "deviceType": "DT9", "friendlyName": {"value": {"text": "Hall"}}}
    ) == {
        "name": "Hall",
        "serial": "SN9",
        "device_type": "DT9",
    }

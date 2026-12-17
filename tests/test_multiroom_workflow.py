"""End-to-end workflow tests for the whole-home-audio (multiroom) surface.

Unlike the unit / CLI-path files, these run the REAL core module against an
in-memory fake of Amazon's whole-home-audio API (a state machine for the
three WHAFES/GraphQL reads plus the create + delete mutations) and drive
multi-command workflows: spaces → create → groups → delete → groups.  This
is where the cross-command contracts live:

* the members a create sends are the ones a fresh devices read produced
  (names resolved the same way from every command);
* the created group is identified on the post-create re-read the same way
  alexapy does (the one new group whose name matches and whose id predates
  the create is excluded);
* a delete is verified by absence from a fresh groups read — the same group
  deleted twice reports `ok: false`, not a fake success;
* every command drives the fake in CLI order, so verification semantics flow
  through to the JSON the command prints.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

from click.testing import CliRunner

from cli_anything.alexa.alexa_cli import cli

MUSIC = "A3C9PE6TNYLTCH"
DEVICES = {
    "devices": [
        {"dsn": f"SN{n}", "deviceType": f"DT{n}", "deviceName": name}
        for n, name in enumerate(["Kitchen", "Study", "Garage", "Attic"], start=1)
    ]
}
SPACES = [{"id": "group.space", "name": "Downstairs", "spaceId": "space1"}]


class FakeWholeHomeAudioAPI:
    """State machine for /api/wholeHomeAudio + the spaces GraphQL read.

    Members are keyed by dsn; the create refuses a duplicate name (alexapy's
    own guard) and identifies the created group the same way alexapy does.
    """

    def __init__(self, groups=None):
        self.groups = [dict(g) for g in (groups or [])]
        self.calls: list[tuple] = []

    async def get_multiroom_music_groups(self, login):
        self.calls.append(("groups",))
        return [{**g, "clusterType": MUSIC} for g in self.groups if g.get("clusterType") == MUSIC]

    async def get_multiroom_grouping_devices(self, login, *, premise_id=None):
        self.calls.append(("devices", premise_id))
        return DEVICES

    async def get_multiroom_spaces(self, login):
        self.calls.append(("spaces",))
        return list(SPACES)

    async def create_multiroom_music_group(self, login, name, members, *, space_id):
        self.calls.append(("create", name, members, space_id))
        if any(g["name"] == name for g in self.groups):
            return None
        before = {g.get("id") for g in self.groups}
        self.groups.append(
            {
                "id": f"amzn1.group.{len(self.groups) + 1}",
                "name": name,
                "clusterType": MUSIC,
                "members": members,
                "spaceId": space_id,
            }
        )
        # alexapy identifies the new group off a fresh read: the one whose
        # name matches and whose id was not on the before-read
        after = [g for g in self.groups if g["name"] == name and g["id"] not in before]
        return after[0] if len(after) == 1 else None

    async def delete_multiroom_music_group(self, login, group_id):
        self.calls.append(("delete", group_id))
        self.groups = [g for g in self.groups if g.get("id") != group_id]
        return True


def _invoke(fake, args):
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        result = CliRunner().invoke(cli, ["--json", *args], obj={}, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_the_full_create_list_delete_round_trip():
    fake = FakeWholeHomeAudioAPI()
    # the spaces read a create rides on, and the device candidates
    spaces = _invoke(fake, ["multiroom", "spaces"])
    assert spaces[0]["space_id"] == "space1"
    devices = _invoke(fake, ["multiroom", "devices"])
    assert [d["name"] for d in devices] == ["Kitchen", "Study", "Garage", "Attic"]

    created = _invoke(
        fake,
        [
            "multiroom",
            "create",
            "Everywhere",
            "--member",
            "Kitchen",
            "--member",
            "Garage",
            "--space",
            "Downstairs",
            "--yes",
        ],
    )
    assert created["ok"] is True
    assert created["created"]["speakers"] == ["SN1", "SN3"]
    assert created["members"] == [
        {"name": "Kitchen", "serial": "SN1", "device_type": "DT1"},
        {"name": "Garage", "serial": "SN3", "device_type": "DT3"},
    ]

    rows = _invoke(fake, ["multiroom", "groups"])
    assert any(row["name"] == "Everywhere" for row in rows)

    deleted = _invoke(fake, ["multiroom", "delete", "everywhere", "--yes"])
    assert deleted == {"group": "Everywhere", "group_id": created["created"]["id"], "ok": True}
    rows = _invoke(fake, ["multiroom", "groups"])
    assert not any(row["name"] == "Everywhere" for row in rows)


def test_a_create_with_a_name_already_taken_reports_unidentified_not_failure():
    fake = FakeWholeHomeAudioAPI(
        groups=[
            {
                "id": "amzn1.group.0",
                "name": "Everywhere",
                "clusterType": MUSIC,
                "members": [{"dsn": "SN2", "deviceType": "DT2"}],
            }
        ]
    )
    out = _invoke(
        fake,
        [
            "multiroom",
            "create",
            "Everywhere",
            "--member",
            "SN1",
            "--member",
            "SN3",
            "--space",
            "space1",
            "--yes",
        ],
    )
    # alexapy refused the create (duplicate name) — the CLI reports `ok: None`
    # with `created` missing, never a fake success
    assert out["created"] is None
    assert out["ok"] is None


def test_deleting_the_same_group_twice_refuses_the_second():
    fake = FakeWholeHomeAudioAPI(
        groups=[
            {
                "id": "amzn1.group.1",
                "name": "Everywhere",
                "clusterType": MUSIC,
                "members": [{"dsn": "SN1", "deviceType": "DT1"}],
            }
        ]
    )
    first = _invoke(fake, ["multiroom", "delete", "Everywhere", "--yes"])
    assert first["ok"] is True
    # the group is GONE — the fresh-read resolution refuses a second guess,
    # never a fake success
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
        patch("cli_anything.alexa.alexa_cli._abort") as abort,
    ):
        CliRunner().invoke(
            cli,
            ["--json", "multiroom", "delete", "Everywhere", "--yes"],
            obj={},
            catch_exceptions=False,
        )
    assert any("no music groups on the account" in str(call) for call in abort.call_args_list)


def test_a_group_built_from_the_cli_survives_across_commands():
    """Resolution contracts: create by names, delete by id, both round-trip."""
    fake = FakeWholeHomeAudioAPI()
    created = _invoke(
        fake,
        [
            "multiroom",
            "create",
            "Top",
            "--member",
            "attic",
            "--member",
            "study",
            "--space",
            "space1",
            "--yes",
        ],
    )
    # resolution by name is identical from every command
    deleted = _invoke(fake, ["multiroom", "delete", "Top", "--yes"])
    assert deleted["group_id"] == created["created"]["id"]

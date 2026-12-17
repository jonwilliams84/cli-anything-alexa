"""Behavioural tests for the multiroom CLI paths (0.19.0): the read commands,
`create` and `delete` (dry-run by default).  Assertions are on observable
behaviour — exit code, JSON on stdout, which core coroutine was invoked with
what — never on source text.  The writes obey the harness-wide contract:
**preview by default, act only on `--yes`**, and everything that needs no
network is refused locally BEFORE login, identically with and without `--yes`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import click
from click.testing import CliRunner

from cli_anything.alexa.alexa_cli import cli

GROUP_ROW = {
    "id": "amzn1.group.1",
    "name": "Everywhere",
    "cluster": "A3C9PE6TNYLTCH",
    "speakers": ["SN1", "SN2"],
    "space": "amzn1.space.1",
}
DEVICE_ROWS = [
    {"name": "Kitchen", "serial": "SN1", "device_type": "DT1"},
    {"name": "Study", "serial": "SN2", "device_type": "DT2"},
]
SPACE_ROWS = [
    {"id": "g1", "name": "Downstairs", "space_id": "space"},
]

GROUPS = [
    {
        "id": "amzn1.group.1",
        "name": "Everywhere",
        "clusterType": "A3C9PE6TNYLTCH",
        "members": [{"dsn": "SN1", "deviceType": "DT1"}, {"dsn": "SN2", "deviceType": "DT2"}],
        "spaceId": "amzn1.space.1",
    },
]
DEVICES = {
    "devices": [
        {"dsn": "SN1", "deviceType": "DT1", "deviceName": "Kitchen"},
        {"dsn": "SN2", "deviceType": "DT2", "accountName": "Study"},
    ]
}
SPACES = [{"id": "g1", "name": "Downstairs", "spaceId": "space"}]


def _fake_api(groups=GROUPS, devices=DEVICES, spaces=SPACES, create=None, delete=None):
    fake = MagicMock()
    fake.get_multiroom_music_groups = AsyncMock(return_value=groups)
    fake.get_multiroom_grouping_devices = AsyncMock(return_value=devices)
    fake.get_multiroom_spaces = AsyncMock(return_value=spaces)
    fake.create_multiroom_music_group = AsyncMock(return_value=create)
    fake.delete_multiroom_music_group = AsyncMock(return_value=delete)
    return fake


def _invoke(args, obj=None):
    with patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()):
        result = CliRunner().invoke(cli, ["--json", *args], obj=obj or {}, catch_exceptions=False)
    return result


def _ok(args):
    result = _invoke(args)
    assert result.exit_code == 0, result.output
    return result


@contextlib.contextmanager
def _login_refused():
    with patch("cli_anything.alexa.alexa_cli._login", side_effect=AssertionError("no login")) as m:
        yield m


def _coro_name(coro):
    return coro.__name__


def _await_coro(coro):
    return asyncio.run(coro)


def _run_with_ctx(callback, as_json: bool = False):
    runner = CliRunner()

    @click.command()
    @click.pass_context
    def _cmd(ctx):
        ctx.obj = {"as_json": as_json}
        callback(ctx)

    return runner.invoke(_cmd, [], catch_exceptions=False)


# ── the reads ────────────────────────────────────────────────────────────


def test_groups_lists_the_music_groups():
    fake = _fake_api()
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        rows = json.loads(_ok(["multiroom", "groups"]).output)
    assert rows == [GROUP_ROW]
    fake.get_multiroom_music_groups.assert_awaited_once()


def test_devices_reads_with_an_optional_premise():
    fake = _fake_api()
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            ["--json", "multiroom", "devices", "--premise", "p1"],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code == 0, out.output
    assert fake.get_multiroom_grouping_devices.await_args.kwargs == {"premise_id": "p1"}
    rows = json.loads(out.output)
    assert rows[0] == {"name": "Kitchen", "serial": "SN1", "device_type": "DT1"}


def test_spaces_lists_the_device_group_spaces():
    fake = _fake_api()
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        parsed = json.loads(_ok(["multiroom", "spaces"]).output)
    assert parsed == [{"id": "g1", "name": "Downstairs", "space_id": "space"}]


# ── create: dry-run by default, local gate before login ──────────────────


def test_create_previews_without_yes_and_does_not_login():
    with _login_refused() as login:
        parsed = json.loads(
            _ok(
                [
                    "multiroom",
                    "create",
                    "Everywhere",
                    "--member",
                    "SN1",
                    "--member",
                    "Kitchen",
                    "--space",
                    "space",
                ]
            ).output
        )
    login.assert_not_called()
    assert parsed["dry_run"] is True
    assert parsed["name"] == "Everywhere"
    assert parsed["members"] == ["SN1", "Kitchen"]
    assert parsed["space"] == "space"
    assert parsed["max_members"] == 10
    assert parsed["hint"] == "re-run with --yes to execute"


def test_create_refuses_blank_name_before_login_with_and_without_yes():
    for yes in (True, False):
        with _login_refused():
            result = _invoke(
                ["multiroom", "create", " ", "--member", "A", "--member", "B", "--space", "s"]
                + (["--yes"] if yes else [])
            )
        assert result.exit_code != 0
        assert "a group name is required" in result.output


def test_create_refuses_a_single_member_in_dry_run_too():
    with _login_refused():
        result = _invoke(["multiroom", "create", "Everywhere", "--member", "SN1", "--space", "s"])
    assert result.exit_code != 0
    assert "at least 2 speakers" in result.output


def test_create_refuses_too_many_members_in_dry_run_too():
    members = [f"SN{n}" for n in range(1, 12)]
    args = ["multiroom", "create", "Everywhere", "--space", "s"]
    for m in members:
        args += ["--member", m]
    with _login_refused():
        result = _invoke(args)
    assert result.exit_code != 0
    assert "at most 10 speakers" in result.output


# ── create: executed with --yes, end-to-end through the real core ────────


def test_create_with_yes_runs_the_real_core_and_reports_the_created_group():
    fake = _fake_api(create=GROUPS[0])
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            [
                "--json",
                "multiroom",
                "create",
                "Everywhere",
                "--member",
                "kitchen",
                "--member",
                "SN2",
                "--space",
                "downstairs",
                "--yes",
            ],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code == 0, out.output
    parsed = json.loads(out.output)
    assert parsed["created"]["id"] == "amzn1.group.1"
    assert parsed["ok"] is True
    assert parsed["space_id"] == "space"
    # members were resolved from the fresh devices read, not passed verbatim
    members = fake.create_multiroom_music_group.await_args.args[2]
    assert [m["dsn"] for m in members] == ["SN1", "SN2"]


def test_create_with_yes_refuses_an_unknown_member_before_the_write():
    fake = _fake_api()
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            [
                "--json",
                "multiroom",
                "create",
                "X",
                "--member",
                "SN1",
                "--member",
                "attic",
                "--space",
                "space",
                "--yes",
            ],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code != 0
    assert "no multiroom-capable device matching" in out.output
    fake.create_multiroom_music_group.assert_not_awaited()


def test_create_with_yes_ok_is_none_when_the_group_could_not_be_identified():
    fake = _fake_api(create=None)
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            [
                "--json",
                "multiroom",
                "create",
                "X",
                "--member",
                "SN1",
                "--member",
                "SN2",
                "--space",
                "space",
                "--yes",
            ],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code == 0, out.output
    parsed = json.loads(out.output)
    assert parsed["created"] is None
    assert parsed["ok"] is None


# ── delete: dry-run by default; --yes verifies by absence ────────────────


def test_delete_previews_without_yes_and_does_not_login():
    with _login_refused() as login:
        parsed = json.loads(_ok(["multiroom", "delete", "Everywhere"]).output)
    login.assert_not_called()
    assert parsed == {
        "dry_run": True,
        "group": "Everywhere",
        "hint": "re-run with --yes to execute",
    }


def test_delete_with_yes_reports_the_verified_bool():
    fake = _fake_api(delete=True)
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            ["--json", "multiroom", "delete", "everywhere", "--yes"],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code == 0, out.output
    parsed = json.loads(out.output)
    assert parsed == {"group": "Everywhere", "group_id": "amzn1.group.1", "ok": True}
    assert fake.delete_multiroom_music_group.await_args.args[1] == "amzn1.group.1"


def test_delete_with_yes_refuses_an_unknown_group_before_the_write():
    fake = _fake_api()
    with (
        patch("cli_anything.alexa.alexa_cli._login", return_value=MagicMock()),
        patch("alexapy.AlexaAPI", fake),
    ):
        out = CliRunner().invoke(
            cli,
            ["--json", "multiroom", "delete", "attic", "--yes"],
            obj={},
            catch_exceptions=False,
        )
    assert out.exit_code != 0
    assert "no music group matching" in out.output
    fake.delete_multiroom_music_group.assert_not_awaited()


def test_delete_refuses_a_blank_target_before_login_identically():
    for yes in (True, False):
        with _login_refused() as login:
            CliRunner().invoke(
                cli,
                ["--json", "multiroom", "delete", " ", *(["--yes"] if yes else [])],
                obj={},
                catch_exceptions=False,
            )
        login.assert_not_called()

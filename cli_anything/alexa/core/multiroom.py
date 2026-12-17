"""Alexa **whole-home audio** — multiroom music speaker groups.

The "Speaker Groups" screen of the Alexa app: cluster several Echo speakers
into one group that plays music *together* (``music everywhere``), or delete
it.  A very common alexapy capability the harness exposed nothing for until
now — five static calls (login only, no per-serial address, like the
notification-sound surface; NOT a ``DeviceRef`` path):

* ``AlexaAPI.get_multiroom_music_groups(login)`` — the WHAFES groups read on
  the app's whole-home-audio host (``/api/wholeHomeAudio/v1/groups``),
  filtered by alexapy to ``clusterType == A3C9PE6TNYLTCH`` (stereo pairs and
  home-theater clusters are deliberately excluded).
* ``AlexaAPI.get_multiroom_grouping_devices(login, premise_id)`` — the
  WHA-capable devices the app's grouping screen offers
  (``/api/wholeHomeAudio/v1/devices``).
* ``AlexaAPI.get_multiroom_spaces(login)`` — the device groups (rooms) a new
  music group can ride under, via the groups GraphQL query with their WHA
  ``spaceId`` (the last dot-segment of the group's endpoint-group id).
* ``AlexaAPI.create_multiroom_music_group(login, name, members, space_id)``
  — the create; alexapy itself validates the V2 payload, confirms the space
  against a fresh ``get_multiroom_spaces`` read and **identifies the created
  group on a re-read** (the one new group whose name matches and whose id was
  not on the before-read) — returning ``None`` when it could not confirm.
* ``AlexaAPI.delete_multiroom_music_group(login, group_id)`` — the delete;
  alexapy fetches the full group first (the app's Lemur delete carries the
  complete core fields, not just the id) and **verifies by re-read**
  (deleted == absent from the after-read), returning ``bool``.

Harness rules kept:

* **Creation inputs are only knowable from fresh reads** — member serials
  come from the grouping-devices read and the space from the spaces read, so
  the create resolves BOTH against fresh reads the same way
  ``echos set-default-sound`` resolves against a fresh catalog, and nothing
  is ever guessed from a cached roster.
* **Refuse before login** what needs no network: a blank group name, a blank
  member target, fewer than 2 members and more than
  ``MAX_MEMBERS`` (10, alexapy's own bound) are refused locally in
  :func:`create_plan`, so dry-run previews fail exactly like executed runs.
* Three-valued verify on create: ``ok`` is ``True`` when alexapy identified
  the created group on its re-read and ``None`` when it did not (that could
  be a refusal or an ambiguous roster — never quietly reported as success).
  The delete needs no extra verify: alexapy's own re-read makes its ``bool``
  a real answer.
"""

from __future__ import annotations

from typing import Any

#: A music group rides ``speakerChannel: "ALL"`` on every member speaker.
SPEAKER_CHANNEL = "ALL"

#: alexapy's grouping bounds (``MULTIROOM_GROUP_MAX_MEMBERS`` = 10).
MIN_MEMBERS = 2
MAX_MEMBERS = 10


def _text(value: Any) -> str | None:
    """Tolerant text read: a bare string, or a GraphQL ``friendlyName`` blob."""
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        inner = value.get("value")
        text = inner.get("text") if isinstance(inner, dict) else None
        if isinstance(text, str) and text:
            return text
    return None


# ── the groups read ───────────────────────────────────────────────────────


def group_row(group: Any) -> dict[str, Any] | None:
    """One music group → the CLI row (pure).

    ``speakers`` lists the member serials (the WHAFES schema keys their member
    devices by ``dsn``).  A record with **no id** cannot be addressed by any
    command (delete names it by id/name, create identifies against fresh
    reads), so it is skipped rather than emitted half-blind.
    """
    if not isinstance(group, dict):
        return None
    group_id = group.get("id")
    if not group_id:
        return None
    members = group.get("members")
    speakers = [
        str(serial)
        for serial in (
            (member.get("dsn") if isinstance(member, dict) else None) for member in (members or [])
        )
        if serial
    ]
    return {
        "id": str(group_id),
        "name": group.get("name"),
        "cluster": group.get("clusterType"),
        "speakers": speakers,
        "space": group.get("spaceId"),
    }


def group_rows(groups: Any) -> list[dict[str, Any]]:
    """The groups read → rows, in the order Amazon lists them (pure)."""
    return [row for row in (group_row(item) for item in groups or []) if row]


# ── the grouping-devices read ─────────────────────────────────────────────


def _device_entries(payload: Any) -> list[Any]:
    """The WHAFES devices document → candidate device records (pure).

    The read answers either a bare list or a wrapper (``devices`` / the raw
    server document); both shapes are handled, junk entries skipped — never
    guessed from hardware models (alexapy's own rule).
    """
    if isinstance(payload, list):
        return list(payload)
    if isinstance(payload, dict):
        for key in ("devices", "deviceList", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return list(value)
    return []


def device_row(entry: Any) -> dict[str, Any] | None:
    """One WHA-capable device → ``{name, serial, device_type}`` (pure).

    The app's grouping screen keys its speakers by ``dsn``; a record with no
    ``dsn`` cannot be a member, so it shows in the roster with ``serial:
    None`` when it carries a name and is skipped only when it carries
    neither name nor serial (nothing a command can do with it).
    """
    if not isinstance(entry, dict):
        return None
    serial = entry.get("dsn") or entry.get("serialNumber")
    name = _text(entry.get("deviceName") or entry.get("accountName") or entry.get("friendlyName"))
    if not serial and not name:
        return None
    return {
        "name": name,
        "serial": str(serial) if serial else None,
        "device_type": entry.get("deviceType"),
    }


def device_rows(payload: Any) -> list[dict[str, Any]]:
    """The grouping-devices read → rows, in the order Amazon lists them (pure)."""
    return [row for row in (device_row(item) for item in _device_entries(payload)) if row]


# ── the spaces read ───────────────────────────────────────────────────────


def space_row(space: Any) -> dict[str, Any] | None:
    """One device-group space → ``{id, name, space_id}`` (pure).

    alexapy's ``get_multiroom_spaces`` already derives ``spaceId`` from the
    group id; a space without one cannot back a create (the payload's
    ``spaceId`` field) and is skipped.
    """
    if not isinstance(space, dict):
        return None
    space_id = space.get("spaceId")
    if not space_id:
        return None
    return {
        "id": space.get("id"),
        "name": space.get("name"),
        "space_id": str(space_id),
    }


def space_rows(spaces: Any) -> list[dict[str, Any]]:
    """The spaces read → rows, in the order Amazon lists them (pure)."""
    return [row for row in (space_row(item) for item in spaces or []) if row]


# ── resolution ────────────────────────────────────────────────────────────


def resolve_group(groups: Any, target: str) -> dict[str, Any]:
    """The music group a ``multiroom delete`` targets (pure).

    Exact id first, then the name case-folded — a name shared by two groups
    is ambiguous and refused with both ids listed.  Resolved against a
    **fresh** groups read (never a cached row), and the blank case is refused
    the same way the write path treats it.
    """
    target = (target or "").strip()
    if not target:
        raise ValueError("a group is required — `multiroom groups` lists them")
    rows = group_rows(groups)
    if not rows:
        raise ValueError(f"cannot resolve group {target!r}: no music groups on the account")
    by_id = [row for row in rows if row["id"] == target]
    if len(by_id) == 1:
        return by_id[0]
    by_name = [row for row in rows if (row["name"] or "").casefold() == target.casefold()]
    if len(by_name) > 1:
        ids = ", ".join(str(row["id"]) for row in by_name)
        raise ValueError(f"multiple groups named {target!r} — pick an id: {ids}")
    if by_name:
        return by_name[0]
    raise ValueError(f"no music group matching {target!r} — `multiroom groups` lists them")


def resolve_space(spaces: Any, target: str) -> dict[str, Any]:
    """The space (device group) a ``multiroom create --space`` targets (pure).

    Takes the raw spaces read (the same contract :func:`resolve_group`
    follows — it never re-flattens a caller's rows).  Exact ``spaceId``
    first, then name case-folded; ambiguity and no-match are refused — the
    create payload rides on the ``spaceId``, so guessing is not a thing this
    surface does either.
    """
    target = (target or "").strip()
    if not target:
        raise ValueError("a space is required — `multiroom spaces` lists them")
    rows = space_rows(spaces)
    if not rows:
        raise ValueError(f"cannot resolve space {target!r}: no device-group spaces on the account")
    by_id = [row for row in rows if row["space_id"] == target]
    if len(by_id) == 1:
        return by_id[0]
    by_name = [row for row in rows if (row["name"] or "").casefold() == target.casefold()]
    if len(by_name) > 1:
        raise ValueError(f"multiple spaces named {target!r} — pick a space id")
    if by_name:
        return by_name[0]
    raise ValueError(
        f"no space matching {target!r} — `multiroom spaces` lists the spaces a group can ride"
    )


def resolve_members(
    candidate_rows: list[dict[str, Any]], targets: list[str]
) -> list[dict[str, Any]]:
    """The grouping-devices rows the create's ``--member`` flags target (pure).

    Each target is matched by serial (``dsn``) first, then by name
    case-folded; an unknown target is refused naming the candidates read, a
    device with no ``deviceType`` cannot enter the V2 payload, and the same
    speaker twice is refused (alexapy rejects duplicate ``dsn`` payloads).
    """
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for target in targets:
        match = (target or "").strip()
        if not match:
            raise ValueError("a member must name a device — repeat --member per speaker")
        hits = [
            row
            for row in candidate_rows
            if (row.get("serial") or "").casefold() == match.casefold()
        ] or [
            row for row in candidate_rows if (row.get("name") or "").casefold() == match.casefold()
        ]
        if not hits:
            raise ValueError(f"no multiroom-capable device matching {match!r}")
        row = hits[0]
        if row.get("device_type") is None:
            raise ValueError(
                f"cannot group {match!r}: its device record has no deviceType — "
                "the create payload needs it"
            )
        if row["serial"] in seen:
            raise ValueError(f"speaker {row['name'] or row['serial']!r} listed twice")
        seen.add(row["serial"])
        resolved.append(row)
    return resolved


def build_member_payloads(members: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Resolved members → alexapy's V2 member dicts (pure).

    Every speaker rides ``speakerChannel: "ALL"`` — the modern Fuji flow's
    member schema (alexapy's own create builds the same shape).
    """
    return [
        {"dsn": row["serial"], "deviceType": row["device_type"], "speakerChannel": SPEAKER_CHANNEL}
        for row in members
    ]


def create_plan(name: str, members: list[str], space: str) -> dict[str, Any]:
    """The create's local plan: the dry-run preview AND the pre-write gate (pure).

    Validates everything that needs no network — blank name / member target /
    space, and the 2..``MAX_MEMBERS`` bound alexapy itself enforces on the
    payload — so a dry-run preview fails exactly like the ``--yes`` run that
    follows it, before any session is touched.  The preview pins the member
    targets and space verbatim (the executed run resolves them against fresh
    reads, per the freshness rule in the module docstring).
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("a group name is required")
    targets = [(member or "").strip() for member in members]
    if not targets or len(targets) < MIN_MEMBERS:
        raise ValueError(
            f"a music group needs at least {MIN_MEMBERS} speakers (got {len(targets)})"
        )
    if len(targets) > MAX_MEMBERS:
        raise ValueError(f"a music group holds at most {MAX_MEMBERS} speakers (got {len(targets)})")
    if any(not target for target in targets):
        raise ValueError("a member target must not be blank")
    space = (space or "").strip()
    if not space:
        raise ValueError("a space is required — `multiroom spaces` lists them")
    return {
        "name": name,
        "members": targets,
        "space": space,
        "max_members": MAX_MEMBERS,
    }


# ── the live wrappers ─────────────────────────────────────────────────────


async def fetch_groups(login) -> list[dict[str, Any]]:
    """The account's multiroom music groups (wrapper).

    alexapy returns ``None`` for an unreadable response — surfaced as an
    explicit ValueError rather than an empty table that would read as "no
    groups" when Amazon actually answered nothing.
    """
    from alexapy import AlexaAPI

    groups = await AlexaAPI.get_multiroom_music_groups(login)
    if groups is None:
        raise ValueError(
            "the music groups read answered nothing — the whole-home-audio host "
            "rejected or was unreachable; re-run to retry"
        )
    return group_rows(groups)


async def fetch_devices(login, premise_id: str | None = None) -> list[dict[str, Any]]:
    """The WHA-capable devices the grouping screen offers (wrapper).

    An optional ``premise_id`` scopes a multi-premises account, exactly like
    the app's device picker passes it.  Unreadable → ValueError, same rule
    as :func:`fetch_groups`.
    """
    from alexapy import AlexaAPI

    devices = await AlexaAPI.get_multiroom_grouping_devices(login, premise_id=premise_id)
    if devices is None:
        raise ValueError("the multiroom devices read answered nothing — re-run to retry")
    return device_rows(devices)


async def fetch_spaces(login) -> list[dict[str, Any]]:
    """The device-group spaces a new group can ride under (wrapper)."""
    from alexapy import AlexaAPI

    spaces = await AlexaAPI.get_multiroom_spaces(login)
    if spaces is None:
        raise ValueError("the multiroom spaces read answered nothing — re-run to retry")
    return space_rows(spaces)


async def create_multiroom_group(
    login, name: str, members: list[str], space: str
) -> dict[str, Any]:
    """Create a music group, resolving every input against a fresh read (wrapper).

    The local plan is validated FIRST (no network for a blank name or a
    wrong-sized member list); then members resolve against a fresh
    grouping-devices read and the space against a fresh spaces read.  alexapy
    performs the V2 create and identifies the new group on its own re-read;
    ``ok`` is ``True`` when it did and ``None`` when it did not (refusal or
    ambiguous roster — never reported as success), with the identified group
    flattened into ``created``.
    """
    from alexapy import AlexaAPI

    plan = create_plan(name, members, space)
    candidates = device_rows(await AlexaAPI.get_multiroom_grouping_devices(login, premise_id=None))
    resolved = resolve_members(candidates, plan["members"])
    spaces = await AlexaAPI.get_multiroom_spaces(login)
    if spaces is None:
        raise ValueError(
            "the multiroom spaces read answered nothing — cannot confirm the space "
            "the create payload rides on; re-run to retry"
        )
    chosen = resolve_space(spaces, plan["space"])
    created = await AlexaAPI.create_multiroom_music_group(
        login,
        plan["name"],
        build_member_payloads(resolved),
        space_id=chosen["space_id"],
    )
    return {
        "name": plan["name"],
        "space": chosen["name"] or chosen["space_id"],
        "space_id": chosen["space_id"],
        "members": resolved,
        "created": group_row(created),
        "ok": True if created else None,
    }


async def delete_multiroom_group(login, target: str) -> dict[str, Any]:
    """Delete a music group by id or name, via alexapy's verified delete (wrapper).

    The group resolves against a **fresh** groups read (the delete needs the
    full record, which alexapy fetches itself by id); alexapy then verifies
    by re-read and its ``bool`` — deleted == absent from the after-read — is
    surfaced as ``ok`` verbatim.
    """
    from alexapy import AlexaAPI

    group = resolve_group(await AlexaAPI.get_multiroom_music_groups(login), target)
    if group["id"] == "draft":
        raise ValueError("a draft group cannot be deleted — it was never saved")
    ok = await AlexaAPI.delete_multiroom_music_group(login, group["id"])
    return {
        "group": group["name"] or group["id"],
        "group_id": group["id"],
        "ok": bool(ok),
    }

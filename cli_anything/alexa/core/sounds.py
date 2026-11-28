"""Echo **notification sounds** — the alarm / timer sound a speaker plays.

The one notification surface alexapy wraps that the harness exposed nothing
for until now.  Amazon keeps a catalog of sounds *per Echo* (``/api/
notification/sounds`` — what that speaker can play for an **Alarm** or a
**Timer**), a *default* for each alert type (``/api/notification/default-
sound``) and a per-device write.  This is the "Alarms → sound" picker of the
Alexa app.

Alexapy wraps all three halves as *static* methods (login + serial +
deviceType, like the equalizer / notification-volume surfaces — not instance
methods, so NOT a ``DeviceRef`` path):

* ``AlexaAPI.get_notification_sounds(login, serial, device_type,
  software_version, notification_type)`` — the roster read.  Unlike the
  equalizer / volume reads it also rides on **softwareVersion**, so a record
  missing that field cannot be asked (and shows ``sounds: None`` in the
  roster rather than disappearing).
* ``AlexaAPI.get_default_notification_sound(login, serial, device_type,
  notification_type)`` — the per-Echo default read.
* ``AlexaAPI.set_default_notification_sound(login, serial, device_type,
  sound_id, notification_type)`` — the write.  It wants the **id**, and ids
  are only knowable from the sounds list, so resolution happens on a fresh
  list (never a cached row — the same freshness rule the version-gated list
  edits follow).  The write answers ``True`` whenever the HTTP response
  merely *exists* — nothing about what Amazon stored — so the executed write
  re-reads the default-sound document and reports ``ok`` from what Amazon
  holds: ``True`` when the observed id equals the request, ``False`` when it
  differs, and ``None`` (could not check) when the verify read answered
  nothing — the same three-valued verify the equalizer / notification-volume
  / locks / Kids writes use.
"""

from __future__ import annotations

from typing import Any

from cli_anything.alexa.core import devices_meta, equalizer

#: CLI-facing alert types and the strings Amazon's API expects in
#: ``alertType``/``notificationType``.  Only these two keep a sound catalog
#: (alarms and timers); reminders use the account's own sounds.
ALERT_TYPES = {"alarm": "Alarm", "timer": "Timer"}


def normalize_alert_type(value: Any) -> str:
    """A CLI alert type → the string Amazon's API expects (pure).

    Case-insensitive so ``--type Timer`` works like ``--type timer``;
    anything else is refused with the valid values listed.  Raises
    ``ValueError`` with a caller-facing message; the CLI surfaces it
    verbatim, before login, per the harness-wide rule.
    """
    key = (value or "").strip().lower()
    if key not in ALERT_TYPES:
        valid = " / ".join(sorted(ALERT_TYPES))
        raise ValueError(f"unknown notification type {value!r}; expected {valid}")
    return ALERT_TYPES[key]


def flatten_sound(item: Any) -> dict[str, str | None] | None:
    """One sound catalog entry → ``{id, name}`` (pure).

    ``soundId`` is sometimes a dict (``{"id", "providerId"}``) and sometimes
    a bare string, and both ``displayName`` and ``name`` appear in the wild;
    everything is optional and a shape with **no id at all** is unusable — a
    write could never name it — so it is skipped (``None``) rather than
    emitted half-blind.
    """
    if not isinstance(item, dict):
        return None
    raw = item.get("soundId")
    sound_id = raw.get("id") if isinstance(raw, dict) else raw
    sound_id = sound_id or item.get("id")
    if not sound_id:
        return None
    return {"id": str(sound_id), "name": item.get("displayName") or item.get("name")}


def sound_rows(items: Any) -> list[dict[str, str | None]]:
    """The catalog read → rows, in the order Amazon lists them (pure)."""
    return [row for row in (flatten_sound(item) for item in items or []) if row]


def find_sound(items: Any, target: str) -> dict[str, str | None]:
    """The sound a ``set-default-sound`` write targets (pure).

    Resolved against a **fresh** list — ids are only knowable from it, so a
    cached row is never trusted (the same freshness rule the version-gated
    list edits follow).  Match is exact *id* first (ids are case-sensitive),
    then the display name case-folded; a name shared by two ids is ambiguous
    and refused with both listed, because guessing a default alarm sound is
    not a thing the CLI ever does.
    """
    if not (target or "").strip():
        raise ValueError("a sound is required — see `echos sounds <device>` for the catalog")
    rows = sound_rows(items)
    matches = [row for row in rows if row["id"] == target] or [
        row for row in rows if (row["name"] or "").casefold() == target.casefold()
    ]
    if not rows:
        raise ValueError(
            f"cannot resolve sound {target!r}: the device's sound catalog is empty or "
            "could not be read — `echos sounds <device>` shows what Amazon answers"
        )
    if len(matches) > 1:
        ids = ", ".join(str(m["id"]) for m in matches)
        raise ValueError(f"sound {target!r} is ambiguous — matches ids: {ids}")
    if not matches:
        raise ValueError(f"no sound matching {target!r} — see `echos sounds <device>`")
    return matches[0]


def observed_default(payload: Any) -> dict[str, str | None] | None:
    """The default sound as Amazon holds it NOW, flattened (pure).

    ``None`` when the fresh read answered nothing — the verify's "could not
    check" answer, never a quiet pass.
    """
    return flatten_sound(payload) if isinstance(payload, dict) else None


def verify_default_sound(expected_id: str, observed: Any) -> bool | None:
    """Three-valued verify: did Amazon keep the default we asked for? (pure)

    ``True`` when the re-read default equals the requested *id*; ``False``
    when it differs; ``None`` when the verify read answered nothing (or was
    unreadable) — never a silent ``False``, never a quiet pass.
    """
    row = observed_default(observed)
    if row is None:
        return None
    return row["id"] == expected_id


def _unaddressable(record: dict[str, Any]) -> list[str]:
    """Names of the fields the sounds reads need that the record lacks (pure)."""
    return [
        label
        for label, value in (
            ("serialNumber", record.get("serialNumber")),
            ("deviceType", record.get("deviceType")),
            ("softwareVersion", record.get("softwareVersion")),
        )
        if not value
    ]


async def _reads(login, record: dict[str, Any], alert: str) -> tuple[Any, Any]:
    """The two per-Echo reads for one alert type (wrapper).

    ``(None, None)`` when the record cannot be addressed — alexapy's
    ``get_notification_sounds`` rides on ``softwareVersion`` too, so a
    record missing any field is skipped rather than half-asked; the roster
    row stays visible with ``None`` values instead.
    """
    from alexapy import AlexaAPI

    if _unaddressable(record):
        return None, None
    sounds = await AlexaAPI.get_notification_sounds(
        login,
        record["serialNumber"],
        record["deviceType"],
        record["softwareVersion"],
        alert,
    )
    default = await AlexaAPI.get_default_notification_sound(
        login, record["serialNumber"], record["deviceType"], alert
    )
    return sounds, default


def summary_row(record: dict[str, Any], sounds: Any, default: Any, alert: str) -> dict[str, Any]:
    """One Echo's roster summary row (pure).

    ``sounds``/``default`` are ``None`` for a device Amazon did not (or could
    not) answer for — *visible* rather than silently dropped, the same rule
    the equalizer roster's ``None`` bands follow.
    """
    rows = sound_rows(sounds)
    observed = observed_default(default)
    return {
        "device": record.get("accountName") or record.get("serialNumber"),
        "serial": record.get("serialNumber"),
        "type": alert,
        "sounds": len(rows) if rows else None,
        "default": observed["name"] or observed["id"] if observed else None,
    }


def detail(record: dict[str, Any], sounds: Any, default: Any, alert_type: str) -> dict[str, Any]:
    """One Echo's full sounds payload: the catalog + the current default (pure).

    The default is surfaced twice, deliberately: as its own row (``None``
    when Amazon answers nothing — "could not read" is not the same answer as
    "no sounds") and as ``default: True`` on the catalog entry with the same
    id, so a JSON consumer can highlight it without a second pass.
    """
    default_row = observed_default(default)
    rows = sound_rows(sounds)
    for row in rows:
        row["default"] = bool(default_row and row["id"] == default_row["id"])
    return {
        "device": record.get("accountName") or record.get("serialNumber"),
        "serial": record.get("serialNumber"),
        "deviceType": record.get("deviceType"),
        "type": alert_type,
        "default": default_row,
        "sounds": rows,
    }


async def fetch_sounds(
    login, device: str | None = None, alert_type: Any = "alarm"
) -> list[dict[str, Any]] | dict[str, Any]:
    """Alarm/timer sounds per Echo, or the full catalog for ONE Echo.

    The whole roster by default (one ``sounds`` + one ``default`` GET per
    device); name a device (or serial) for its full catalog — refused locally
    if unknown.  A device record without ``softwareVersion`` cannot be asked
    (alexapy's call rides on it) and shows ``sounds: None`` rather than
    disappearing.
    """
    alert = normalize_alert_type(alert_type)
    record_list = await devices_meta.fetch_devices(login)
    if device:
        record = equalizer.resolve_equalizer_target(record_list, device)
        sounds, default = await _reads(login, record, alert)
        return detail(record, sounds, default, alert)
    out: list[dict[str, Any]] = []
    for record in record_list:
        sounds, default = await _reads(login, record, alert)
        out.append(summary_row(record, sounds, default, alert))
    return out


async def set_default_sound(
    login, target: str, sound: str, alert_type: Any = "alarm"
) -> dict[str, Any]:
    """Set ONE Echo's default alarm/timer sound, then verify by re-read.

    The target is resolved against a **fresh** sound catalog (ids are only
    knowable from it; a cached row is never trusted), so the device record
    must carry ``softwareVersion`` or the write is refused before anything is
    sent.  The write answers ``True`` whenever a response merely exists, so
    the executed write re-reads the default-sound document and reports ``ok``
    per :func:`verify_default_sound`.
    """
    from alexapy import AlexaAPI

    alert = normalize_alert_type(alert_type)
    record = equalizer.resolve_equalizer_target(await devices_meta.fetch_devices(login), target)
    serial = record["serialNumber"]
    device_type = record["deviceType"]
    unaddressable = _unaddressable(record)
    if unaddressable:
        raise ValueError(
            "cannot set a default sound on "
            f"{record.get('accountName') or serial!r}: the device record has no "
            f"{', '.join(unaddressable)} — the sound catalog read needs every one of "
            "them; re-run `echos list` and pick a device Amazon knows"
        )
    wanted = find_sound(
        await AlexaAPI.get_notification_sounds(
            login, serial, device_type, record["softwareVersion"], alert
        ),
        sound,
    )
    sent = await AlexaAPI.set_default_notification_sound(
        login, serial, device_type, wanted["id"], alert
    )
    observed = observed_default(
        await AlexaAPI.get_default_notification_sound(login, serial, device_type, alert)
    )
    return {
        "device": record.get("accountName"),
        "serial": serial,
        "type": alert,
        "sound": wanted["name"] or wanted["id"],
        "sound_id": wanted["id"],
        "sent": bool(sent),
        "observed": observed,
        "ok": verify_default_sound(wanted["id"], observed),
    }

"""cli-anything-alexa — manage Amazon Alexa from the command line.

Built on the unofficial Alexa web API (the one the app uses) via `alexapy`,
reusing an existing cookie session (e.g. Home Assistant's alexa_media
pickle) so there is no per-call MFA. Sibling of cli-anything-homeassistant
and cli-anything-zigbee2mqtt — same Click + REPL + `--json` conventions.
"""

from __future__ import annotations

import json
import shlex
import sys
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path

import click

from cli_anything.alexa.core import activity as activity_core
from cli_anything.alexa.core import appliances as appliances_pure
from cli_anything.alexa.core import bluetooth as bluetooth_core
from cli_anything.alexa.core import control as control_core
from cli_anything.alexa.core import devices as devices_core
from cli_anything.alexa.core import devices_meta as devices_meta_core
from cli_anything.alexa.core import endpoints as endpoints_core
from cli_anything.alexa.core import equalizer as equalizer_core
from cli_anything.alexa.core import events as events_core
from cli_anything.alexa.core import groups as groups_core
from cli_anything.alexa.core import kids as kids_core
from cli_anything.alexa.core import lists as lists_core
from cli_anything.alexa.core import media as media_core
from cli_anything.alexa.core import multiroom as multiroom_core
from cli_anything.alexa.core import notifications as notifications_core
from cli_anything.alexa.core import project
from cli_anything.alexa.core import routines as routines_core
from cli_anything.alexa.core import scenes as scenes_core
from cli_anything.alexa.core import sequences as sequences_core
from cli_anything.alexa.core import session as session_core
from cli_anything.alexa.core import smarthome as smarthome_core
from cli_anything.alexa.core import sounds as sounds_core
from cli_anything.alexa.core.formatting import render_table

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}


def _resolve_version() -> str:
    try:
        return _pkg_version("cli-anything-alexa")
    except PackageNotFoundError:
        return "0.20.0+unknown"


__version__ = _resolve_version()


# ──────────────────────────────────────────────────────── helpers


def _abort(message: str) -> None:
    click.echo(f"error: {message}", err=True)
    sys.exit(1)


def emit(ctx: click.Context, data) -> None:
    if ctx.obj.get("as_json"):
        click.echo(json.dumps(data, indent=2, default=str, sort_keys=True))
        return
    if data is None:
        return
    if isinstance(data, str):
        click.echo(data)
        return
    if isinstance(data, list):
        if data and isinstance(data[0], dict):
            click.echo(render_table(data))
        else:
            for item in data:
                click.echo(str(item))
        return
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                click.echo(f"{k}: {json.dumps(v, default=str)}")
            else:
                click.echo(f"{k}: {v}")
        return
    click.echo(str(data))


def _require_email(ctx) -> str:
    email = ctx.obj.get("email")
    if not email:
        _abort(
            "no Amazon account email configured. Set it with:\n"
            "  cli-anything-alexa --email you@example.com config save\n"
            "then `auth import-pickle <ha-pickle>` or `auth login`."
        )
    return email


def _login(ctx):
    """Load + validate a session, aborting cleanly on failure."""
    email = _require_email(ctx)
    try:
        return session_core.run_async(
            session_core.load_session(
                email,
                url=ctx.obj.get("url", "amazon.co.uk"),
                config_dir=ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR),
                create_dir=not ctx.obj.get("read_in_place", False),
            )
        )
    except session_core.AlexaSessionError as exc:
        _abort(str(exc))
    except Exception as exc:  # noqa: BLE001 - never leak a raw traceback
        _abort(
            f"could not establish an Alexa session ({type(exc).__name__}: {exc}). "
            "Run `cli-anything-alexa auth login` to (re)authenticate."
        )


def _run(ctx, coro):
    """Run a live-call coroutine, turning network/API errors into a friendly
    abort instead of a raw traceback. ``ValueError`` (caller-facing messages
    raised by the core modules) is surfaced verbatim."""
    try:
        return session_core.run_async(coro)
    except session_core.AlexaSessionError as exc:
        _abort(str(exc))
    except ValueError as exc:
        _abort(str(exc))
    except Exception as exc:  # noqa: BLE001 - friendly, never a traceback
        _abort(
            f"the Alexa request failed ({type(exc).__name__}: {exc}). "
            "If this persists, re-authenticate with `auth login` — the saved "
            "session may have expired."
        )


# ──────────────────────────────────────────────────────── root


@click.group(context_settings=CONTEXT_SETTINGS, invoke_without_command=True)
@click.option("--email", default=None, help="Amazon account email")
@click.option("--url", default=None, help="Account region host (default amazon.co.uk)")
@click.option(
    "--config",
    "config_path",
    default=None,
    type=click.Path(),
    help="Profile path (default ~/.config/cli-anything-alexa/config.json)",
)
@click.option(
    "--cookie-dir",
    "cookie_dir",
    default=None,
    envvar="CLI_ALEXA_COOKIE_DIR",
    help="Read/write the cookie at this dir IN PLACE (HA layout: "
    "<dir>/.storage/alexa_media.<email>.cookies). Point it at HA's "
    "config base (e.g. /config) to reuse HA's LIVE rotating "
    "cookie. Env: CLI_ALEXA_COOKIE_DIR.",
)
@click.option(
    "--json", "as_json", is_flag=True, default=False, help="Emit machine-readable JSON output"
)
@click.version_option(version=__version__, prog_name="cli-anything-alexa")
@click.pass_context
def cli(ctx, email, url, config_path, cookie_dir, as_json):
    """cli-anything-alexa — Amazon Alexa management over the unofficial web API."""
    ctx.ensure_object(dict)
    cfg_path_obj = Path(config_path).expanduser() if config_path else None
    cfg = project.load_config(cfg_path_obj)
    cfg = project.merge_cli_overrides(cfg, email=email, url=url)
    ctx.obj.update(cfg)
    ctx.obj["as_json"] = as_json
    ctx.obj["config_path"] = cfg_path_obj
    # Resolve the cookie/config dir ONCE (flag > env > $HOME > /tmp fallback)
    # so write (import-pickle) and read (status / live calls) always agree.
    # read_in_place: when --cookie-dir / env is set we read HA's live cookie at
    # that location and never create/copy into it.
    ctx.obj["read_in_place"] = bool(cookie_dir)
    ctx.obj["cookie_dir"] = session_core.resolve_config_dir(cookie_dir)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ──────────────────────────────────────────────────────── profile


@cli.group()
def config():
    """Local connection profile (~/.config/cli-anything-alexa/config.json)."""


@config.command("show")
@click.pass_context
def config_show(ctx):
    safe = {k: v for k, v in ctx.obj.items() if k not in ("config_path", "as_json")}
    emit(ctx, safe)


@config.command("save")
@click.pass_context
def config_save(ctx):
    out = project.save_config(dict(ctx.obj), ctx.obj.get("config_path"))
    emit(ctx, {"saved": str(out)})


# ──────────────────────────────────────────────────────── auth


@cli.group()
def auth():
    """Manage the Alexa session (login / status / ping / refresh / logout / totp)."""


@auth.command("import-pickle")
@click.argument("pickle_path", type=click.Path())
@click.option("--email", default=None, help="Override the account email (else uses the profile's)")
@click.option(
    "--allow-any-path",
    is_flag=True,
    help="Accept a pickle outside a '.storage' directory. Unpickling runs code: only for files you trust.",
)
@click.pass_context
def auth_import_pickle(ctx, pickle_path, email, allow_any_path):
    """Import an existing alexapy cookie (e.g. HA's alexa_media.<email>.pickle).

    Copies the cookie into the resolved config dir (``--cookie-dir`` > env >
    $HOME/.config/cli-anything-alexa > /tmp fallback) under the name alexapy
    expects, so later commands reuse the session with no MFA.

    \b
    HEADS-UP: this is a one-time SNAPSHOT. If Home Assistant is actively using
    the same account it rotates the cookie constantly, so the copy goes stale
    within seconds (auth flips logged_in true->false mid-session). For HA reuse
    prefer reading HA's LIVE cookie in place:
      cli-anything-alexa --cookie-dir /config auth status
    Use import-pickle for a standalone copy you keep fresh via `auth login`.
    """
    em = email or ctx.obj.get("email")
    if not em:
        _abort("need --email or a configured email to name the cookie")
    if ctx.obj.get("read_in_place"):
        _abort(
            "--cookie-dir reads the cookie IN PLACE — copying with "
            "import-pickle would be pointless (and goes stale). Just run "
            f"`--cookie-dir {ctx.obj.get('cookie_dir')} auth status` to use "
            "the live cookie there directly."
        )
    config_dir = ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR)
    try:
        dest = session_core.import_pickle(
            pickle_path, em, config_dir=config_dir, allow_any_path=allow_any_path
        )
    except session_core.AlexaSessionError as exc:
        _abort(str(exc))
    # persist the email into the profile for convenience
    cfg = dict(ctx.obj)
    cfg["email"] = em
    project.save_config(cfg, ctx.obj.get("config_path"))
    ok = session_core.run_async(
        session_core.test_loggedin(
            em, url=ctx.obj.get("url", "amazon.co.uk"), config_dir=config_dir
        )
    )
    emit(ctx, {"imported": str(dest), "email": em, "logged_in": ok})


@auth.command("login")
@click.option("--email", default=None, help="Amazon account email (prompted if omitted)")
@click.option(
    "--url",
    "region",
    default=None,
    help="Account region host, e.g. amazon.co.uk / amazon.com / amazon.de",
)
@click.option(
    "--password", default=None, help="Password — switches to the SCRIPTED (headless/CI) login"
)
@click.option(
    "--otp-secret", default=None, help="Base32 TOTP secret for the scripted login's 2FA (headless)"
)
@click.option(
    "--host",
    default=None,
    help=f"Proxy bind host (default {session_core.DEFAULT_PROXY_HOST}; "
    "use 0.0.0.0 to log in from another machine)",
)
@click.option(
    "--port", type=int, default=None, help=f"Proxy port (default {session_core.DEFAULT_PROXY_PORT})"
)
@click.option(
    "--timeout",
    type=float,
    default=600.0,
    help="Seconds to wait for the browser login (proxy flow)",
)
@click.pass_context
def auth_login(ctx, email, region, password, otp_secret, host, port, timeout):
    """Log in to Amazon. Guided browser-proxy login by default (recommended).

    \b
    The default flow needs NO Home Assistant and handles captcha / 2FA
    natively because you complete Amazon's own login pages in a browser:
      1. it starts a tiny local web proxy and prints a URL,
      2. you open that URL and log in to Amazon as normal,
      3. on success the session cookie is saved locally — done.

    For headless / CI, pass --password (and --otp-secret for 2FA) to use the
    scripted login instead. Existing HA users can also `auth import-pickle`.
    """
    em = email or ctx.obj.get("email")
    as_json = ctx.obj.get("as_json")
    if not em:
        if as_json:
            _abort("--email is required with --json")
        em = click.prompt("Amazon account email")

    region = region or ctx.obj.get("url") or "amazon.co.uk"
    if not as_json and region == "amazon.co.uk" and not (ctx.obj.get("url")):
        region = click.prompt("Account region host", default="amazon.co.uk")

    def _persist():
        cfg = dict(ctx.obj)
        cfg["email"] = em
        cfg["url"] = region
        project.save_config(cfg, ctx.obj.get("config_path"))

    # ── Scripted (headless/CI) login: only when a password is supplied ──
    if password is not None:

        def otp_cb():
            return click.prompt("OTP / 2FA code")

        try:
            _run(
                ctx,
                session_core.fresh_login(
                    em,
                    password,
                    url=region,
                    config_dir=ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR),
                    otp_secret=otp_secret or "",
                    otp_callback=None if otp_secret else otp_cb,
                ),
            )
        except session_core.AlexaSessionError as exc:
            _abort(str(exc))
        _persist()
        emit(ctx, {"logged_in": True, "email": em, "method": "scripted"})
        return

    # ── Guided proxy browser login (default, recommended) ──
    pport = port if port is not None else session_core.DEFAULT_PROXY_PORT
    phost = host if host is not None else session_core.DEFAULT_PROXY_HOST

    def on_url(access_url):
        if as_json:
            return
        click.echo("")
        click.echo("Browser login — three steps:")
        click.echo(f"  1. Open this URL in a browser:  {access_url}")
        click.echo("  2. Sign in to Amazon as you normally would (captcha / 2FA")
        click.echo("     are handled by Amazon's own pages).")
        click.echo("  3. When it says you can close the window, you are done.")
        if phost == session_core.BIND_ALL_HOST:
            click.echo("")
            click.echo(
                f"  (bound to 0.0.0.0 — from another machine open http://<this-host>:{pport} )"
            )
        click.echo("")
        click.echo("Waiting for login to complete... (Ctrl-C to cancel)")

    try:
        session_core.run_async(
            session_core.proxy_login(
                em,
                url=region,
                config_dir=ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR),
                host=phost,
                port=pport,
                timeout=timeout,
                on_url=on_url,
            )
        )
    except KeyboardInterrupt:
        _abort("login cancelled.")
    except session_core.AlexaSessionError as exc:
        _abort(str(exc))
    except OSError as exc:
        _abort(
            f"could not start the login proxy on {phost}:{pport} ({exc}). "
            "Try a different --port, or --host 0.0.0.0 for a remote box."
        )
    _persist()
    if as_json:
        emit(ctx, {"logged_in": True, "email": em, "method": "proxy"})
    else:
        click.echo(
            f"Logged in as {em} ({region}). You're all set — try `cli-anything-alexa devices list`."
        )


@auth.command("enroll")
@click.option("--email", default=None, help="Amazon account email (prompted if omitted)")
@click.option(
    "--url",
    "region",
    default=None,
    help="Enrollment region host (only host alexapy's enrollment flow supports: "
    "amazon.com, amazon.co.uk, amazon.de, amazon.fr, amazon.it, amazon.es, "
    "amazon.ca, amazon.co.jp — see --json error for the live list)",
)
@click.option(
    "--serial",
    default=None,
    help="Device serial for the enrollment identity (default: a generated one)",
)
@click.option(
    "--redirect-url",
    default=None,
    help="The pasted /ap/maplanding redirect URL (skips the interactive paste prompt)",
)
@click.option(
    "--start",
    is_flag=True,
    default=False,
    help="Phase 1 only: print the enrollment URL and save the flow state "
    "(finish later/on another machine with --finish)",
)
@click.option(
    "--finish",
    is_flag=True,
    default=False,
    help="Phase 2: finish the saved flow state with the pasted redirect URL",
)
@click.pass_context
def auth_enroll(ctx, email, region, serial, redirect_url, start, finish):
    """Enroll by device: the paste-URL PKCE flow from alexapy's secureauth
    redesign (the fourth auth path).

    \b
    No proxy, no password, ever:
      1. print Amazon's own enrollment URL (or `--start` and come back later),
      2. open it, sign in as normal — captcha / 2FA are Amazon's own pages,
      3. paste the full /ap/maplanding URL the browser lands on,
      4. the code is exchanged for DURABLE device credentials — a refresh
         token + mac_dms saved (chmod 0600) as credentials.json — and the
         session cookie is minted from them, verified and saved like any
         other login.

    Requires alexapy >= 1.34. mac_dms lands with the credentials, so
    `events listen` works straight after enrollment.
    """
    from cli_anything.alexa.core import enroll as enroll_core

    em = email or ctx.obj.get("email")
    as_json = ctx.obj.get("as_json")
    if not em:
        if as_json:
            _abort("--email is required with --json")
        em = click.prompt("Amazon account email")
    region = region or ctx.obj.get("url") or "amazon.co.uk"
    config_dir = ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR)
    state_file = enroll_core.enrollment_state_path(config_dir)

    try:
        if finish:
            flow = enroll_core.load_flow_state(state_file)
            region = flow.domain  # activate on the flow's own enrollment host
            if not redirect_url and as_json:
                _abort("--redirect-url is required with --json --finish")
            if not redirect_url:
                redirect_url = click.prompt(
                    "Paste the page URL your browser landed on after the Amazon sign-in redirect"
                )
        else:
            flow = enroll_core.new_flow(region, serial=serial)
            region = flow.domain  # normalized inside new_flow
            # Persist the flow BEFORE anything else, so an interrupted or
            # two-phase session can resume with --finish instead of burning
            # the PKCE verifier.
            enroll_core.save_flow_state(state_file, flow)
            if start:
                emit(
                    ctx,
                    {
                        **enroll_core.flow_row(flow),
                        "started": True,
                        "enrollment_state_file": str(state_file),
                        "hint": "run `auth enroll --finish --redirect-url "
                        "<pasted URL>` to complete it",
                    },
                )
                return
            # Interactive single-shot: show the URL, then ask for the paste.
            if not redirect_url and as_json:
                emit(
                    ctx,
                    {
                        **enroll_core.flow_row(flow),
                        "started": False,
                        "hint": "pass --redirect-url <pasted URL> with --json, "
                        "or run later with --finish (the flow state was saved)",
                    },
                )
                return
            if not redirect_url:
                row = enroll_core.flow_row(flow)
                click.echo("")
                click.echo("Device enrollment — three steps, no password:")
                click.echo(f"  1. Open this URL in a browser:  {row['enrollment_url']}")
                click.echo("  2. Sign in to Amazon as you normally would (captcha / 2FA")
                click.echo("     are handled by Amazon's own pages). On success the")
                click.echo("     browser lands on a long …/ap/maplanding?... URL.")
                click.echo("  3. Paste that FULL page URL back at the prompt.")
                click.echo("")
                redirect_url = click.prompt("Paste the redirect URL")
        creds = _run(ctx, enroll_core.register_code(flow, redirect_url))
        credentials_file = enroll_core.save_credentials(
            enroll_core.credentials_path(config_dir), creds
        )
    except enroll_core.AlexaEnrollError as exc:
        _abort(str(exc))

    activation_row = _run(ctx, enroll_core.activate_credentials(creds, em, region, config_dir))
    if state_file.exists():
        state_file.unlink()  # PKCE verifier is single-use; keep nothing secret behind
    # persist the email + region into the profile for the next run
    cfg = dict(ctx.obj)
    cfg["email"] = em
    cfg["url"] = region
    project.save_config(cfg, ctx.obj.get("config_path"))
    summary = enroll_core.enrollment_summary(
        enroll_core.credentials_row(creds),
        activation_row,
        credentials_file,
    )
    emit(ctx, summary)
    if not summary.get("logged_in"):
        sys.exit(1)


@auth.command("status")
@click.pass_context
def auth_status(ctx):
    """Validate the saved cookie (test_loggedin)."""
    email = _require_email(ctx)
    ok = session_core.run_async(
        session_core.test_loggedin(
            email,
            url=ctx.obj.get("url", "amazon.co.uk"),
            config_dir=ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR),
            create_dir=not ctx.obj.get("read_in_place", False),
        )
    )
    emit(ctx, {"email": email, "logged_in": ok})
    if not ok:
        sys.exit(1)


@auth.command("whoami")
@click.pass_context
def auth_whoami(ctx):
    """Show the Amazon account the saved cookie belongs to."""
    login = _login(ctx)
    row = _run(ctx, session_core.account_info(login))
    emit(ctx, row)
    if not row.get("authenticated"):
        sys.exit(1)


@auth.command("ping")
@click.pass_context
def auth_ping(ctx):
    """Deep session health check (the app's own /api/ping call).

    `auth status` tests the cookie against Amazon's login pages; ping sends
    the authenticated API call the app itself uses, so it answers the
    question "does this session still buy live API traffic". Read-only.
    """
    login = _login(ctx)
    row = _run(ctx, session_core.session_ping(login))
    emit(ctx, row)
    if not row.get("ok"):
        sys.exit(1)


@auth.command("refresh")
@click.pass_context
def auth_refresh(ctx):
    """Renew the access token using the cookie's refresh token.

    alexapy stores a refresh token at login; when the access token expires
    this re-exchanges it (OAuth /auth/token) without touching the cookie.
    Exits non-zero when there is no refresh token or the exchange fails —
    the fix for both is a fresh `auth login`.
    """
    login = _login(ctx)
    row = _run(ctx, session_core.refresh_access_token(login))
    emit(ctx, {"email": ctx.obj.get("email"), **row})
    if not row.get("refreshed"):
        sys.exit(1)


@auth.command("logout")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def auth_logout(ctx, yes):
    """Delete the saved cookie file(s) for this account (destructive).

    Removes every cookie file alexapy maintains (the versioned JSON jar, the
    pickles and the legacy txt) and verifies they are gone. Pure filesystem —
    works even when the session is already unusable. Preview by default.

    \b
    Refused under --cookie-dir (read-in-place): that cookie belongs to another
    tool (e.g. Home Assistant) — let it manage its own session.
    """
    email = _require_email(ctx)
    if ctx.obj.get("read_in_place"):
        _abort(
            f"--cookie-dir ({ctx.obj.get('cookie_dir')}) reads a cookie owned "
            "by another app IN PLACE — deleting it would break their session. "
            "Point --cookie-dir at your own config dir instead, or let the "
            "cookie's owner rotate it."
        )
    config_dir = ctx.obj.get("cookie_dir", session_core.DEFAULT_CONFIG_DIR)
    if not yes:
        plan = session_core.logout_plan(config_dir, email)
        emit(
            ctx,
            {
                "dry_run": True,
                "email": email,
                "config_dir": str(config_dir),
                "would_remove": plan["present"],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    result = _run(ctx, _as_coro(session_core.logout_session, email, config_dir=config_dir))
    emit(ctx, result)
    if not result.get("verified"):
        sys.exit(1)


@auth.command("totp")
@click.option(
    "--otp-secret",
    required=True,
    help="Base32 authenticator secret (the same one passed to `auth login`)",
)
@click.pass_context
def auth_totp(ctx, otp_secret):
    """Show the current 2FA code for an authenticator secret.

    The code `auth login --password --otp-secret` will send, computable
    standalone for scripted/CI flows that need to display or log it. No
    session or network involved.
    """
    try:
        row = session_core.totp_row(otp_secret)
    except session_core.AlexaSessionError as exc:
        _abort(str(exc))
    emit(ctx, row)


# ──────────────────────────────────────────────────────── devices (appliances)


@cli.group()
def devices():
    """Smart-home appliances — list / prune / delete / rename / duplicates."""


def _resolve_one_or_abort(ctx, records, matches, what):
    """Return the single matched record, or abort.

    0 matches -> "no device matching"; >1 -> ambiguity abort listing the
    candidates so the user can disambiguate (a native + HA twin can share a
    name). ``records`` is unused but kept for signature symmetry.
    """
    if not matches:
        _abort(f"no device matching {what!r}")
    if len(matches) > 1:
        cands = endpoints_core.ambiguous_matches(matches)
        if ctx.obj.get("as_json"):
            click.echo(
                json.dumps(
                    {"error": "ambiguous", "target": what, "matches": cands},
                    indent=2,
                    default=str,
                    sort_keys=True,
                ),
                err=True,
            )
        else:
            click.echo(
                f"error: {what!r} matches {len(matches)} devices — "
                "disambiguate by applianceId or endpoint id:",
                err=True,
            )
            click.echo(render_table(cands), err=True)
        sys.exit(1)
    return matches[0]


@devices.command("list")
@click.option("--ha-only", is_flag=True, help="Only Home-Assistant-sourced appliances")
@click.option("--native-only", is_flag=True, help="Only native (non-HA) appliances")
@click.option(
    "--manufacturer", default=None, help="Filter by manufacturer (case-insensitive substring)"
)
@click.pass_context
def devices_list(ctx, ha_only, native_only, manufacturer):
    """List every smart-home device Alexa knows about.

    Shows the manufacturer and a native-vs-HA ``source`` marker. ``enabled`` is
    the endpoint's enablement state (a true online/reachability column is not
    exposed cleanly by the API, so it is omitted). Filter with --ha-only /
    --native-only / --manufacturer.
    """
    if ha_only and native_only:
        _abort("--ha-only and --native-only are mutually exclusive")
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    if ha_only:
        records = [r for r in records if r.get("ha_sourced")]
    rows = endpoints_core.device_rows(records, native_only=native_only, manufacturer=manufacturer)
    emit(ctx, rows)


def _emit_bulk_rename_preview(ctx, planned, mode):
    """Dry-run preview for a bulk rename plan (pattern or map)."""
    if ctx.obj.get("as_json"):
        emit(
            ctx,
            {
                "dry_run": True,
                "mode": mode,
                "count": len(planned),
                "renames": planned,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    if not planned:
        click.echo(f"no devices matched {mode} — nothing to rename")
        return
    click.echo(f"Dry-run: {len(planned)} rename(s) planned ({mode}).")
    click.echo(
        render_table([{"old": p["old"], "new": p["new"], "source": p["source"]} for p in planned])
    )
    warned = [p for p in planned if p.get("warning")]
    if warned:
        click.echo(
            "\nDACS warnings (Amazon may reject these non-speakable names; "
            "re-run with --speakable to auto-fix):"
        )
        for p in warned:
            click.echo(f"  - {p['warning']}")
    click.echo("\nRe-run with --yes to execute.")


@devices.command("rename")
@click.argument("target", required=False)
@click.argument("new_name", required=False)
@click.option(
    "--pattern",
    "pattern",
    default=None,
    help="Bulk rename via a sed-style s/REGEX/REPL/[ig] applied to "
    "EVERY device name (capture groups with \\1).",
)
@click.option(
    "--map",
    "map_file",
    default=None,
    type=click.Path(exists=True, dir_okay=False),
    help="Bulk rename from a file of 'current name => new name' "
    "(or 'endpointId => new name') lines; # comments allowed.",
)
@click.option(
    "--speakable",
    is_flag=True,
    default=False,
    help="Auto-transform each new name into a DACS-speakable form "
    "(hyphens->spaces, strip control chars).",
)
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually rename (guards live mutation)"
)
@click.pass_context
def devices_rename(ctx, target, new_name, pattern, map_file, speakable, yes):
    """Rename device(s). Single TARGET NEW_NAME, or bulk --pattern / --map.

    \b
    Single: TARGET resolves by applianceId -> endpoint id -> exact name ->
    normalized name (ambiguous match aborts and lists candidates).
    Bulk --pattern 's/REGEX/REPL/': applies the sed substitution to every
    device's current name; changed names form the rename set.
    Bulk --map <file>: 'current name => new name' lines.

    All modes are DRY-RUN by default (preview table); pass --yes to execute.
    Amazon's rename API rejects non-speakable names (e.g. hyphens) via DACS —
    --speakable auto-fixes them; otherwise non-speakable names are warned about.
    """
    if sum(bool(x) for x in (pattern, map_file)) > 1:
        _abort("--pattern and --map are mutually exclusive")
    if (pattern or map_file) and (target or new_name):
        _abort("bulk --pattern / --map take no TARGET / NEW_NAME arguments")

    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))

    # ── bulk: --pattern ──
    if pattern:
        try:
            planned = endpoints_core.plan_pattern_renames(records, pattern, speakable=speakable)
        except endpoints_core.PatternError as exc:
            _abort(str(exc))
        if not yes:
            _emit_bulk_rename_preview(ctx, planned, f"pattern {pattern!r}")
            return
        emit(ctx, _run(ctx, endpoints_core.apply_renames(login, planned)))
        return

    # ── bulk: --map ──
    if map_file:
        try:
            pairs = endpoints_core.parse_rename_map(Path(map_file).read_text())
        except ValueError as exc:
            _abort(str(exc))
        planned, problems = endpoints_core.plan_map_renames(records, pairs, speakable=speakable)
        if problems:
            if ctx.obj.get("as_json"):
                click.echo(
                    json.dumps(
                        {"error": "unresolved map entries", "problems": problems},
                        indent=2,
                        default=str,
                        sort_keys=True,
                    ),
                    err=True,
                )
            else:
                click.echo(
                    "error: these --map targets did not resolve to exactly one device:", err=True
                )
                click.echo(render_table(problems), err=True)
            sys.exit(1)
        if not yes:
            _emit_bulk_rename_preview(ctx, planned, "map")
            return
        emit(ctx, _run(ctx, endpoints_core.apply_renames(login, planned)))
        return

    # ── single ──
    if not target or not new_name:
        _abort("give TARGET NEW_NAME, or a bulk --pattern / --map")
    final_name = endpoints_core.speakable_name(new_name) if speakable else new_name
    matches = endpoints_core.resolve_target(records, target)
    rec = _resolve_one_or_abort(ctx, records, matches, target)
    eid = rec.get("endpointId")
    if not eid:
        _abort(f"resolved device for {target!r} has no endpoint id (cannot rename)")
    if not yes:
        out = {
            "dry_run": True,
            "would_rename": rec.get("name"),
            "to": final_name,
            "endpointId": eid,
            "applianceId": rec.get("applianceId"),
            "hint": "re-run with --yes to execute",
        }
        warn = endpoints_core.speakable_warning(final_name)
        if warn:
            out["warning"] = warn
        emit(ctx, out)
        return
    emit(ctx, _run(ctx, endpoints_core.rename_endpoint(login, eid, final_name)))


@devices.command("duplicates")
@click.pass_context
def devices_duplicates(ctx):
    """Detect devices exposed twice (native + HA twin, or any shared name).

    Lists each display name shared by more than one endpoint, flagging the
    classic native+HA twin. Nothing is deleted — it's for a human to decide
    which copy to drop (then `devices delete`).
    """
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    dups = endpoints_core.find_duplicates(records)
    if ctx.obj.get("as_json"):
        emit(ctx, dups)
        return
    if not dups:
        click.echo("no duplicate device names found")
        return
    for d in dups:
        tag = " [native+HA twin]" if d.get("native_plus_ha") else ""
        click.echo(f"\n{d['name']}  (x{d['count']}){tag}")
        click.echo(render_table(d["endpoints"]))


def _resolve_targets_or_abort(ctx, records, targets):
    """Resolve every positional target to exactly one record (abort otherwise)."""
    resolved = []
    for target in targets:
        matches = endpoints_core.resolve_target(records, target)
        resolved.append(_resolve_one_or_abort(ctx, records, matches, target))
    return resolved


def _select_records(ctx, records, targets, all_devices):
    """The record set a state/control command should act on, or abort."""
    if all_devices and targets:
        _abort("--all cannot be combined with explicit device targets")
    if all_devices:
        return list(records)
    if not targets:
        _abort("name at least one device, or pass --all")
    return _resolve_targets_or_abort(ctx, records, targets)


@devices.command("state")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_devices", is_flag=True, default=False, help="Read every device")
@click.pass_context
def devices_state(ctx, targets, all_devices):
    """Read live capability state (power/brightness/colour/temperature).

    TARGET is anything `devices list` shows — display name, applianceId or
    endpoint id — and may be repeated. Read-only, so no --yes.

    \b
    Devices Alexa could not reach come back under `errors` rather than silently
    missing, and devices with no phoenix entityId are reported as `skipped`.
    """
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    selected = _select_records(ctx, records, targets, all_devices)
    result = _run(ctx, smarthome_core.read_states(login, selected))
    if ctx.obj.get("as_json"):
        emit(ctx, result)
        return
    emit(ctx, result["states"])
    for err in result["errors"]:
        click.echo(f"error: {err.get('entityId')}: {err.get('code')}", err=True)
    for name in result["skipped"]:
        click.echo(f"warning: {name!r} has no phoenix entityId — state unavailable", err=True)


def _power_command(ctx, targets, all_devices, on, yes):
    """Shared dry-run/execute path for `devices on` / `devices off`."""
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    selected = _select_records(ctx, records, targets, all_devices)
    action = "turnOn" if on else "turnOff"
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "action": action,
                "count": len(selected),
                "devices": [r.get("name") for r in selected],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    results = []
    for rec in selected:
        entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, rec))
        results.append(
            {
                "name": rec.get("name"),
                **_run(ctx, smarthome_core.set_power(login, entity_id, on)),
            }
        )
    emit(ctx, results)


async def _as_coro(fn, *args, **kwargs):
    """Await-able wrapper so a pure validator can reuse ``_run``'s error mapping.

    ``entity_ref`` raises ``ValueError`` with the caller-facing message the CLI
    already knows how to print; routing it through ``_run`` keeps that in one
    place instead of duplicating the try/except at each call site.
    """
    return fn(*args, **kwargs)


@devices.command("on")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_devices", is_flag=True, default=False, help="Every device (careful)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_on(ctx, targets, all_devices, yes):
    """Turn device(s) on (plugs, switches, lights)."""
    _power_command(ctx, targets, all_devices, True, yes)


@devices.command("off")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_devices", is_flag=True, default=False, help="Every device (careful)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_off(ctx, targets, all_devices, yes):
    """Turn device(s) off (plugs, switches, lights)."""
    _power_command(ctx, targets, all_devices, False, yes)


@devices.command("light")
@click.argument("target")
@click.option("--on/--off", "power", default=None, help="Power the light on or off")
@click.option("--brightness", default=None, help="Brightness percentage, 0-100")
@click.option(
    "--color", default=None, help=f"Colour name ({', '.join(smarthome_core.COLOR_NAMES[:6])}…)"
)
@click.option(
    "--color-temp",
    "color_temperature",
    default=None,
    help=f"Colour temperature ({', '.join(smarthome_core.COLOR_TEMPERATURE_NAMES)})",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_light(ctx, target, power, brightness, color, color_temperature, yes):
    """Set a light's power / brightness / colour.

    \b
    Brightness-only or colour-only changes also send `turnOn` — that is what
    "set the brightness" means for a lamp that is off. --color and --color-temp
    are mutually exclusive (Alexa would apply both, last one winning).
    """
    # Validate before touching the network so a bad value fails fast and
    # identically in dry-run and executed mode.
    try:
        plan = smarthome_core.plan_light_change(
            power=power,
            brightness=brightness,
            color=color,
            color_temperature=color_temperature,
        )
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    rec = _resolve_one_or_abort(
        ctx, records, endpoints_core.resolve_target(records, target), target
    )
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": rec.get("name"),
                "actions": plan["actions"],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, rec))
    emit(
        ctx,
        {
            "name": rec.get("name"),
            **_run(
                ctx,
                smarthome_core.set_light_state(
                    login,
                    entity_id,
                    power=power,
                    brightness=brightness,
                    color=color,
                    color_temperature=color_temperature,
                ),
            ),
        },
    )


def _lock_command(ctx, targets, all_devices, lock, yes):
    """Shared dry-run/execute path for `devices lock` / `devices unlock`.

    A lock write's response answers nothing useful, so every executed write
    re-reads the device's `lockState` and reports `ok` from what Amazon holds —
    three-valued, like the kids/notifications verifies (`null` = the verify
    read answered nothing, never a quiet success).
    """
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    selected = _select_records(ctx, records, targets, all_devices)
    action = smarthome_core.lock_action(lock)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "action": action,
                "count": len(selected),
                "devices": [r.get("name") for r in selected],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    results = []
    for rec in selected:
        entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, rec))
        write = _run(ctx, smarthome_core.set_lock_state(login, entity_id, lock))
        verify = _run(
            ctx,
            smarthome_core.verify_lock_write(login, entity_id, lock, name=rec.get("name")),
        )
        results.append(
            {
                "name": rec.get("name"),
                "entityId": write["entityId"],
                "action": write["action"],
                "lockState": verify["lockState"],
                "ok": verify["ok"],
            }
        )
    emit(ctx, results)


@devices.command("lock")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_devices", is_flag=True, default=False, help="Every lock (careful)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_lock(ctx, targets, all_devices, yes):
    """Lock device(s) (Alexa.LockController: deadbolts, smart locks).

    \b
    TARGET is anything `devices state` addresses. Preview by default; --yes
    executes and then re-reads the state: `ok` is True/False from what Amazon
    holds, `null` when the verify read answered nothing (never a quiet pass).
    """
    _lock_command(ctx, targets, all_devices, True, yes)


@devices.command("unlock")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_devices", is_flag=True, default=False, help="Every lock (careful)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_unlock(ctx, targets, all_devices, yes):
    """Unlock device(s) (Alexa.LockController: deadbolts, smart locks)."""
    _lock_command(ctx, targets, all_devices, False, yes)


@devices.command("temperature")
@click.argument("targets", nargs=-1)
@click.option(
    "--all", "all_devices", is_flag=True, default=False, help="Every thermostat (careful)"
)
@click.option("--setpoint", default=None, help="Target temperature, e.g. 21")
@click.option("--adjust", default=None, help="Nudge the setpoint by N degrees, e.g. -1")
@click.option(
    "--scale",
    default="celsius",
    show_default=True,
    help="Scale for --setpoint/--adjust: celsius or fahrenheit",
)
@click.option(
    "--mode",
    default=None,
    help=f"Thermostat mode ({', '.join(smarthome_core.THERMOSTAT_MODES)})",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def devices_temperature(ctx, targets, all_devices, setpoint, adjust, mode, scale, yes):
    """Set a thermostat's target temperature / mode.

    \b
    TARGET is anything `devices state` addresses. `--setpoint` (absolute) and
    `--adjust` (relative) are mutually exclusive; `--mode` may ride along with
    either. Preview by default; --yes executes and then re-reads the state:
    `ok` is True/False from what Amazon holds, `null` when the verify read
    answered nothing (never a quiet pass).
    """
    # Validate before touching the network so a bad value fails fast and
    # identically in dry-run and executed mode.
    try:
        plan = smarthome_core.plan_thermostat_change(
            setpoint=setpoint, adjust=adjust, mode=mode, scale=scale
        )
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    selected = _select_records(ctx, records, targets, all_devices)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "actions": plan["actions"],
                "count": len(selected),
                "devices": [r.get("name") for r in selected],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    want_setpoint = _want_setpoint_value(plan)
    want_adjust = (
        float(plan["targetSetpointDelta"]["value"]) if plan["targetSetpointDelta"] else None
    )
    want_scale = smarthome_core.normalize_scale(scale)
    results = []
    for rec in selected:
        entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, rec))
        before = None
        if want_adjust is not None:
            # A relative write is verified against the pre-write setpoint —
            # read it before the PUT, and never let a failed read block the
            # write itself (the verify just reports ok: null).
            payload = _run(ctx, smarthome_core.fetch_states(login, entity_ids=[entity_id]))
            held = smarthome_core.thermostat_state(payload, entity_id)
            before = held["value"] if held else None
        _run(
            ctx,
            smarthome_core.set_thermostat_state(
                login,
                entity_id,
                setpoint=setpoint,
                adjust=adjust,
                mode=mode,
                scale=scale,
            ),
        )
        verify = _run(
            ctx,
            smarthome_core.verify_thermostat_write(
                login,
                entity_id,
                setpoint=want_setpoint,
                adjust=want_adjust,
                mode=plan["mode"],
                scale=want_scale,
                before=before,
                name=rec.get("name"),
            ),
        )
        held = verify.get("targetSetpoint")
        results.append(
            {
                "name": rec.get("name"),
                "entityId": verify["entityId"],
                "actions": plan["actions"],
                "targetSetpoint": (f"{held['value']:g} {held['scale']}" if held else None),
                "mode": verify.get("mode"),
                "ok": verify["ok"],
            }
        )
    emit(ctx, results)


def _want_setpoint_value(plan):
    """The absolute setpoint a verify should compare against (or None)."""
    return float(plan["targetSetpoint"]["value"]) if plan["targetSetpoint"] else None


@devices.command("prune")
@click.option(
    "--whitelist",
    "whitelist_file",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="File of allowed HA entity ids (one per line)",
)
@click.option(
    "--dry-run/--no-dry-run",
    default=True,
    help="Preview only (default). --no-dry-run + --yes to execute.",
)
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually DELETE (guards live mutation)"
)
@click.pass_context
def devices_prune(ctx, whitelist_file, dry_run, yes):
    """Delete HA-sourced appliances whose mapped entity isn't whitelisted.

    Non-HA appliances (Hue/Wemo/etc.) are never touched. Dry-run by default;
    pass --no-dry-run --yes to execute the deletes.
    """
    login = _login(ctx)
    whitelist = appliances_pure.load_whitelist(Path(whitelist_file).read_text())
    raw = _run(ctx, devices_core.fetch_appliances(login))
    plan = appliances_pure.plan_prune(raw, whitelist)

    execute = (not dry_run) and yes
    summary = {
        "dry_run": not execute,
        "whitelist_size": len(whitelist),
        "to_delete": len(plan["delete"]),
        "to_keep": len(plan["keep"]),
        "skipped_non_ha": len(plan["skipped"]),
    }
    if not execute:
        if ctx.obj.get("as_json"):
            emit(ctx, {**summary, "delete": plan["delete"]})
        else:
            emit(ctx, summary)
            if plan["delete"]:
                click.echo("\nWould delete:")
                click.echo(render_table(plan["delete"]))
                click.echo("\nRe-run with --no-dry-run --yes to execute.")
        return

    results = []
    for row in plan["delete"]:
        res = _run(ctx, devices_core.delete_appliance(login, row["applianceId"]))
        results.append(res)
    emit(ctx, {**summary, "results": results})


@devices.command("delete")
@click.argument("appliance_ids", nargs=-1)
@click.option(
    "--entity",
    "entity",
    default=None,
    help="Resolve the appliance to delete by HA entity id (ha.entity_id)",
)
@click.option(
    "--name", "name", default=None, help="Resolve the appliance to delete by Alexa display name"
)
@click.option(
    "--verify",
    is_flag=True,
    default=False,
    help="After deleting, re-discover + re-query and report which "
    "devices re-synced/re-appeared (native devices re-sync from "
    "their source bridge/skill).",
)
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually delete (guards live mutation)"
)
@click.pass_context
def devices_delete(ctx, appliance_ids, entity, name, verify, yes):
    """Delete appliances by applianceId, --entity <ha.id>, or --name "<display>".

    Positional applianceId(s) still work. --entity / --name resolve via the
    endpoints query to the applianceId; if a name matches more than one device
    (native + HA twin) the command aborts and lists the matches.

    \b
    Native (non-HA) devices re-sync from their cloud skill / bridge, so deleting
    them in Alexa alone may not stick — you'll be warned, and --verify will
    re-discover and report which re-appeared.
    """
    login = _login(ctx)
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    # index records by applianceId so we can attach native-source warnings.
    by_appliance = {r.get("applianceId"): r for r in records if r.get("applianceId")}
    targets = list(appliance_ids)
    if entity:
        matches = endpoints_core.resolve_by_entity(records, entity)
        rec = _resolve_one_or_abort(ctx, records, matches, entity)
        targets.append(rec.get("applianceId"))
    if name:
        matches = endpoints_core.resolve_by_name(records, name)
        rec = _resolve_one_or_abort(ctx, records, matches, name)
        targets.append(rec.get("applianceId"))
    targets = [t for t in targets if t]
    if not targets:
        _abort("nothing to delete — pass an applianceId, --entity, or --name")

    # native-source warnings (deleting native devices may not stick)
    warnings = []
    for aid in targets:
        rec = by_appliance.get(aid)
        if rec is not None:
            w = endpoints_core.native_delete_warning(rec)
            if w:
                warnings.append(w)
    if warnings and not ctx.obj.get("as_json"):
        for w in warnings:
            click.echo(f"warning: {w}", err=True)

    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_delete": targets,
                "native_warnings": warnings,
                "hint": "re-run with --yes to execute"
                + (" (--verify to re-check after)" if not verify else ""),
            },
        )
        return
    results = [_run(ctx, devices_core.delete_appliance(login, aid)) for aid in targets]
    if not verify:
        emit(ctx, results)
        return
    # build the "deleted" rows (applianceId + name) for the reappear diff
    deleted_rows = [
        {"applianceId": aid, "name": (by_appliance.get(aid) or {}).get("name")} for aid in targets
    ]
    verification = _run(ctx, devices_core.verify_deletes(login, deleted_rows))
    emit(ctx, {"results": results, "verify": verification, "native_warnings": warnings})


@devices.command("capabilities")
@click.pass_context
def devices_capabilities(ctx):
    """Per-appliance detail from alexapy's GraphQL smart-home query.

    The detail view behind `devices list`: applianceTypes, capability count,
    model, connectedVia and the HA entityId. Targeting (rename/delete/groups)
    still resolves through the canonical `endpoints` query — this is read-only
    enrichment, not a resolution source.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, endpoints_core.fetch_appliance_details(login)))


@cli.command("discover")
@click.option(
    "--yes",
    is_flag=True,
    default=False,
    help="Required to actually trigger discovery (guards live mutation)",
)
@click.pass_context
def discover_cmd(ctx, yes):
    """Trigger Alexa smart-home device discovery (POST /api/phoenix/discovery)."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {"dry_run": True, "would_trigger": "discovery", "hint": "re-run with --yes to execute"},
        )
        return
    emit(ctx, _run(ctx, devices_core.trigger_discovery(login)))


# ──────────────────────────────────────────────────────── scenes


@cli.group("scenes")
def scenes():
    """Smart-home scenes — the app's scene buttons (list / activate)."""


@scenes.command("list")
@click.pass_context
def scenes_list(ctx):
    """List the smart-home scenes on the account (scene appliances).

    Scenes are appliances whose `applianceTypes` carry the `SCENE` (or
    `SMARTPLAY`) marker. Read-only, so no --yes. A scene with `entityId: null`
    is inventoried but not activatable.
    """
    login = _login(ctx)
    records = _run(ctx, scenes_core.fetch_scenes(login))
    emit(ctx, scenes_core.scene_rows(records))


@scenes.command("activate")
@click.argument("targets", nargs=-1)
@click.option("--all", "all_scenes", is_flag=True, default=False, help="Every scene (careful)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def scenes_activate(ctx, targets, all_scenes, yes):
    """Tap one (or more) scene buttons — send Alexa.SceneController Activate.

    TARGET is what `scenes list` shows — display name, entityId, applianceId
    or endpoint id — and may be repeated. Preview by default; --yes executes
    and reports `ok` straight from the controlResponses code Alexa answers
    with (null when the response answers nothing — never a silent pass).
    """
    login = _login(ctx)
    scene_records = _run(ctx, scenes_core.fetch_scenes(login))
    if not scene_records:
        _abort("no scenes on this account (nothing with a SCENE/SMARTPLAY appliance type)")
    selected = _select_records(ctx, scene_records, targets, all_scenes)
    actions = ["Activate"]
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "actions": actions,
                "count": len(selected),
                "scenes": [r.get("name") for r in selected],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    results = []
    for rec in selected:
        entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, rec))
        results.append(
            _run(ctx, scenes_core.activate_scene(login, entity_id, name=rec.get("name")))
        )
    emit(ctx, results)


# ──────────────────────────────────────────────────────── guard


@cli.group()
def guard():
    """Alexa Guard — read / set the home's away-vs-home arm state."""


def _guard_or_abort(ctx, login):
    """The Guard panel record, or a clean abort when the account has none."""
    records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
    panel = smarthome_core.find_guard(records)
    if panel is None:
        _abort(
            "no Alexa Guard panel on this account — Guard is region-limited and "
            "must be set up in the Alexa app first"
        )
    return panel


@guard.command("status")
@click.pass_context
def guard_status(ctx):
    """Show whether Guard is armed away or standing down (read-only)."""
    login = _login(ctx)
    panel = _guard_or_abort(ctx, login)
    emit(
        ctx,
        _run(
            ctx,
            smarthome_core.fetch_guard_state(
                login, panel.get("applianceId"), name=panel.get("name")
            ),
        ),
    )


@guard.command("set")
@click.argument("state", type=click.Choice(["away", "home"]))
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def guard_set(ctx, state, yes):
    """Arm Guard (`away`) or stand it down (`home`).

    There is no separate "disarmed" state — `home` (ARMED_STAY) *is* how Guard
    is stood down.
    """
    login = _login(ctx)
    panel = _guard_or_abort(ctx, login)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "name": panel.get("name"),
                "would_set": smarthome_core.normalize_guard_state(state),
                "hint": "re-run with --yes to execute",
            },
        )
        return
    entity_id = _run(ctx, _as_coro(smarthome_core.entity_ref, panel))
    emit(
        ctx,
        _run(ctx, smarthome_core.set_guard_state(login, entity_id, state, name=panel.get("name"))),
    )


# ──────────────────────────────────────────────────────── echo devices


@cli.group("echos")
def echos():
    """Physical Echo devices — state reads + bluetooth connect/disconnect.

    These are the announce / speak / dnd / media / routine targets, distinct
    from the smart-home appliances under `devices`.
    """


@echos.command("list")
@click.pass_context
def echos_list(ctx):
    """List the Echo speakers on the account."""
    login = _login(ctx)
    raw = _run(ctx, devices_meta_core.fetch_devices(login))
    emit(ctx, devices_meta_core.device_rows(raw))


@echos.command("bluetooth")
@click.pass_context
def echos_bluetooth(ctx):
    """Show bluetooth devices paired to each Echo."""
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_bluetooth(login)))


@echos.command("pairings")
@click.argument("device", required=False)
@click.pass_context
def echos_pairings(ctx, device):
    """Show what is paired to ONE Echo (default: first online), with addresses.

    `echos bluetooth` covers the whole account; this is the per-speaker view
    whose `address` column is what `echos connect` targets.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, bluetooth_core.list_pairings(login, device)))


@echos.command("connect")
@click.argument("target")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_connect(ctx, target, device, yes):
    """Connect an already-paired bluetooth device (name or MAC) to an Echo.

    TARGET must already appear in `echos pairings` — the *initial* pairing
    handshake is Alexa-app/voice-only, so it cannot be done here.
    """
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "would_connect": target,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, bluetooth_core.connect(login, device, target)))


@echos.command("disconnect")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_disconnect(ctx, device, yes):
    """Disconnect EVERY bluetooth device from an Echo.

    Amazon's endpoint is all-or-nothing — there is no per-sink disconnect — so
    this drops every connected sink on the target Echo.
    """
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "would_disconnect": "all",
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, bluetooth_core.disconnect(login, device)))


@echos.command("wake-words")
@click.pass_context
def echos_wake_words(ctx):
    """Show the configured wake word for each Echo."""
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_wake_words(login)))


@echos.command("wake-word")
@click.argument("device", required=False)
@click.pass_context
def echos_wake_word(ctx, device):
    """Show ONE Echo's wake word (default: the first online device).

    Answers from the same feed as `wake-words` (alexapy caches the read), but
    targeted at a single speaker instead of the whole account.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_wake_word(login, device)))


@echos.command("wake-word-catalog")
@click.argument("device", required=False)
@click.pass_context
def echos_wake_word_catalog(ctx, device):
    """Show the wake words an Echo supports in its current locale.

    The words a `set-wake-word` write may take — Amazon's answer depends on
    the device model AND its locale, so the catalog is only knowable from a
    live read.  The whole roster by default (one catalog read per Echo); name
    a device (or serial) for its full word list, the configured word marked
    `current: true`.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_wake_word_catalog(login, device)))


@echos.command("set-wake-word")
@click.argument("device")
@click.argument("word")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_set_wake_word(ctx, device, word, yes):
    """Set the wake word on DEVICE to WORD (`--yes` to execute).

    WORD is matched case-insensitively against the words the device
    actually supports in its locale — see them with
    `echos wake-word-catalog DEVICE`.  The change is verified by re-read.
    """
    # Refuse a blank word before touching the network, identically with and
    # without --yes (the harness-wide rule); a word the device's locale does
    # not support is refused after the fresh catalog read, by the core.
    try:
        preview = devices_meta_core.normalize_wake_word(word)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device,
                "wakeWord": preview,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, devices_meta_core.set_wake_word(login, device, word)))


@echos.command("background")
@click.argument("url")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_background(ctx, url, device, yes):
    """Set an Echo Show's background to an https image URL.

    Only https is accepted: alexapy merely warns about plain http and posts it
    anyway, and Amazon answers with nothing on screen — so a non-https URL is
    refused here, before any session is touched.
    """
    problem = devices_meta_core.background_url_problem(url)
    if problem:
        _abort(problem)
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "would_set_background": url,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, devices_meta_core.set_background(login, device, url)))


@echos.command("dnd")
@click.pass_context
def echos_dnd(ctx):
    """Show the current Do-Not-Disturb state of each Echo (read-only)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_dnd_states(login)))


@echos.command("preferences")
@click.argument("device", required=False)
@click.pass_context
def echos_preferences(ctx, device):
    """Per-Echo preferences: timezone, locale, temperature/distance units.

    The timezone is the one `notifications reschedule`/`snooze` writes an
    alarm's local wall-clock fields in, so this is the read that explains an
    edit's `tz`.
    """
    login = _login(ctx)
    rows = _run(ctx, devices_meta_core.fetch_device_preferences(login))
    if device:
        wanted = device.strip().lower()
        rows = [
            r
            for r in rows
            if wanted in ((r.get("device") or "").lower(), (r.get("serial") or "").lower())
        ]
        if not rows:
            _abort(f"no device matching {device!r}")
    emit(ctx, rows)


@echos.command("wifi")
@click.argument("device", required=False)
@click.pass_context
def echos_wifi(ctx, device):
    """Show one Echo's wifi details (default: the first online device)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, devices_meta_core.fetch_wifi_details(login, device)))


@echos.command("notification-volume")
@click.argument("device", required=False)
@click.pass_context
def echos_notification_volume(ctx, device):
    """Show the "Alarms, Timers, and Notifications" volume per Echo.

    This is the volume alarms/timers/reminders play at — separate from the
    media volume `media volume` writes. The whole account by default; name a
    device (or serial) to see just its row.
    """
    login = _login(ctx)
    rows = _run(ctx, devices_meta_core.fetch_notification_states(login))
    if device:
        wanted = device.strip().lower()
        rows = [
            r
            for r in rows
            if wanted in ((r.get("device") or "").lower(), (r.get("serial") or "").lower())
        ]
        if not rows:
            _abort(f"no device matching {device!r}")
    emit(ctx, rows)


@echos.command("set-notification-volume")
@click.argument("target")
@click.argument("level", type=float)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_set_notification_volume(ctx, target, level, yes):
    """Set an Echo's "Alarms, Timers, and Notifications" volume (0-100).

    This is the volume alarms, timers and reminders play at, not the media
    volume (`media volume`). Amazon answers the write with nothing useful,
    so the executed write re-reads the device-notification state and reports
    `ok` from what Amazon holds.
    """
    # Validate before touching the network so a bad number fails fast and
    # identically in dry-run and executed mode.
    try:
        volume = devices_meta_core.normalize_notification_volume(level)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": target,
                "volume": volume,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, devices_meta_core.set_notification_volume(login, target, volume)))


@echos.command("equalizer")
@click.argument("device", required=False)
@click.pass_context
def echos_equalizer(ctx, device):
    """Show one Echo's bass / mid / treble (-6..+6), or the whole roster.

    The Sound-settings bands of the Alexa app: bass, mid and treble, each an
    integer from -6 to +6.  The whole roster by default — a device with no
    equalizer shows `None` bands rather than disappearing; name a device (or
    serial) for just its row.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, equalizer_core.fetch_equalizer(login, device)))


@echos.command("set-equalizer")
@click.argument("target")
@click.option("--bass", type=click.IntRange(-6, 6), required=True, help="Bass (-6..6)")
@click.option("--mid", type=click.IntRange(-6, 6), required=True, help="Mid (-6..6)")
@click.option("--treble", type=click.IntRange(-6, 6), required=True, help="Treble (-6..6)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_set_equalizer(ctx, target, bass, mid, treble, yes):
    """Set an Echo's bass / mid / treble (-6..+6). All three required.

    Amazon zeroes any band left out, so a partial write would silently
    flatten the others to 0 — all three are sent together.  Check what the
    device holds first with `echos equalizer <target>`.  Amazon answers the
    write with nothing useful, so the executed write re-reads the equalizer
    and reports `ok` from what Amazon holds.
    """
    # Validate before touching the network so a bad band fails fast and
    # identically in dry-run and executed mode (refuses bools/fractions; the
    # IntRange above already bounds the Click path).
    for band, value in (("bass", bass), ("mid", mid), ("treble", treble)):
        try:
            equalizer_core.normalize_band(value, band)
        except ValueError as exc:
            _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": target,
                "bass": bass,
                "mid": mid,
                "treble": treble,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(
        ctx,
        _run(ctx, equalizer_core.set_equalizer_bands(login, target, bass, mid, treble)),
    )


# ──────────────────────────────────────────────────── notification sounds


@echos.command("sounds")
@click.argument("device", required=False)
@click.option(
    "--type",
    "alert_type",
    type=click.Choice(["alarm", "timer"]),
    default="alarm",
    show_default=True,
    help="Alarm or Timer sounds",
)
@click.pass_context
def echos_sounds(ctx, device, alert_type):
    """Show the alarm/timer sounds an Echo can play, and the current default.

    The "Alarms → sound" picker of the Alexa app.  The whole roster by
    default — one summary row per Echo (a device Amazon cannot answer for
    shows `None` rather than disappearing); name a device (or serial) for its
    full catalog, the current default marked `default: true`.
    """
    login = _login(ctx)
    emit(ctx, _run(ctx, sounds_core.fetch_sounds(login, device, alert_type)))


@echos.command("set-default-sound")
@click.argument("device")
@click.argument("sound")
@click.option(
    "--type",
    "alert_type",
    type=click.Choice(["alarm", "timer"]),
    default="alarm",
    show_default=True,
    help="Alarm or Timer sounds",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def echos_set_default_sound(ctx, device, sound, alert_type, yes):
    """Set the default alarm/timer sound on DEVICE to SOUND (id or name).

    `--type` picks between the alarm and timer catalogs (alarm is the
    default).  SOUND is matched by sound id first, then by display name —
    see the ids with `echos sounds DEVICE`.  Amazon answers the write with
    nothing useful, so the executed write re-reads the default-sound record
    and reports `ok` from what Amazon holds.
    """
    # Refuse a blank sound before touching the network, identically with and
    # without --yes (the harness-wide rule); a name that matches nothing in
    # the catalog is refused after the catalog read, by the core.
    if not (sound or "").strip():
        _abort("a sound is required — see `echos sounds <device>` for the catalog")
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device,
                "sound": sound,
                "type": alert_type,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, sounds_core.set_default_sound(login, device, sound, alert_type)))


# ──────────────────────────────────────────────────────── amazon kids


@cli.group("kids")
def kids():
    """Amazon Kids (child mode) — household profiles + per-Echo assignment.

    Turning Amazon Kids ON changes what a speaker will do (kid-safe content,
    restricted purchasing/calling), so `enable`/`disable` name their target
    Echo explicitly rather than defaulting to the first online one.
    """


@kids.command("profiles")
@click.pass_context
def kids_profiles(ctx):
    """List the child profiles in the Amazon household."""
    login = _login(ctx)
    emit(ctx, _run(ctx, kids_core.fetch_profiles(login)))


@kids.command("status")
@click.argument("device", required=False)
@click.pass_context
def kids_status(ctx, device):
    """Show Amazon Kids state per Echo (default: every Echo).

    `kids` is blank when Amazon Kids state could not be read for that speaker —
    that is not the same answer as "off".
    """
    login = _login(ctx)
    if device:
        emit(ctx, _run(ctx, kids_core.device_status(login, device)))
        return
    emit(ctx, _run(ctx, kids_core.status_all(login)))


@kids.command("enable")
@click.argument("device")
@click.option("--child", required=True, help="Child profile name or directedId")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def kids_enable(ctx, device, child, yes):
    """Turn Amazon Kids ON for DEVICE by assigning it to a child profile.

    The assign is verified by re-reading the device's state afterwards — Amazon
    reports nothing on the write itself, so `ok` reflects the state actually
    held rather than "the request did not raise".
    """
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device,
                "would_enable_kids_for": child,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, kids_core.enable(login, device, child)))


@kids.command("disable")
@click.argument("device")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def kids_disable(ctx, device, yes):
    """Turn Amazon Kids OFF for DEVICE (unassign it from any child profile)."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device,
                "would_disable_kids": True,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, kids_core.disable(login, device)))


# ──────────────────────────────────────────────────────── groups


@cli.group()
def groups():
    """Smart-home device-groups / rooms — list / create / add / remove / set / delete."""


def _resolve_group_members(ctx, login, entities, endpoints, devices=()):
    """Resolve --entity + --endpoint + --device to endpoint ids; abort on errors.

    --device resolves a device by Alexa **display name** (normalized) to its
    endpoint id — this is how native / non-HA devices (e.g. Tasmota-Wemo plugs)
    that have no HA entity are targeted. A name matching more than one device
    aborts and lists the matches.
    """
    ent_map = {}
    if entities:
        ent_map = _run(ctx, groups_core.fetch_endpoint_map(login))
    member_ids, unresolved = groups_core.resolve_members(list(entities), list(endpoints), ent_map)
    if unresolved:
        _abort(
            "could not resolve these entities to Alexa endpoints "
            f"(not exposed to Alexa?): {', '.join(unresolved)}"
        )
    if devices:
        records = _run(ctx, endpoints_core.fetch_endpoint_records(login))
        for name in devices:
            matches = endpoints_core.resolve_by_name(records, name)
            rec = _resolve_one_or_abort(ctx, records, matches, name)
            eid = rec.get("endpointId")
            if eid and eid not in member_ids:
                member_ids.append(eid)
    return member_ids


def _resolve_child_groups(ctx, login, child_groups):
    """Resolve --child-group names/ids to group ids; abort on any unresolved."""
    if not child_groups:
        return []
    raw = _run(ctx, groups_core.fetch_groups(login))
    child_ids, unresolved = groups_core.resolve_child_groups(raw, list(child_groups))
    if unresolved:
        _abort("could not resolve these child groups (no such group?): " + ", ".join(unresolved))
    return child_ids


def _find_group_or_abort(ctx, login, name_or_id):
    """Fetch groups and resolve a name/id to a raw group record, or abort."""
    raw = _run(ctx, groups_core.fetch_groups(login))
    g = groups_core.find_group(raw, name_or_id)
    if not g:
        _abort(f"no group matching {name_or_id!r}")
    return g


@groups.command("list")
@click.pass_context
def groups_list(ctx):
    """List Alexa smart-home device-groups (name, id, member count/names)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, groups_core.list_groups(login)))


@groups.command("create")
@click.argument("name")
@click.option(
    "--entity", "entities", multiple=True, help="HA entity id to add as a member (repeatable)"
)
@click.option(
    "--endpoint",
    "endpoints",
    multiple=True,
    help="Alexa endpoint id (amzn1.alexa.endpoint.*) to add (repeatable)",
)
@click.option(
    "--child-group",
    "child_groups",
    multiple=True,
    help="Nest another group (by name or id) as a child — the rollup "
    "pattern, e.g. 'Downstairs' of room groups (repeatable)",
)
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually create (guards live mutation)"
)
@click.pass_context
def groups_create(ctx, name, entities, endpoints, child_groups, yes):
    """Create a device-group with members and/or child groups (dry-run unless --yes)."""
    login = _login(ctx)
    member_ids = _resolve_group_members(ctx, login, entities, endpoints)
    child_ids = _resolve_child_groups(ctx, login, child_groups)
    if not member_ids and not child_ids:
        _abort("no members given — pass at least one --entity / --endpoint / --child-group")
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_create": name,
                "memberDeviceIds": member_ids,
                "childDeviceGroupIds": child_ids,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, groups_core.create_group(login, name, member_ids, child_ids)))


def _groups_member_update(
    ctx, group, entities, endpoints, operation, yes, devices=(), child_groups=()
):
    """Shared add/remove/set body: resolve members + child groups + updateDeviceGroup."""
    login = _login(ctx)
    g = _find_group_or_abort(ctx, login, group)
    gid = g.get("id")
    member_ids = _resolve_group_members(ctx, login, entities, endpoints, devices)
    child_ids = _resolve_child_groups(ctx, login, child_groups)
    if not member_ids and not child_ids:
        _abort(
            "nothing to change — pass at least one --entity / --endpoint / --device / --child-group"
        )
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "group": group,
                "deviceGroupId": gid,
                "operation": operation,
                "memberDeviceIds": member_ids,
                "childDeviceGroupIds": child_ids,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    result = _run(ctx, groups_core.update_group(login, gid, member_ids, operation, child_ids))
    emit(ctx, result)
    if not result.get("verified", True):
        _abort(f"group update not fully applied (re-read shows): {result.get('unapplied')}")


@groups.command("add")
@click.argument("group")
@click.option("--entity", "entities", multiple=True, help="HA entity id (repeatable)")
@click.option("--endpoint", "endpoints", multiple=True, help="Alexa endpoint id (repeatable)")
@click.option(
    "--device",
    "devices_",
    multiple=True,
    help="Alexa display name — targets native/non-HA devices (repeatable)",
)
@click.option(
    "--child-group",
    "child_groups",
    multiple=True,
    help="Nest another group (by name or id) as a child (repeatable)",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def groups_add(ctx, group, entities, endpoints, devices_, child_groups, yes):
    """Add members and/or child groups to a group (by name or id)."""
    _groups_member_update(ctx, group, entities, endpoints, "ADD", yes, devices_, child_groups)


@groups.command("remove")
@click.argument("group")
@click.option("--entity", "entities", multiple=True, help="HA entity id (repeatable)")
@click.option("--endpoint", "endpoints", multiple=True, help="Alexa endpoint id (repeatable)")
@click.option(
    "--device",
    "devices_",
    multiple=True,
    help="Alexa display name — targets native/non-HA devices (repeatable)",
)
@click.option(
    "--child-group",
    "child_groups",
    multiple=True,
    help="Remove a nested child group (by name or id) (repeatable)",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def groups_remove(ctx, group, entities, endpoints, devices_, child_groups, yes):
    """Remove members and/or child groups from a group (by name or id)."""
    _groups_member_update(ctx, group, entities, endpoints, "REMOVE", yes, devices_, child_groups)


@groups.command("set")
@click.argument("group")
@click.option("--entity", "entities", multiple=True, help="HA entity id (repeatable)")
@click.option("--endpoint", "endpoints", multiple=True, help="Alexa endpoint id (repeatable)")
@click.option(
    "--device",
    "devices_",
    multiple=True,
    help="Alexa display name — targets native/non-HA devices (repeatable)",
)
@click.option(
    "--child-group",
    "child_groups",
    multiple=True,
    help="Replace the child-group set with these (by name or id) (repeatable)",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def groups_set(ctx, group, entities, endpoints, devices_, child_groups, yes):
    """Replace a group's entire member (and child-group) set (by name or id)."""
    _groups_member_update(ctx, group, entities, endpoints, "REPLACE", yes, devices_, child_groups)


@groups.command("delete")
@click.argument("group")
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually delete (guards live mutation)"
)
@click.pass_context
def groups_delete(ctx, group, yes):
    """Delete a device-group (by name or id; dry-run unless --yes)."""
    login = _login(ctx)
    g = _find_group_or_abort(ctx, login, group)
    gid = g.get("id")
    name = ((g.get("friendlyName") or {}).get("value") or {}).get("text")
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_delete": name or group,
                "deviceGroupId": gid,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, groups_core.delete_group(login, gid)))


# ──────────────────────────────────────────────────────── multiroom (whole-home audio)


@cli.group()
def multiroom():
    """Whole-home audio — multiroom music speaker groups (list / create / delete).

    The "Speaker Groups" screen of the Alexa app: cluster 2-10 Echo speakers
    into one group that plays music together, or delete one.  Distinct from
    `groups` (the smart-home device groups / rooms surface — a music group
    RIDES under one of those, via its `space`).
    """


@multiroom.command("groups")
@click.pass_context
def multiroom_groups(ctx):
    """List the multiroom music groups on the account (stereo pairs excluded)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, multiroom_core.fetch_groups(login)))


@multiroom.command("devices")
@click.option("--premise", default=None, help="Premises id (multi-premises accounts)")
@click.pass_context
def multiroom_devices(ctx, premise):
    """List the WHA-capable Echo speakers that can join a music group."""
    login = _login(ctx)
    emit(ctx, _run(ctx, multiroom_core.fetch_devices(login, premise_id=premise)))


@multiroom.command("spaces")
@click.pass_context
def multiroom_spaces(ctx):
    """List the device-group spaces a new music group can ride under."""
    login = _login(ctx)
    emit(ctx, _run(ctx, multiroom_core.fetch_spaces(login)))


@multiroom.command("create")
@click.argument("name")
@click.option(
    "--member",
    "members",
    multiple=True,
    required=True,
    help="Speaker name or serial (repeat: --member A --member B)",
)
@click.option("--space", required=True, help="Device-group space id/name (`multiroom spaces`)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def multiroom_create(ctx, name, members, space, yes):
    """Create a music group NAME out of 2-10 --member speakers, under --space.

    Nothing is sent unless --yes: the dry-run pins the exact members and
    space verbatim.  The executed run resolves members against a fresh
    `multiroom devices` read and the space against a fresh `multiroom spaces`
    read, reports `created` from alexapy's own post-create re-read and `ok`
    True only when the new group was actually identified on it.
    """
    # Everything that needs no network is refused locally, identically with
    # and without --yes (blank name/member/space, 2..10 members).
    try:
        plan = multiroom_core.create_plan(name, list(members), space)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                **plan,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(
        ctx,
        _run(
            ctx,
            multiroom_core.create_multiroom_group(
                login, plan["name"], plan["members"], plan["space"]
            ),
        ),
    )


@multiroom.command("delete")
@click.argument("group")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def multiroom_delete(ctx, group, yes):
    """Delete a multiroom music group (id or name; dry-run unless --yes).

    alexapy's delete carries the whole group record (as the app's Lemur API
    expects) and verifies by re-read — `ok` is true only when the group is
    gone.  Stereo pairs and home-theater clusters are not music groups and
    cannot be deleted here (Amazon excludes them from the read).
    """
    if not (group or "").strip():
        _abort("a group is required — `multiroom groups` lists them")
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "group": group,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, multiroom_core.delete_multiroom_group(login, group)))


# ──────────────────────────────────────────────────────── routines


@cli.group()
def routines():
    """Alexa routines (behaviors) — list / run."""


@routines.command("list")
@click.pass_context
def routines_list(ctx):
    login = _login(ctx)
    emit(ctx, _run(ctx, routines_core.list_routines(login)))


@routines.command("run")
@click.argument("name_or_id")
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually trigger (guards live mutation)"
)
@click.pass_context
def routines_run(ctx, name_or_id, yes):
    """Trigger a routine by name or id (via behaviors/preview)."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx, {"dry_run": True, "would_run": name_or_id, "hint": "re-run with --yes to execute"}
        )
        return
    try:
        emit(ctx, _run(ctx, routines_core.run_routine(login, name_or_id)))
    except ValueError as exc:
        _abort(str(exc))


# ──────────────────────────────────────────────────────── notifications


@cli.group()
def notifications():
    """Alarms / timers / reminders — list / show / add / edit / delete.

    An edit (pause / resume / reschedule / snooze / repeat) is a whole-record
    PUT that is planned first: the dry-run prints the exact `field: from -> to`
    diff, and `--yes` applies that same plan and then RE-READS to report what
    Amazon actually holds (the PUT itself cannot distinguish accepted from
    rejected).
    """


@notifications.command("list")
@click.pass_context
def notifications_list(ctx):
    login = _login(ctx)
    emit(ctx, _run(ctx, notifications_core.list_notifications(login)))


_REPEAT_OPTIONS = ["daily", "weekdays", "weekends", "weekly"]


def _check_repeat_args(pattern, days) -> None:
    """Validate --repeat/--days locally, BEFORE any login or network call."""
    try:
        rule = notifications_core.normalize_recurrence(pattern)
        codes = notifications_core.normalize_recurrence_days(days)
        if codes and rule != "WEEKLY":
            raise ValueError("--days only applies to --repeat weekly")
    except ValueError as exc:
        _abort(str(exc))


@notifications.command("add-reminder")
@click.argument("label")
@click.option("--device", required=True, help="Echo accountName or serial")
@click.option("--in", "in_seconds", type=float, default=None, help="Seconds from now")
@click.option("--at", "at_epoch_ms", type=int, default=None, help="Absolute epoch milliseconds")
@click.option(
    "--repeat",
    type=click.Choice(_REPEAT_OPTIONS, case_sensitive=False),
    default=None,
    help="Make it recurring: daily / weekdays / weekends / weekly",
)
@click.option(
    "--days",
    default=None,
    help="With --repeat weekly: the weekdays, e.g. 'Mon,Thu'",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_add_reminder(ctx, label, device, in_seconds, at_epoch_ms, repeat, days, yes):
    """Create a reminder on a device."""
    _check_repeat_args(repeat, days)
    login = _login(ctx)
    raw = _run(ctx, devices_meta_core.fetch_devices(login))
    d = devices_meta_core.find_device(raw, device)
    if not d:
        _abort(f"no device matching {device!r}")
    when = notifications_core._epoch_ms(in_seconds, at_epoch_ms)
    payload = notifications_core.build_reminder(
        label,
        d["serialNumber"],
        d["deviceType"],
        when,
        recurring_pattern=repeat,
        recurrence_days=days,
    )
    if not yes:
        emit(ctx, {"dry_run": True, "payload": payload, "hint": "re-run with --yes to execute"})
        return
    emit(ctx, _run(ctx, notifications_core.create_notification(login, payload)))


@notifications.command("add-alarm")
@click.option("--device", required=True)
@click.option("--in", "in_seconds", type=float, default=None)
@click.option("--at", "at_epoch_ms", type=int, default=None)
@click.option("--label", default="")
@click.option(
    "--repeat",
    type=click.Choice(_REPEAT_OPTIONS, case_sensitive=False),
    default=None,
    help="Make it recurring: daily / weekdays / weekends / weekly",
)
@click.option(
    "--days",
    default=None,
    help="With --repeat weekly: the weekdays, e.g. 'Mon,Thu'",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_add_alarm(ctx, device, in_seconds, at_epoch_ms, label, repeat, days, yes):
    """Create an alarm on a device."""
    _check_repeat_args(repeat, days)
    login = _login(ctx)
    raw = _run(ctx, devices_meta_core.fetch_devices(login))
    d = devices_meta_core.find_device(raw, device)
    if not d:
        _abort(f"no device matching {device!r}")
    when = notifications_core._epoch_ms(in_seconds, at_epoch_ms)
    payload = notifications_core.build_alarm(
        d["serialNumber"],
        d["deviceType"],
        when,
        label=label,
        recurring_pattern=repeat,
        recurrence_days=days,
    )
    if not yes:
        emit(ctx, {"dry_run": True, "payload": payload, "hint": "re-run with --yes to execute"})
        return
    emit(ctx, _run(ctx, notifications_core.create_notification(login, payload)))


@notifications.command("add-timer")
@click.option("--device", required=True)
@click.option(
    "--duration", "duration_seconds", type=float, required=True, help="Timer duration in seconds"
)
@click.option("--label", default="")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_add_timer(ctx, device, duration_seconds, label, yes):
    """Create a timer on a device."""
    login = _login(ctx)
    raw = _run(ctx, devices_meta_core.fetch_devices(login))
    d = devices_meta_core.find_device(raw, device)
    if not d:
        _abort(f"no device matching {device!r}")
    payload = notifications_core.build_timer(
        d["serialNumber"], d["deviceType"], int(duration_seconds * 1000), label=label
    )
    if not yes:
        emit(ctx, {"dry_run": True, "payload": payload, "hint": "re-run with --yes to execute"})
        return
    emit(ctx, _run(ctx, notifications_core.create_notification(login, payload)))


@notifications.command("show")
@click.argument("target")
@click.pass_context
def notifications_show(ctx, target):
    """Show one notification (by id or label) with its raw record."""
    login = _login(ctx)
    emit(ctx, _run(ctx, notifications_core.show_notification(login, target)))


def _notification_edit(ctx, target, yes, **change):
    """Plan an edit, print it as the dry-run, and apply it under --yes.

    The plan is built (and the target/type validated) BEFORE the write, so an
    unknown alarm or a timer-reschedule fails identically with and without
    ``--yes``.
    """
    login = _login(ctx)
    plan = _run(ctx, notifications_core.plan_update(login, target, **change))
    if not plan.get("change"):
        emit(ctx, {"id": plan.get("id"), "change": {}, "ok": True, "note": "already in that state"})
        return
    if not yes:
        preview = {k: v for k, v in plan.items() if k not in ("payload", "before")}
        preview["dry_run"] = True
        preview["hint"] = "re-run with --yes to execute"
        emit(ctx, preview)
        return
    emit(ctx, _run(ctx, notifications_core.apply_update(login, plan)))


@notifications.command("pause")
@click.argument("target")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_pause(ctx, target, yes):
    """Pause an alarm/reminder (status OFF) without deleting it."""
    _notification_edit(ctx, target, yes, status="off")


@notifications.command("resume")
@click.argument("target")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_resume(ctx, target, yes):
    """Re-enable a paused alarm/reminder (status ON)."""
    _notification_edit(ctx, target, yes, status="on")


@notifications.command("reschedule")
@click.argument("target")
@click.option("--in", "in_seconds", type=float, default=None, help="Seconds from now")
@click.option("--at", "at_epoch_ms", type=int, default=None, help="Absolute epoch milliseconds")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_reschedule(ctx, target, in_seconds, at_epoch_ms, yes):
    """Move an alarm/reminder to a new time (timers cannot be moved)."""
    if (in_seconds is None) == (at_epoch_ms is None):
        _abort("pass exactly one of --in <seconds> or --at <epoch-ms>")
    when = notifications_core._epoch_ms(in_seconds, at_epoch_ms)
    _notification_edit(ctx, target, yes, at_epoch_ms=when)


@notifications.command("snooze")
@click.argument("target")
@click.option(
    "--minutes",
    type=float,
    default=notifications_core.DEFAULT_SNOOZE_MINUTES,
    show_default=True,
    help="How far to push it out (Amazon's own snooze is 9 minutes)",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_snooze(ctx, target, minutes, yes):
    """Push an alarm/reminder further out (from its time, or from now)."""
    _notification_edit(ctx, target, yes, snooze_minutes=minutes)


@notifications.command("repeat")
@click.argument("target")
@click.argument(
    "pattern",
    type=click.Choice(["none", *_REPEAT_OPTIONS], case_sensitive=False),
)
@click.option("--days", default=None, help="With PATTERN weekly: the weekdays, e.g. 'Mon,Thu'")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_repeat(ctx, target, pattern, days, yes):
    """Set or clear a notification's recurrence (dry-run by default).

    PATTERN is daily / weekdays / weekends / weekly — or `none` to clear the
    rule. With `weekly`, `--days Mon,Thu` names the weekdays the alarm
    repeats on.
    """
    _check_repeat_args(pattern, days)
    _notification_edit(ctx, target, yes, recurring_pattern=pattern, recurrence_days=days)


@notifications.command("delete")
@click.argument("notification_id")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def notifications_delete(ctx, notification_id, yes):
    """Delete a notification by id."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_delete": notification_id,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, notifications_core.delete_notification(login, notification_id)))


# ──────────────────────────────────────────────────────── lists (shopping / to-do)


@cli.group()
def lists():
    """Alexa shopping & to-do lists (items AND whole lists).

    LIST is a list name (e.g. "Shopping", a custom list) or its id — resolve
    with `lists list`. Items are named or by id; every write is dry-run by
    default and verified by re-reading the list. Whole-list management:
    `lists create` / `show` / `set` (rename, archive) / `delete` — the app's
    list buttons; the item-level ones remain `add`/`check`/`uncheck`/`rename`/
    `remove`.
    """


@lists.command("list")
@click.pass_context
def lists_list(ctx):
    """List the lists on the account (shopping / to-do / custom)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, lists_core.list_lists(login)))


@lists.command("items")
@click.argument("list_ref")
@click.option(
    "--limit", type=int, default=lists_core.MAX_PAGE_LIMIT, help="Items per page (max 100)"
)
@click.option("--pages", type=int, default=1, help="Pages to follow via nextToken (default 1)")
@click.option("--status", default=None, help="Filter: 'active' or 'complete'")
@click.option("--contains", default=None, help="Only items whose name contains this text")
@click.pass_context
def lists_items(ctx, list_ref, limit, pages, status, contains):
    """Show the items in a list (by name or id), optionally filtered."""
    if status:
        try:
            lists_core.normalize_status_word(status)
        except ValueError as exc:
            _abort(str(exc))
    login = _login(ctx)
    emit(
        ctx,
        _run(
            ctx,
            lists_core.list_items(
                login, list_ref, limit=limit, pages=pages, status=status, contains=contains
            ),
        ),
    )


@lists.command("add")
@click.argument("list_ref")
@click.argument("text", nargs=-1, required=True)
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually add (guards live mutation)"
)
@click.pass_context
def lists_add(ctx, list_ref, text, yes):
    """Add items to a list (dry-run unless --yes; verified by re-read)."""
    login = _login(ctx)
    names = [t for t in text if t.strip()]
    if not names:
        _abort("nothing to add")
    rows = _run(ctx, lists_core.list_lists(login))
    lst = lists_core.find_list(rows, list_ref)
    if not lst:
        _abort(f"no Alexa list matching {list_ref!r}")
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "list": lst["name"],
                "listId": lst["id"],
                "would_add": names,
                "payload": lists_core.build_add_payload(names),
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, lists_core.add_to_list(login, list_ref, names)))


@lists.command("check")
@click.argument("list_ref")
@click.argument("item_ref")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_check(ctx, list_ref, item_ref, yes):
    """Mark a list item complete (by name or id; dry-run unless --yes)."""
    _lists_item_edit(ctx, list_ref, item_ref, yes, checked=True)


@lists.command("uncheck")
@click.argument("list_ref")
@click.argument("item_ref")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_uncheck(ctx, list_ref, item_ref, yes):
    """Un-mark a completed list item (by name or id; dry-run unless --yes)."""
    _lists_item_edit(ctx, list_ref, item_ref, yes, checked=False)


@lists.command("rename")
@click.argument("list_ref")
@click.argument("item_ref")
@click.argument("new_name")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_rename(ctx, list_ref, item_ref, new_name, yes):
    """Rename a list item (by name or id; dry-run unless --yes)."""
    _lists_item_edit(ctx, list_ref, item_ref, yes, new_name=new_name)


@lists.command("remove")
@click.argument("list_ref")
@click.argument("item_ref")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_remove(ctx, list_ref, item_ref, yes):
    """Delete a list item (by name or id; dry-run unless --yes)."""
    login = _login(ctx)
    preview = _lists_resolve_preview(ctx, login, list_ref, item_ref)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "list": preview["list"],
                "listId": preview["listId"],
                "item": preview["item"],
                "itemId": preview["itemId"],
                "version": preview["version"],
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, lists_core.remove_item(login, list_ref, item_ref)))


def _lists_resolve_preview(ctx, login, list_ref, item_ref):
    """Resolve list + item and return the fields a write preview shows.

    The version on the preview is the one a --yes re-run will send: edits are
    version-gated, so the dry-run pins exactly what the write would carry.
    """
    rows = _run(ctx, lists_core.list_lists(login))
    lst = lists_core.find_list(rows, list_ref)
    if not lst:
        _abort(f"no Alexa list matching {list_ref!r}")
    raw, _ = _run(ctx, lists_core.fetch_items_pageable(login, lst["id"]))
    resolved = lists_core.resolve_item(lists_core.item_rows({"itemInfoList": raw}), item_ref)
    if not resolved:
        _abort(f"no item matching {item_ref!r} in {lst['name']!r}")
    return {
        "list": lst["name"],
        "listId": lst["id"],
        "item": resolved["name"],
        "itemId": resolved["id"],
        "version": resolved["version"],
    }


def _lists_item_edit(ctx, list_ref, item_ref, yes, checked=None, new_name=None):
    """Shared check/uncheck/rename body: resolve, preview, execute."""
    login = _login(ctx)
    preview = _lists_resolve_preview(ctx, login, list_ref, item_ref)
    action = (
        "would_rename" if new_name is not None else ("would_check" if checked else "would_uncheck")
    )
    if not yes:
        change = (
            {"itemAttributesToUpdate": [{"type": "itemName", "value": new_name}]}
            if new_name is not None
            else {
                "itemAttributesToUpdate": [
                    {"type": "itemStatus", "value": "COMPLETE" if checked else "ACTIVE"}
                ]
            }
        )
        emit(
            ctx,
            {
                "dry_run": True,
                "list": preview["list"],
                "listId": preview["listId"],
                "item": preview["item"],
                "itemId": preview["itemId"],
                "version": preview["version"],
                action: new_name if new_name is not None else checked,
                "payload": change,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    if new_name is not None:
        emit(ctx, _run(ctx, lists_core.rename_item(login, list_ref, item_ref, new_name)))
    else:
        emit(ctx, _run(ctx, lists_core.set_checked(login, list_ref, item_ref, checked)))


# ── whole-list management (create / show / set / delete, 0.18.0) ────────────


def _lists_list_preview(ctx, login, list_ref):
    """Resolve a whole list + read its current write-gating version.

    The version on the preview is the one a --yes re-run will send: list
    edits are version-gated like the item edits, so the dry-run pins exactly
    what the write would carry.
    """
    rows = _run(ctx, lists_core.list_lists(login))
    lst = lists_core.find_list(rows, list_ref)
    if not lst:
        _abort(f"no Alexa list matching {list_ref!r}")
    version = lists_core.observed_version(_run(ctx, lists_core.fetch_list(login, lst["id"])))
    if version is None:
        _abort(f"the list {lst['name']!r} exposed no version to gate the write on")
    return {"list": lst["name"], "listId": lst["id"], "version": version}


@lists.command("show")
@click.argument("list_ref")
@click.pass_context
def lists_show(ctx, list_ref):
    """Show one list's detail (id, type, archived, version, item count)."""
    login = _login(ctx)
    emit(ctx, _run(ctx, lists_core.show_list(login, list_ref)))


@lists.command("create")
@click.argument("name")
@click.option(
    "--yes", is_flag=True, default=False, help="Required to actually create (guards live mutation)"
)
@click.pass_context
def lists_create(ctx, name, yes):
    """Create a custom list (dry-run unless --yes; verified by roster re-read)."""
    try:
        payload = lists_core.build_list_create_payload(name)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_create": payload["listName"],
                "payload": payload,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, lists_core.create_list(login, payload["listName"])))


@lists.command("set")
@click.argument("list_ref")
@click.option("--name", "new_name", default=None, help="Rename the list")
@click.option("--archive", "archive_", is_flag=True, default=False, help="Archive the list")
@click.option(
    "--unarchive", "unarchive_", is_flag=True, default=False, help="Restore an archived list"
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_set(ctx, list_ref, new_name, archive_, unarchive_, yes):
    """Rename and/or archive/restore a whole list (dry-run unless --yes)."""
    if archive_ and unarchive_:
        _abort("--archive and --unarchive are exclusive")
    archived = True if archive_ else (False if unarchive_ else None)
    try:
        payload = lists_core.build_list_attributes_update(new_name=new_name, archived=archived)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    preview = _lists_list_preview(ctx, login, list_ref)
    if not yes:
        change = {
            "list": preview["list"],
            "listId": preview["listId"],
            "version": preview["version"],
        }
        if new_name is not None:
            change["would_rename"] = new_name
        if archived is not None:
            change["would_archive"] = archived
        emit(
            ctx,
            {**change, "dry_run": True, "payload": payload, "hint": "re-run with --yes to execute"},
        )
        return
    emit(
        ctx, _run(ctx, lists_core.edit_list(login, list_ref, new_name=new_name, archived=archived))
    )


@lists.command("delete")
@click.argument("list_ref")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def lists_delete(ctx, list_ref, yes):
    """Delete a WHOLE list (items go with it; dry-run unless --yes)."""
    login = _login(ctx)
    preview = _lists_list_preview(ctx, login, list_ref)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                **preview,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, lists_core.delete_list(login, list_ref)))


# ──────────────────────────────────────────────────────── media


@cli.group()
def media():
    """Media transport + player state on physical Echo devices.

    DEVICE is an Echo accountName or serialNumber (see `echos list`). Omit it
    and the first online Echo is used, matching `announce`/`routines run`.
    """


def _media_action(ctx, device, action, yes):
    """Shared dry-run/execute path for the zero-argument transport verbs.

    Every transport verb is a mutation of what a speaker is doing, so it obeys
    the harness-wide rule: preview by default, act only on --yes.
    """
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "action": action,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.transport(login, device, action)))


@media.command("status")
@click.argument("device", required=False)
@click.pass_context
def media_status(ctx, device):
    """Show what an Echo is currently playing."""
    login = _login(ctx)
    emit(ctx, _run(ctx, media_core.player_status(login, device)))


@media.command("play")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_play(ctx, device, yes):
    """Resume playback."""
    _media_action(ctx, device, "play", yes)


@media.command("pause")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_pause(ctx, device, yes):
    """Pause playback."""
    _media_action(ctx, device, "pause", yes)


@media.command("next")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_next(ctx, device, yes):
    """Skip to the next track."""
    _media_action(ctx, device, "next", yes)


@media.command("previous")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_previous(ctx, device, yes):
    """Go back to the previous track."""
    _media_action(ctx, device, "previous", yes)


@media.command("forward")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_forward(ctx, device, yes):
    """Fast-forward the current track."""
    _media_action(ctx, device, "forward", yes)


@media.command("rewind")
@click.argument("device", required=False)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_rewind(ctx, device, yes):
    """Rewind the current track."""
    _media_action(ctx, device, "rewind", yes)


@media.command("stop")
@click.argument("device", required=False)
@click.option(
    "--all",
    "all_devices",
    is_flag=True,
    default=False,
    help="Stop playback on EVERY device instead of one",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_stop(ctx, device, all_devices, yes):
    """Stop playback on one Echo (or all of them with --all)."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": "all" if all_devices else (device or "first online"),
                "action": "stop",
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.stop(login, device, all_devices=all_devices)))


@media.command("volume")
@click.argument("device", required=False)
@click.option("--level", type=float, required=True, help="Volume percentage, 0-100")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_volume(ctx, device, level, yes):
    """Set an Echo's volume (0-100)."""
    # Validate before touching the network so a bad number fails fast and
    # identically in dry-run and executed mode.
    try:
        media_core.normalize_volume(level)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "volume": level,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.set_volume(login, device, level)))


@media.command("shuffle")
@click.argument("device", required=False)
@click.option(
    "--state", type=click.Choice(["on", "off"]), required=True, help="Turn shuffle on or off"
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_shuffle(ctx, device, state, yes):
    """Turn shuffle on or off."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "shuffle": state,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.set_shuffle(login, device, state == "on")))


@media.command("repeat")
@click.argument("device", required=False)
@click.option(
    "--state", type=click.Choice(["on", "off"]), required=True, help="Turn repeat on or off"
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_repeat(ctx, device, state, yes):
    """Turn repeat on or off."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "repeat": state,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.set_repeat(login, device, state == "on")))


@media.command("play-music")
@click.argument("search_phrase")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option(
    "--provider",
    default=media_core.DEFAULT_MUSIC_PROVIDER,
    help=(
        "Music provider id, e.g. "
        + ", ".join(media_core.KNOWN_MUSIC_PROVIDERS)
        + " (sent verbatim, so newer provider ids also work)"
    ),
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def media_play_music(ctx, search_phrase, device, provider, yes):
    """Play music matching SEARCH_PHRASE from a provider."""
    provider_id = media_core.normalize_provider(provider)
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device or "first online",
                "provider": provider_id,
                "search": search_phrase,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(ctx, _run(ctx, media_core.play_music(login, device, search_phrase, provider_id)))


# ──────────────────────────────────────────────────────── announce / dnd


@cli.command("announce")
@click.argument("text")
@click.option("--device", default=None, help="Echo accountName/serial (default: all devices)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def announce_cmd(ctx, text, device, yes):
    """Speak an announcement on all devices (or one named target)."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_announce": text,
                "device": device or "all",
                "hint": "re-run with --yes to execute",
            },
        )
        return
    try:
        emit(ctx, _run(ctx, control_core.announce(login, text, device)))
    except ValueError as exc:
        _abort(str(exc))


@cli.command("speak")
@click.argument("text")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def speak_cmd(ctx, text, device, yes):
    """Speak TEXT on one Echo via TTS — no announcement chime.

    `announce` fans out to every device and plays Alexa's announcement tone
    first; `speak` is the plain say-something path on a single speaker.
    """
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_speak": text,
                "device": device or "first online",
                "hint": "re-run with --yes to execute",
            },
        )
        return
    try:
        emit(ctx, _run(ctx, control_core.speak(login, text, device)))
    except ValueError as exc:
        _abort(str(exc))


@cli.command("push")
@click.argument("text")
@click.option(
    "--title",
    default=None,
    help=f"Notification title (default: {control_core.DEFAULT_PUSH_TITLE!r})",
)
@click.option("--device", default=None, help="Echo to attribute it to (default: first online)")
@click.option(
    "--dropin",
    is_flag=True,
    default=False,
    help="Send a drop-in notification (offers to drop in on the Echo) instead",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def push_cmd(ctx, text, title, device, dropin, yes):
    """Push TEXT to the Alexa app on your phone — silent in the house.

    `announce`/`speak` make a noise on the speakers; `push` does not, which
    makes it the safe channel for a script running at 3am. `--dropin` sends the
    drop-in variant, which offers to drop in on the resolved Echo.
    """
    try:
        message, heading = control_core.normalize_push(text, title)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_push": message,
                "title": heading,
                "kind": "dropin" if dropin else "mobilepush",
                "device": device or "first online",
                "hint": "re-run with --yes to execute",
            },
        )
        return
    emit(
        ctx,
        _run(ctx, control_core.push(login, message, title=heading, device=device, dropin=dropin)),
    )


@cli.command("dnd")
@click.argument("device")
@click.argument("state", type=click.Choice(["on", "off"]))
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def dnd_cmd(ctx, device, state, yes):
    """Toggle Do-Not-Disturb for a device."""
    login = _login(ctx)
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "device": device,
                "dnd": state,
                "hint": "re-run with --yes to execute",
            },
        )
        return
    try:
        emit(ctx, _run(ctx, control_core.set_dnd(login, device, state == "on")))
    except ValueError as exc:
        _abort(str(exc))


# ──────────────────────────────────────────────────────── run (behaviours)


@cli.group("run")
def run_group():
    """Make an Echo do anything you could *say* to it.

    `run command` sends literal text through Alexa's own parser, so it reaches
    every skill and device on the account — including ones this CLI has no
    typed command for. `run sequence`/`run sound`/`run skill` trigger the
    built-in behaviours, the soundbank and a skill by id.

    Alexa answers out loud; there is no response payload. Read back what
    happened with `activity history`.
    """


def _queue_delay_or_abort(queue_delay):
    """Validate --queue-delay before any network call (see `media volume`)."""
    try:
        return sequences_core.normalize_queue_delay(queue_delay)
    except ValueError as exc:
        _abort(str(exc))


def _run_behavior(ctx, coro_factory, preview, queue_delay, yes):
    """Shared dry-run/execute path for the four behaviour verbs.

    Each one makes a speaker do something, so it obeys the harness-wide rule:
    preview by default, act only on --yes. Values are normalised *before*
    `_login` so bad input fails identically with and without --yes.
    """
    delay = _queue_delay_or_abort(queue_delay)
    login = _login(ctx)
    if not yes:
        emit(ctx, {"dry_run": True, **preview, "hint": "re-run with --yes to execute"})
        return
    emit(ctx, _run(ctx, coro_factory(login, delay)))


@run_group.command("catalog")
@click.option(
    "--kind",
    type=click.Choice(["all", "sequences", "sounds"]),
    default="all",
    help="Show only sequences or only sounds",
)
@click.pass_context
def run_catalog(ctx, kind):
    """List the built-in sequences and sound aliases (no account needed)."""
    data = sequences_core.catalog(kind)
    if ctx.obj.get("as_json"):
        emit(ctx, data)
        return
    for title, rows in data.items():
        click.echo(f"{title}:")
        click.echo(render_table(rows))


@run_group.command("command")
@click.argument("text")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--queue-delay", default=None, help="Seconds to batch queued commands (default: 0)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def run_command_cmd(ctx, text, device, queue_delay, yes):
    """Run TEXT as if it had been spoken to Alexa.

    e.g. `run command "turn off the kitchen lights" --yes`
    """
    try:
        utterance = sequences_core.normalize_command_text(text)
    except ValueError as exc:
        _abort(str(exc))
    _run_behavior(
        ctx,
        lambda login, delay: sequences_core.run_command(login, device, utterance, delay),
        {"device": device or "first online", "command": utterance},
        queue_delay,
        yes,
    )


@run_group.command("sequence")
@click.argument("name")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--queue-delay", default=None, help="Seconds to batch queued commands")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def run_sequence_cmd(ctx, name, device, queue_delay, yes):
    """Run a built-in behaviour (weather, joke, good-night… — see `run catalog`)."""
    try:
        sequence = sequences_core.normalize_sequence(name)
    except ValueError as exc:
        _abort(str(exc))
    _run_behavior(
        ctx,
        lambda login, delay: sequences_core.run_sequence(login, device, sequence, delay),
        {"device": device or "first online", "sequence": sequence},
        queue_delay,
        yes,
    )


@run_group.command("sound")
@click.argument("sound")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--queue-delay", default=None, help="Seconds to batch queued commands")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def run_sound_cmd(ctx, sound, device, queue_delay, yes):
    """Play a soundbank sound (alias or raw id — see `run catalog --kind sounds`)."""
    try:
        sound_id = sequences_core.normalize_sound(sound)
    except ValueError as exc:
        _abort(str(exc))
    _run_behavior(
        ctx,
        lambda login, delay: sequences_core.play_sound(login, device, sound_id, delay),
        {"device": device or "first online", "sound": sound_id},
        queue_delay,
        yes,
    )


@run_group.command("skill")
@click.argument("skill_id")
@click.option("--device", default=None, help="Echo accountName/serial (default: first online)")
@click.option("--queue-delay", default=None, help="Seconds to batch queued commands (default: 0)")
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def run_skill_cmd(ctx, skill_id, device, queue_delay, yes):
    """Launch a skill by id (amzn1.ask.skill.<uuid>)."""
    try:
        skill = sequences_core.normalize_skill_id(skill_id)
    except ValueError as exc:
        _abort(str(exc))
    _run_behavior(
        ctx,
        lambda login, delay: sequences_core.run_skill(login, device, skill, delay),
        {"device": device or "first online", "skill": skill},
        queue_delay,
        yes,
    )


# ──────────────────────────────────────────────────────── activity


@cli.group("activity")
def activity():
    """Voice history — what was said to Alexa and what she said back."""


@activity.command("history")
@click.option(
    "--limit",
    default=None,
    help=f"Records to fetch (default {activity_core.DEFAULT_HISTORY_LIMIT})",
)
@click.option(
    "--hours",
    default=None,
    help=f"How far back to look (default {activity_core.DEFAULT_HISTORY_HOURS})",
)
@click.option("--device", default=None, help="Only turns heard by this Echo")
@click.option("--contains", default=None, help="Only turns whose text matches")
@click.option(
    "--include-noise",
    is_flag=True,
    default=False,
    help="Keep DEVICE_ARBITRATION rows (multi-Echo wake-word races)",
)
@click.pass_context
def activity_history(ctx, limit, hours, device, contains, include_noise):
    """Show recent voice turns (transcript + Alexa's reply)."""
    try:
        count = activity_core.normalize_limit(limit)
        span = hours if hours is not None else activity_core.DEFAULT_HISTORY_HOURS
        activity_core.history_window(span)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    emit(
        ctx,
        _run(
            ctx,
            activity_core.voice_history(
                login,
                limit=count,
                hours=span,
                device=device,
                contains=contains,
                include_noise=include_noise,
            ),
        ),
    )


@activity.command("records")
@click.option("--limit", default=None, help="Activities to fetch")
@click.option("--device", default=None, help="Only activities from an Echo with this name")
@click.option("--contains", default=None, help="Only activities whose text matches")
@click.pass_context
def activity_records(ctx, limit, device, contains):
    """Show the legacy activity feed (carries per-activity ids and status)."""
    try:
        count = activity_core.normalize_limit(limit)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    emit(
        ctx,
        _run(
            ctx,
            activity_core.activity_records(login, limit=count, device=device, contains=contains),
        ),
    )


@activity.command("last")
@click.option("--limit", default=None, help="How many records to search")
@click.pass_context
def activity_last(ctx, limit):
    """Show the last Echo that answered, and what it was asked."""
    try:
        count = activity_core.normalize_limit(limit)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    emit(ctx, _run(ctx, activity_core.last_command(login, limit=count)))


@activity.command("clear")
@click.option("--items", default=None, help="How many recent recordings to delete (default 50)")
@click.option("--device", default=None, help="Selective: only records from an Echo with this name")
@click.option("--contains", default=None, help="Selective: only records whose text matches")
@click.option(
    "--ids",
    default=None,
    help="Selective: explicit activity ids (comma-separated, from `activity records`)",
)
@click.option(
    "--limit",
    default=None,
    help=f"Records fetched to filter over (default {activity_core.DEFAULT_CLEAR_LIMIT})",
)
@click.option("--yes", is_flag=True, default=False, help="Required to execute")
@click.pass_context
def activity_clear(ctx, items, device, contains, ids, limit, yes):
    """Delete voice recordings — irreversible.

    Three modes, mutually exclusive. Default (or --items N): the N most
    recent, as a block. Filter-based clearing (--device / --contains): fetches
    the legacy feed and previews EXACTLY the matching records before anything
    is deleted. Explicit (--ids): delete only the ids you name.
    """
    # Validate BEFORE _login so bad input fails identically with and without --yes.
    filtered = device is not None or contains is not None
    ids_given = ids is not None
    selective = filtered or ids_given
    if selective and items is not None:
        _abort("--items is bulk-only; a selective clear uses --device/--contains/--ids")
    if ids_given and filtered:
        _abort(
            "--ids already names exact records — drop --device/--contains, "
            "or list candidates with `activity records`"
        )
    if limit is not None and not filtered:
        _abort("--limit only applies to a filter-based selective clear (--device/--contains)")
    if not selective:
        try:
            count = activity_core.normalize_limit(items, default=50)
        except ValueError as exc:
            _abort(str(exc))
        login = _login(ctx)
        if not yes:
            emit(
                ctx,
                {
                    "dry_run": True,
                    "would_delete": count,
                    "irreversible": True,
                    "hint": "re-run with --yes to execute",
                },
            )
            return
        emit(ctx, _run(ctx, activity_core.clear_history(login, items=count)))
        return
    # Selective: build ONE plan; the previewed selection is what --yes deletes.
    try:
        parsed_ids = activity_core.parse_ids(ids) if ids_given else None
    except ValueError as exc:
        _abort(str(exc))
    count = None
    if parsed_ids is None:
        try:
            count = activity_core.normalize_limit(limit, default=activity_core.DEFAULT_CLEAR_LIMIT)
        except ValueError as exc:
            _abort(str(exc))
    login = _login(ctx)
    if parsed_ids is not None:
        plan = activity_core.plan_clear([], ids=parsed_ids)
    else:
        rows = _run(ctx, activity_core.activity_records(login, limit=count))
        plan = activity_core.plan_clear(rows, device=device, contains=contains)
    if not plan["ids"]:
        emit(ctx, {"matching": 0, "deleted": 0, "hint": "nothing matched; nothing was deleted"})
        return
    if not yes:
        emit(
            ctx,
            {
                "dry_run": True,
                "would_delete": plan["ids"],
                "rows": plan["rows"],
                "irreversible": True,
                "hint": "irreversible — re-run with --yes to delete exactly these records",
            },
        )
        return
    emit(ctx, _run(ctx, activity_core.apply_clear(login, plan)))


# ──────────────────────────────────────────────────────── events (push)


@cli.group()
def events():
    """Amazon's push-event stream — status / listen.

    The one PUSH surface in the harness: after login, Amazon keeps a
    WebSocket open on the account's dp-gw gateway and pushes device events
    out to the app live. Every other surface here PULLs; this one arrives.
    `events listen` rides alexapy's own WebsocketEchoClient (the TWIG binary
    protocol is NOT re-implemented) and is read-only — there is nothing to
    `--yes`. It needs the account's device-signing key (mac_dms), so a login
    without it is refused up front with the fix.
    """


@events.command("status")
@click.pass_context
def events_status(ctx):
    """Report the push-event stream's readiness — no socket is ever opened."""
    login = _login(ctx)
    url = events_core.websocket_url(ctx.obj.get("url", "amazon.co.uk"))
    ready = events_core.mac_dms_ready(login)
    client = events_core.client_available()
    row: dict = {
        "websocket": url,
        "alexapy_client": client,
        "mac_dms": ready,
        "ready": bool(client and ready),
    }
    if row["ready"]:
        row["hint"] = "stream ready — `events listen` connects"
    elif not client:
        row["hint"] = (
            "stream unavailable — alexapy is missing/old; upgrade with `pip install -U alexapy`"
        )
    else:
        row["hint"] = (
            "stream not ready — the saved session has no device-signing key "
            "(mac_dms); re-authenticate (`auth login`, or re-import a fresh "
            "Home Assistant cookie)"
        )
    emit(ctx, row)


@events.command("listen")
@click.option(
    "--timeout",
    type=float,
    default=None,
    help=f"Seconds to stay connected (default {events_core.DEFAULT_LISTEN_TIMEOUT:g})",
)
@click.option(
    "--max-events",
    type=int,
    default=None,
    help="Stop after this many events arrive (else the timeout ends the listen)",
)
@click.option(
    "--service", default=None, help="Only events whose TWIG service matches (FABE / TUNE)"
)
@click.option(
    "--channel",
    default=None,
    help="Only events on this channel: handshake / events / heartbeat (or 0x362)",
)
@click.option("--contains", default=None, help="Only events whose rendered row contains this text")
@click.pass_context
def events_listen(ctx, timeout, max_events, service, channel, contains):
    """Watch the live push-event stream (read-only — no --yes needed).

    Connects, collects decoded events until --timeout elapses, --max-events
    is reached, or the peer closes the socket, then ALWAYS disconnects.
    Filters (--service/--channel/--contains) are applied client-side over
    what was collected; combine them freely.
    """
    # Validate BEFORE _login so bad input fails identically with and without --yes.
    try:
        timeout_val, cap = events_core.validate_listen_options(timeout, max_events)
    except ValueError as exc:
        _abort(str(exc))
    login = _login(ctx)
    summary = _run(ctx, events_core.listen_events(login, timeout=timeout_val, max_events=cap))
    if not (service or channel or contains):
        rows = summary["events"]
    else:
        rows = events_core.filter_events(
            summary["events"], service=service, channel=channel, contains=contains
        )
    body = {
        "connected": summary["connected"],
        "duration": summary["duration"],
        "collected": summary["count"],
        "shown": len(rows),
        "error": summary["error"],
    }
    if service or channel or contains:
        body["filters"] = {
            "service": service,
            "channel": channel,
            "contains": contains,
            "collected": summary["count"],
            "shown": len(rows),
        }
    if ctx.obj.get("as_json"):
        emit(ctx, {**body, "events": rows})
        return
    emit(ctx, body)
    if rows:
        emit(ctx, rows)


# ──────────────────────────────────────────────────────── REPL


@cli.command()
@click.pass_context
def repl(ctx):
    """Start an interactive shell."""
    try:
        from cli_anything.alexa.utils.repl_skin import ReplSkin
    except ImportError:
        click.echo("REPL requires prompt-toolkit. pip install prompt-toolkit", err=True)
        return
    skin = ReplSkin("alexa", version=__version__)
    skin.print_banner()
    pt_session = skin.create_prompt_session()
    while True:
        try:
            line = skin.get_input(pt_session)
        except (EOFError, KeyboardInterrupt):
            skin.print_goodbye()
            break
        line = (line or "").strip()
        if not line:
            continue
        if line in ("exit", "quit"):
            skin.print_goodbye()
            break
        if line == "help":
            skin.help({k: (v.help or "") for k, v in cli.commands.items()})
            continue
        argv = shlex.split(line)
        try:
            cli.main(args=argv, standalone_mode=False, prog_name="(alexa)", obj=ctx.obj)
        except SystemExit:
            pass
        except Exception as exc:  # noqa: BLE001
            skin.error(str(exc))


def main():
    cli(obj={})


if __name__ == "__main__":
    main()

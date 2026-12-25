"""Runtime configuration.

Everything comes from environment variables. Secrets that are not supplied are
generated once and kept in ``secrets.json`` with 0600 permissions: at
``OFFICESENTRY_SECRETS_FILE`` when it's set (the Docker setup keeps it in its own
volume, ``/keys``, so the data volume and its backups never hold the key that
decrypts them), else in the data folder. A ``secrets.json`` left in the data
folder moves to ``OFFICESENTRY_SECRETS_FILE`` on the next start.

Two secrets are deliberately separate:

* ``secret_key`` signs session cookies.
* ``encryption_keys`` (Fernet keys) encrypt credentials at rest. The first key
  encrypts; every key decrypts, so a new key can be prepended to rotate.

Both can be replaced with ``python -m officesentry rotate-keys --new``.

The worker has keys of its own as well, which the portal is never given (``tenant_keys.py``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn

from cryptography.fernet import Fernet

from . import plainfile

ENV_PREFIX = "OFFICESENTRY_"
SECRETS_FILE = "secrets.json"
SETUP_TOKEN_FILE = "setup-token"  # noqa: S105 (a file name, not a secret)
MFA_POLICIES = ("staff", "all", "off")
# Who can open the portal (reach.py): anyone, only your own network with the pages for client approvals let through,
# or only your own network.
INTERNET, APPROVALS, PRIVATE = "internet", "approvals", "private"
REACHES = (INTERNET, APPROVALS, PRIVATE)
DEFAULT_BASE_URL = "http://localhost:8000"
HOST_RE = re.compile(r"([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]")

log = logging.getLogger(__name__)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(ENV_PREFIX + name, default)


@dataclass
class Config:
    data_dir: Path
    secret_key: str
    encryption_keys: list[str]
    base_url: str = "http://localhost:8000"
    timezone: str = "UTC"
    collect_cron: str = "0 2 * * *"
    max_age_hours: float = 12
    keep_daily: int = 30
    keep_monthly: int = 12
    # Collector runs the worker executes at once, each for a different tenant.
    worker_concurrency: int = 4
    # The worker's nightly database backup (nightly_backup.py): when, as cron in ``timezone`` ("" is off), and
    # how many copies it keeps in <data dir>/backups.
    backup_cron: str = "30 3 * * *"
    backup_keep: int = 7
    secure_cookies: bool = True
    # Who must use two-step sign-in: "staff" (admins and analysts), "all", or "off".
    # Without OFFICESENTRY_REQUIRE_MFA, the database's own default applies (mfa_policy).
    require_mfa: str = "staff"
    require_mfa_explicit: bool = False
    # Reverse proxies in front of the portal whose X-Forwarded-* headers are trusted.
    trusted_proxies: int = 0
    # What the web server in front was told about who may connect, where the deployment says (the project's own
    # Caddyfile, deploy/public/): the addresses that may open the portal ("" is everyone) and the ones let through
    # to the MCP server alone, for AI assistants. Only read to explain why an assistant can't connect.
    portal_ips: str = ""
    assistant_ips: str = ""
    # Who can open the portal, as whoever set it up says: one of REACHES, or "" when they haven't said (reach.py).
    # It opens and closes nothing: it changes what clients are sent and what the portal says won't work.
    reach: str = ""
    session_idle_minutes: int = 120
    session_hours: int = 8
    # The public demo site (web/public_demo.py): every visitor is the read-only demo user. Only takes effect on a
    # database made by ``scripts/demo_data.py --public``. The link is where its banner sends people.
    public_demo: bool = False
    public_demo_link: str = ""
    testing: bool = False
    extra: dict = field(default_factory=dict)
    # Where secrets.json is kept, when not in the data folder (OFFICESENTRY_SECRETS_FILE).
    secrets_file: Path | None = None
    # The worker's own keys (tenant_keys.py), which open the certificate keys that sign in to clients: a file it
    # makes (OFFICESENTRY_TENANT_KEYS_FILE), or the keys themselves. Only ever set for the worker.
    tenant_keys_file: Path | None = None
    tenant_keys: list[str] = field(default_factory=list, repr=False)
    # The worker's key for signing backups (backup_signing.py), only where keys come from the environment:
    # otherwise it's in tenant_keys_file.
    is_worker: bool = False  # set by the worker as it starts, never from the environment
    backup_signing_keys: list[str] = field(default_factory=list, repr=False)
    # ...and for opening the cloud copies it encrypted (cloud_backups.py), the same way.
    backup_opening_keys: list[str] = field(default_factory=list, repr=False)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "officesentry.db"

    @property
    def secrets_path(self) -> Path:
        return self.secrets_file or self.data_dir / SECRETS_FILE

    def mfa_policy(self, conn=None) -> str:
        """The two-step policy in force: OFFICESENTRY_REQUIRE_MFA when it is set, else the install's
        default from the database ("all" for installs set up from 2026-10, see migration 0012),
        else "staff"."""
        if self.require_mfa_explicit or conn is None:
            return self.require_mfa
        row = conn.execute("SELECT value FROM settings WHERE key = 'require_mfa'").fetchone()
        return row[0] if row and row[0] in MFA_POLICIES else self.require_mfa

    def mfa_required(self, role: str, conn=None) -> bool:
        policy = self.mfa_policy(conn)
        if policy == "all":
            return True
        return policy == "staff" and role in ("admin", "analyst")


def tighten(path: Path) -> None:
    """Make a key file readable by its owner only (no-op where POSIX modes don't apply)."""
    if os.name == "nt" or not path.exists():
        return
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        log.warning("%s was readable by other users; setting it to 0600", path)
        os.chmod(path, 0o600)


def write_private(path: Path, text: str, exclusive: bool = False) -> None:
    """Write a file created as 0600 from the start. Non-exclusive writes replace it atomically."""
    if exclusive:
        plainfile.write_new(path, text)
    else:
        plainfile.replace(path, text)


def new_secrets() -> dict:
    return {
        "secret_key": secrets.token_urlsafe(48),
        "encryption_keys": [Fernet.generate_key().decode()],
    }


def _secrets_file() -> Path | None:
    return Path(path).resolve() if (path := _env("SECRETS_FILE").strip()) else None


def move_secrets(old: Path, new: Path) -> None:
    """Move a ``secrets.json`` left in the data folder to its own place (``OFFICESENTRY_SECRETS_FILE``).

    The copy is written and flushed before the old file goes, so a crash in between leaves two identical
    files, which the next start tidies. Two *different* files stop the start: only a person can tell which
    one decrypts the stored certificates.
    """
    if old == new or not old.exists():
        return
    try:
        kept = plainfile.read(old)  # never through a link: the portal could point one at the worker's own keys
        new.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            write_private(new, kept, exclusive=True)
        except FileExistsError:
            if new.read_text(encoding="utf-8") != kept:
                raise ValueError(
                    f"Configuration problem: there are two different key files, {old} and {new}. Office Sentry "
                    f"won't guess which one decrypts your data. Keep the right one at {new} and delete {old} "
                    '(DEPLOY.md, "Where the keys are").'
                ) from None
        old.unlink()
    except OSError as exc:
        raise ValueError(
            f"Configuration problem: couldn't move {old} to {new}: {exc.strerror or exc}. "
            f"The folder {new.parent} must be writable by the user Office Sentry runs as "
            "(in Docker, the officesentry-keys volume)."
        ) from exc
    log.warning("Moved the key file %s to %s, out of the data folder", old, new)


def _load_or_create_secrets(path: Path) -> dict:
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            write_private(path, json.dumps(new_secrets()), exclusive=True)
        except FileExistsError:
            tighten(path)
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(
            f"Configuration problem: couldn't create the key file {path}: {exc.strerror or exc}. "
            f"The folder {path.parent} must be writable by the user Office Sentry runs as "
            "(in Docker, the officesentry-keys volume)."
        ) from exc


# -- First-run setup token ------------------------------------------------------
# Until the first admin exists, /setup needs this token, so whoever happens to
# reach a fresh install first can't take it over. Every web worker shares the file.


def setup_token(data_dir: Path) -> str:
    path = data_dir / SETUP_TOKEN_FILE
    try:
        write_private(path, secrets.token_urlsafe(24), exclusive=True)
    except FileExistsError:
        tighten(path)
    return plainfile.read(path).strip()


def clear_setup_token(data_dir: Path) -> None:
    (data_dir / SETUP_TOKEN_FILE).unlink(missing_ok=True)


def _number(name: str, default: str, cast: type = int):
    """A number from the settings, or a message naming the setting that isn't one."""
    value = _env(name, default).strip()
    try:
        return cast(value)
    except ValueError:
        raise ValueError(f"Configuration problem: {ENV_PREFIX}{name} is {value!r}, which isn't a number") from None


def _base_url() -> str:
    """The address people open the portal on: ``OFFICESENTRY_BASE_URL``, else https on ``OFFICESENTRY_DOMAIN``
    (which Caddy gets its certificate for), so a new install types its domain once.

    An address typed without ``https://`` gets it: links in emails and the address Microsoft sends people back to
    never work without one."""
    if url := _env("BASE_URL").strip().rstrip("/"):
        return url if "://" in url else f"https://{url}"
    domain = _env("DOMAIN").strip().rstrip("/").removeprefix("https://")
    return f"https://{domain}" if HOST_RE.fullmatch(domain) else DEFAULT_BASE_URL


def cant_start(exc: ValueError) -> NoReturn:
    """Stop a program whose settings don't load with one plain message, which is then the last line of its log
    rather than the end of a traceback."""
    why = str(exc).removeprefix("Configuration problem: ").rstrip(".")
    sys.exit(f"Office Sentry can't start. {why}. Settings are in the .env file.")


def load_config(**overrides) -> Config:
    data_dir = Path(overrides.pop("data_dir", None) or _env("DATA_DIR", "data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(data_dir, 0o700)

    secret_key = _env("SECRET_KEY")
    keys = [k.strip() for k in _env("ENCRYPTION_KEYS").split(",") if k.strip()]
    secrets_file = Path(f).resolve() if (f := overrides.pop("secrets_file", None)) else _secrets_file()
    tenant_keys_file = Path(path).resolve() if (path := _env("TENANT_KEYS_FILE").strip()) else None
    if tenant_keys_file and tenant_keys_file == secrets_file:  # say, through a link in the folder the portal shares
        raise ValueError(f"Configuration problem: {secrets_file} can't also be the worker's own key file.")
    if not secret_key or not keys:
        if secrets_file:
            move_secrets(data_dir / SECRETS_FILE, secrets_file)
        stored = _load_or_create_secrets(secrets_file or data_dir / SECRETS_FILE)
        secret_key = secret_key or stored["secret_key"]
        keys = keys or stored["encryption_keys"]

    cfg = Config(
        data_dir=data_dir,
        secret_key=secret_key,
        encryption_keys=keys,
        base_url=_base_url(),
        timezone=_env("TIMEZONE", "UTC"),
        collect_cron=_collect_cron(),
        max_age_hours=_number("MAX_AGE_HOURS", "12", float),
        keep_daily=_number("KEEP_DAILY", "30"),
        keep_monthly=_number("KEEP_MONTHLY", "12"),
        worker_concurrency=_number("WORKER_CONCURRENCY", "4"),
        backup_cron=_backup_cron(),
        backup_keep=_number("BACKUP_KEEP", "7"),
        secure_cookies=_env("INSECURE_COOKIES", "") != "1",
        require_mfa=_env("REQUIRE_MFA", "staff").strip().lower(),
        require_mfa_explicit=bool(_env("REQUIRE_MFA").strip()) or "require_mfa" in overrides,
        trusted_proxies=_number("TRUSTED_PROXIES", "0"),
        portal_ips=" ".join(_env("PORTAL_IPS").split()),
        assistant_ips=" ".join(_env("ASSISTANT_IPS").split()),
        reach=_env("REACH").strip().lower(),
        session_idle_minutes=_number("SESSION_IDLE_MINUTES", "120"),
        session_hours=_number("SESSION_HOURS", "8"),
        public_demo=_env("PUBLIC_DEMO", "") == "1",
        public_demo_link=_env("PUBLIC_DEMO_LINK", "").strip(),
        secrets_file=secrets_file,
        tenant_keys_file=tenant_keys_file,
        tenant_keys=[k.strip() for k in _env("TENANT_KEYS").split(",") if k.strip()],
        backup_opening_keys=[k.strip() for k in _env("BACKUP_OPENING_KEY").split(",") if k.strip()],
        backup_signing_keys=[k.strip() for k in _env("BACKUP_SIGNING_KEY").split(",") if k.strip()],
    )
    if cfg.require_mfa not in MFA_POLICIES:
        raise ValueError(f"{ENV_PREFIX}REQUIRE_MFA must be one of {', '.join(MFA_POLICIES)}")
    if cfg.reach and cfg.reach not in REACHES:
        raise ValueError(f"Configuration problem: {ENV_PREFIX}REACH must be one of {', '.join(REACHES)}")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    _check(cfg)
    return cfg


def _collect_cron() -> str:
    if cron := _env("COLLECT_CRON").strip():
        return cron
    # OFFICESENTRY_NIGHTLY_HOUR is the older, simpler setting.
    return f"0 {_number('NIGHTLY_HOUR', '2')} * * *"


def _backup_cron() -> str:
    cron = _env("BACKUP_CRON", "30 3 * * *").strip()
    return "" if cron.lower() == "off" else cron


def _check(cfg: Config) -> None:
    """Fail at startup with a plain message rather than later in the worker."""
    from .schedule import cron_problem, timezone_problem

    problems = []
    if p := timezone_problem(cfg.timezone):
        problems.append(f"{ENV_PREFIX}TIMEZONE: {p}")
    if p := cron_problem(cfg.collect_cron):
        problems.append(f"{ENV_PREFIX}COLLECT_CRON: {p}")
    if cfg.max_age_hours < 0 or cfg.keep_daily < 1 or cfg.keep_monthly < 0:
        problems.append(f"{ENV_PREFIX}MAX_AGE_HOURS, KEEP_DAILY and KEEP_MONTHLY must be positive")
    if not 1 <= cfg.worker_concurrency <= 32:
        problems.append(f"{ENV_PREFIX}WORKER_CONCURRENCY must be between 1 and 32")
    if cfg.backup_cron and (p := cron_problem(cfg.backup_cron)):
        problems.append(f"{ENV_PREFIX}BACKUP_CRON: {p} (or off)")
    if cfg.backup_keep < 1:
        problems.append(f"{ENV_PREFIX}BACKUP_KEEP must be at least 1")
    # 0 here would sign everyone out on their next request, with nothing in the log to say why.
    if cfg.session_idle_minutes < 1 or cfg.session_hours < 1:
        problems.append(f"{ENV_PREFIX}SESSION_IDLE_MINUTES and {ENV_PREFIX}SESSION_HOURS must be at least 1")
    if cfg.trusted_proxies < 0:
        problems.append(f"{ENV_PREFIX}TRUSTED_PROXIES must be 0 or the number of proxies in front of the portal")
    if problems:
        raise ValueError("Configuration problem: " + "; ".join(problems))

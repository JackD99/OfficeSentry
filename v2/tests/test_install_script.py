"""deploy/install.sh, the one-command install, run for real by bash with a stand-in for Docker, GitHub and root."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

V2 = Path(__file__).resolve().parent.parent
SCRIPT = V2 / "deploy" / "install.sh"
DOMAIN = "sentry.northwind-it.co.uk"

pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="needs bash on Linux")

# Each stand-in writes down what it was asked.
FAKES = {
    "id": "echo ${FAKE_UID:-0}",
    "uname": '[ "$1" = -m ] && echo x86_64 || echo Linux',
    "ss": '[[ "$*" == *":${FAKE_BUSY:-none}" ]] && echo LISTEN; true',
    "getent": "true",
    "curl": """echo "curl $*" >> "$CALLS"
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift ;; https://*) url=$1 ;; esac; shift; done
case $url in
  */releases/latest) printf 'https://github.com/JackD99/OfficeSentry/releases/tag/v9.8.7' ;;
  */"${FAKE_MISSING:-none}") exit 22 ;;
  */env.example) cp "$V2/.env.example" "$out" ;;
  *) cp "$V2/${url##*/}" "$out" ;;
esac""",
    "docker": """echo "docker $*" >> "$CALLS"
case "$*" in
  "ps -a "*) printf '%s' "${FAKE_ELSEWHERE:-}" ;;
  "volume inspect "*) [ -n "${FAKE_DATA:-}" ] ;;
  "compose up "*) [ -z "${FAKE_BROKEN:-}" ] ;;
  "compose logs "*) echo "No admin account yet. To create one, open https://x/setup?token=SECRET" ;;
  *setup-link*) echo "https://x/setup?token=SECRET" ;;
esac""",
}


@pytest.fixture
def install(tmp_path):
    fakes = tmp_path / "bin"
    fakes.mkdir()
    for name, body in FAKES.items():
        (fakes / name).write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        (fakes / name).chmod(0o755)
    calls = tmp_path / "calls"

    def run(*args, **fake):
        calls.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{fakes}:{os.environ['PATH']}",
            "OFFICESENTRY_DIR": str(run.dir),
            "CALLS": str(calls),
            "V2": str(V2),
            **{f"FAKE_{k.upper()}": v for k, v in fake.items()},
        }
        result = subprocess.run(  # noqa: S603
            ["bash", str(SCRIPT), *args],  # noqa: S607
            stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60,
        )  # fmt: skip
        run.calls = calls.read_text(encoding="utf-8")
        return result

    run.dir = tmp_path / "officesentry"
    return run


def _settings(folder: Path) -> dict[str, str]:
    lines = (folder / ".env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def test_it_installs_with_https_and_the_update_button_off(install):
    done = install("--domain", f"https://{DOMAIN.title()}/", "--timezone", "Europe/London")
    assert done.returncode == 0, done.stderr
    settings = _settings(install.dir)
    assert settings["OFFICESENTRY_DOMAIN"] == DOMAIN and settings["OFFICESENTRY_TIMEZONE"] == "Europe/London"
    assert settings["COMPOSE_PROFILES"] == "https"  # the updater holds the Docker socket: only when asked for
    assert (install.dir / ".env").stat().st_mode & 0o777 == 0o600
    assert install.dir.stat().st_mode & 0o022 == 0  # nobody else can swap the files root runs
    for name in ("docker-compose.yml", "Caddyfile"):
        assert (install.dir / name).read_bytes() == (V2 / name).read_bytes()
        assert f"/releases/download/v9.8.7/{name}" in install.calls
    assert sorted(p.name for p in install.dir.iterdir()) == [".env", "Caddyfile", "docker-compose.yml", "env.example"]
    assert "docker compose up -d" in install.calls


def test_with_nobody_there_the_admin_link_stays_out_of_the_log(install):
    done = install("--domain", DOMAIN)
    assert "SECRET" not in done.stdout + done.stderr and "setup-link" not in install.calls
    assert "python -m officesentry setup-link" in done.stdout  # how to print it
    again = install("--domain", DOMAIN, broken="1")
    assert again.returncode == 1 and "docker compose logs web" in again.stderr
    assert "SECRET" not in again.stdout + again.stderr


@pytest.mark.parametrize(
    ("options", "profiles"),
    [(["--update-button"], "https,updater"), (["--own-proxy"], ""), (["--own-proxy", "--update-button"], "updater")],
)
def test_the_parts_that_were_asked_for(install, options, profiles):
    assert install("--domain", DOMAIN, *options).returncode == 0
    assert _settings(install.dir)["COMPOSE_PROFILES"] == profiles


def test_running_it_again_keeps_the_settings(install):
    install("--domain", DOMAIN)
    before = (install.dir / ".env").read_text(encoding="utf-8")
    again = install("--domain", "other.northwind-it.co.uk", "--update-button")
    assert again.returncode == 0 and (install.dir / ".env").read_text(encoding="utf-8") == before
    assert "curl" not in install.calls and "docker compose up -d" in install.calls


@pytest.mark.parametrize(
    "domain", ["", "sentry", "sentry.yourmsp.com", "203.0.113.7", "a b.co.uk", "a.co.uk#x", "a.co.uk\nX=1", "-a.co.uk"]
)
def test_a_domain_that_is_not_one_stops_it(install, domain):
    done = install("--domain", domain)
    assert done.returncode == 1 and "isn't a domain name of your own" in done.stderr
    assert not install.dir.exists() and not install.calls


def test_a_timezone_that_is_not_one_is_never_written(install):
    done = install("--domain", DOMAIN, "--timezone", "x#e touch owned#\nY=1")
    assert done.returncode == 0 and "uses UTC" in done.stderr
    assert _settings(install.dir)["OFFICESENTRY_TIMEZONE"] == "UTC"


@pytest.mark.parametrize(
    ("fake", "said"),
    [
        ({"uid": "1000"}, "sudo bash install.sh"),
        ({"busy": "443"}, "--own-proxy"),
        ({"busy": "8000"}, "port 8000"),
        ({"elsewhere": "/srv/sentry"}, "already installed in /srv/sentry"),
        ({"data": "1"}, "earlier install's data"),
        ({"missing": "Caddyfile"}, "Nothing was installed"),
    ],
)
def test_it_stops_before_changing_anything(install, fake, said):
    done = install("--domain", DOMAIN, **fake)
    assert done.returncode == 1 and said in done.stderr
    assert "compose up" not in install.calls
    assert not install.dir.exists() or not list(install.dir.iterdir())


def test_the_release_ships_it_with_its_own_version():
    workflow = (V2.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "s/^RELEASE=latest .*/RELEASE=$TAG/" in workflow and '"$RUNNER_TEMP/files/install.sh"' in workflow
    script = SCRIPT.read_text(encoding="utf-8")
    assert sum(line.startswith("RELEASE=latest ") for line in script.splitlines()) == 1
    assert script.rstrip().endswith('\nmain "$@"; exit')  # a download cut short runs nothing

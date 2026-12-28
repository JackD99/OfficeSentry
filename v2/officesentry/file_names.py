"""What a file's name says the file may be. A name is a hint, never proof, and only English words are looked for."""

from __future__ import annotations

import re

SITE_MOST, CLIENT_MOST = 10, 100  # names that look like passwords, in any one list
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
# As well, "Payroll2026" and "HRPasswords". Tried beside the name as it's written, where "P45" is one word.
_JOINED = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORDS = re.compile(r"[^\W_]+")
# Each kind's words, whole and in order. A name says what a file may be, never what's in it.
SECRET = (
    "password", "passwords", "passwd", "pwd", "passcode", "passcodes", "passphrase", "credential", "credentials",
    "logins", "login details", "log in details", "private key", "secret key", "client secret", "api key", "api keys",
    "recovery key", "recovery keys", "bitlocker key", "bitlocker keys", "recovery codes", "backup codes",
)  # fmt: skip
SECRET_FILES = (".kdbx", ".kdb", ".pfx", ".p12", ".pem", ".ppk", ".jks", ".ovpn", ".1pux")
# How each of those begins: most names hold none, and a scan asks this of every file a client has.
_MAYBE = re.compile("|".join(sorted({words.split()[0] for words in SECRET})))


def _spoken(name: str) -> str:
    """A file's name as words with a space either side of each: "HR_PayrollMay.xlsx" is " hr payroll may xlsx ".
    One with a number or capitals run together is there twice, the second time with those apart."""
    parted = _CAMEL.sub(" ", name)
    return " | ".join(
        f" {' '.join(_WORDS.findall(text))} ".casefold() for text in dict.fromkeys((parted, _JOINED.sub(" ", parted)))
    )


def word_in(name: str, words: tuple[str, ...]) -> str:
    said = _spoken(name)
    return next((w for w in words if f" {w} " in said), "")


def looks_secret(name) -> str:
    """The word or ending that makes a file's name look like a password's or a key's, or ""."""
    if not isinstance(name, str):
        return ""
    lower = name.casefold()
    said = word_in(name, SECRET) if _MAYBE.search(lower) else ""
    return said or next((e for e in SECRET_FILES if lower.endswith(e)), "")

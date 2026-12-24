"""Reading the activity log's copy back from cloud storage: the ``cloud-log`` command (DEPLOY.md, "A copy of the
activity log"). It runs on any computer with Office Sentry on it, and needs no database: after a break-in, not on the
server that was broken into.

It asks for what it needs, as ``cloud_restore.py`` does, and believes no more of what's in the storage: a file counts
when the worker's key signed it, checked with the *signature check* from the note. Anyone with the storage key can
encrypt a false log to the recovery key, since its public half is no secret. It looks at every version of every file, so
one that somebody hid or put another in front of is found, and keeps only what's signed, one file at a time: that person
can fill the storage too.

It writes one CSV, and says what isn't there: files missing from a chain, files that don't follow on from the one
before, and entries that were gone from the log before they could be sent.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyrage

from . import activity_log, backup_signing, cloud_backups, cloud_restore, plainfile, s3
from .cloud_log import COLUMNS, FILE, FILE_LIMIT, KEPT, KIND
from .cloud_restore import Stop
from .reports.tables import Table, to_csv
from .schedule import iso
from .text import plural

DAYS = 30
MOST_DAYS = 400
SAID = 20  # of the same kind of thing that's wrong with one chain
HEADINGS = (
    "Server's folder",
    "Copy",
    "File",
    "Entry",
    "Time (UTC)",
    "User",
    "Action",
    "Client",
    "Address",
    "Detail",
    "Copied at (UTC)",
    "Note",
)


@dataclass
class File:
    """One file the worker signed (or, with nothing to check it with, that says so)."""

    n: int
    sha256: str
    previous: str | None
    previous_at: str | None
    made_at: str
    entries: list[list]


@dataclass
class Chain:
    folder: str
    id: str
    files: list[File] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)  # what's missing or doesn't fit, in words

    @property
    def began(self) -> str:
        return min(f.made_at for f in self.files)


def run(cfg, out: Path, ask, ask_hidden, say, now: datetime | None = None) -> None:
    """The whole conversation. Raises ``Stop``."""
    now = now or datetime.now(UTC)
    if out.exists() or out.is_symlink():
        raise Stop(f"{out} is there already. Name another file.")
    try:
        _run(cfg, out, ask, ask_hidden, say, now)
    except (s3.StorageError, backup_signing.SigningKeyError) as exc:
        raise Stop(str(exc)) from exc
    except OSError as exc:
        raise Stop(f"{exc.strerror or exc}.") from exc


def _run(cfg, out: Path, ask, ask_hidden, say, now: datetime) -> None:
    say("Have the note you saved with your recovery key to hand, and a key for the storage.")
    store = cloud_restore.ask_for_storage(ask, ask_hidden)
    identity = cloud_restore.ask_for_recovery_key(ask_hidden)
    own = backup_signing.signer(cfg)
    checker = cloud_restore.ask_for_checker(own, ask)
    since = now - timedelta(days=_days(ask))
    say("Looking in the storage")
    look = Look(store, checker, [identity], say)
    shut = look.at(_listed(store, iso(since), say))
    while shut:
        say(
            f"{plural(len(shut), 'file doesn', 'files don')}'t open with that recovery key. If it was changed in that "
            "time, the one from before opens them."
        )
        typed = ask_hidden("The recovery key from before (or Enter to go on without them): ")
        if not typed.strip():
            break
        another = _another(typed, say)
        if another:
            look.identities.append(another)
            shut = look.at(shut)
    if not look.signed and not look.others:
        raise Stop("There's no copy of an activity log from then in that bucket that the key opens.")
    chains = _signed(look, checker is own, ask)
    if not chains:
        raise Stop("None of the files there can be used, so nothing was written.")
    for chain in chains:
        _follow(chain, iso(since), iso(now - KEPT))
    rows, twice = _rows(chains)
    _write(out, rows)
    _report(chains, len(rows), twice, len(shut), out, say)


def _days(ask) -> int:
    typed = ask(f"How many days back? (Enter for {DAYS}): ").strip() or str(DAYS)
    if not typed.isdecimal() or not 1 <= int(typed) <= MOST_DAYS:
        raise Stop(f"Give a number of days from 1 to {MOST_DAYS}.")
    return int(typed)


def _another(typed: str, say) -> pyrage.x25519.Identity | None:
    try:
        return cloud_restore.ask_for_recovery_key(lambda _: typed)
    except Stop as exc:
        say(str(exc))
        return None


# -- Getting the files -----------------------------------------------------------------------------------------------


def _listed(store: s3.Bucket, since: str, say) -> list[s3.Version]:
    """Every version of a file of a log's, stored after ``since``. When it was stored is the storage's own word."""
    found = []
    try:
        for v in store.versions("officesentry-"):
            if FILE.fullmatch(v.key) and v.modified >= since:
                found.append(v)
    except s3.TooMany as exc:
        say(f"{exc} Going on with the first {len(found):,} found: there may be more.")
    return found


@dataclass
class Look:
    """Reading files one at a time, and what came of it."""

    store: s3.Bucket
    checker: backup_signing.Checker | None
    identities: list[pyrage.x25519.Identity]
    say: Callable[[str], None]
    signed: list[tuple[str, File]] = field(default_factory=list)  # with its key in the storage
    others: list[s3.Version] = field(default_factory=list)  # open, and not signed by a key ``checker`` accepts
    seen: set[tuple[str, str]] = field(default_factory=set)

    def at(self, found: list[s3.Version], unchecked: bool = False) -> list[s3.Version]:
        """Read ``found``, and return what none of ``identities`` opens. ``unchecked``: take a file's own word that it's
        a log's."""
        self.say(f"Reading {plural(len(found), 'file')}")
        shut, refused = [], 0
        for number, v in enumerate(found, 1):
            if number % 500 == 0:
                self.say(f"  {number:,} of {len(found):,}")
            data = self._data(v)
            if not data:
                refused += 1
                continue
            sha256 = hashlib.sha256(data).hexdigest()
            if (v.key, sha256) in self.seen:  # the same file stored again
                continue
            try:
                text = pyrage.decrypt(data, self.identities).decode("utf-8", "replace")
            except pyrage.DecryptError:
                shut.append(v)
                continue
            if unchecked:
                facts = cloud_backups._unchecked(text)
            else:
                facts = self.checker.read(text, backup_signing.LOG) if self.checker else None
            if file := _whole(facts, v.key, sha256):
                self.seen.add((v.key, sha256))
                self.signed.append((v.key, file))
            elif not unchecked:
                self.others.append(v)
        if refused:
            self.say(f"{plural(refused, 'file')} there can't be read, or too big to be a log's.")
        return shut

    def again(self, checker: backup_signing.Checker | None = None) -> None:
        """Look at ``others`` once more with another ``checker``, or with none."""
        others, self.others, self.checker = self.others, [], checker
        self.at(others, unchecked=checker is None)

    def _data(self, v: s3.Version) -> bytes:
        try:
            return self.store.read(v.key, v.id, FILE_LIMIT) if v.size <= FILE_LIMIT else b""
        except s3.StorageError as exc:
            if not 400 <= exc.status < 500:
                raise
            return b""  # one that can't be read is never why the others aren't


# -- Which are the worker's ---------------------------------------------------------------------------------------


def _signed(look: Look, only_own: bool, ask) -> list[Chain]:
    """The files an accepted key signed, as chains, oldest first."""
    while look.checker:
        others = len(look.others)
        if others and not look.signed and only_own:  # a new server's own key, and no signature check to go by
            break
        if not others:
            return _chains(look.signed)
        look.say(
            f"{plural(others, 'file there isn', 'files there aren')}'t signed by the key that signature check is for. "
            "That's expected if the worker's keys were changed. Otherwise somebody else put "
            f"{'it' if others == 1 else 'them'} there."
        )
        typed = ask("The signature check from an older note (or Enter to leave them out): ")
        if not typed.strip():
            return _chains(look.signed)
        try:
            look.again(cloud_restore.ask_for_checker(look.checker, lambda _, typed=typed: typed))
        except Stop as exc:
            look.say(str(exc))
        only_own = False
    look.say(
        "Without the signature check nothing shows that these files came from your server: anyone who could write to "
        "the bucket may have put a false log there."
    )
    if ask("Type yes to read them anyway: ").strip().lower() != "yes":
        raise Stop("Nothing was written.")
    look.again()
    return _chains(look.signed)


def _whole(facts: dict | None, key: str, sha256: str) -> File | None:
    """A file with everything in it, where it says it belongs. A real one that somebody stored under another name
    isn't."""
    try:
        folder, chain, n = FILE.fullmatch(key).groups()
        if (facts["kind"], facts["folder"], facts["chain"], facts["n"]) != (KIND, folder, chain, int(n)):
            return None
        if tuple(facts["columns"]) != COLUMNS or not facts["entries"]:
            return None
        if not all(
            len(e) == len(COLUMNS) and type(e[0]) is int and all(isinstance(v, str) for v in e[1:])
            for e in facts["entries"]
        ):
            return None
        for at in (facts["made_at"], facts["previous_at"]):
            if at is not None and iso(datetime.fromisoformat(at)) != at:
                return None
        if facts["previous"] is not None and not re.fullmatch("[0-9a-f]{64}", facts["previous"]):
            return None
        return File(int(n), sha256, facts["previous"], facts["previous_at"], facts["made_at"] + "", facts["entries"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _chains(files: list[tuple[str, File]]) -> list[Chain]:
    found: dict[tuple, Chain] = {}
    for key, file in files:
        folder, chain, _ = FILE.fullmatch(key).groups()
        found.setdefault((folder, chain), Chain(folder, chain)).files.append(file)
    for chain in found.values():
        chain.files.sort(key=lambda f: (f.n, f.made_at))
    return sorted(found.values(), key=lambda c: (c.folder, c.began))


# -- What's missing -------------------------------------------------------------------------------------------------


def _follow(chain: Chain, since: str, kept: str) -> None:
    """Say in ``chain.wrong`` what isn't there and what doesn't fit. ``since`` is how far back was asked for, and
    ``kept`` how far back the worker keeps files: nothing older is missing."""
    by_number: dict[int, list[File]] = {}
    for f in chain.files:
        by_number.setdefault(f.n, []).append(f)
    missing, unlinked, twice, taken, jumps = [], [], [], [], []
    numbers = sorted(by_number)
    for before, n in zip([None, *numbers], numbers, strict=False):
        first = by_number[n][0]
        if before != n - 1 and n > 1 and (first.previous_at or "") >= max(since, kept):
            start = (before or 0) + 1
            missing.append(f"up to file {n - 1}" if before is None else _span("file", start, n - 1))
        if before == n - 1 and not all(f.previous in {b.sha256 for b in by_number[before]} for f in by_number[n]):
            unlinked.append(str(n))
        if not _one_was_sent_again(by_number[n]):
            twice.append(str(n))
    highest, last = None, None
    for n in numbers:
        for f in by_number[n]:
            for e in f.entries:
                if highest is not None and e[0] > highest + activity_log.JUMP:
                    jumps.append(f"entry {e[0]}")  # and what's in between was never there
                    continue
                if highest is not None and e[0] > highest + 1 and last in (n, n - 1):
                    taken.append(_span("entry", highest + 1, e[0] - 1))
                highest = max(highest or 0, e[0])
                last = n
    if missing:
        chain.wrong.append(f"Missing from the storage: {_some(missing)}.")
    if unlinked:
        chain.wrong.append(f"Not what followed the file before: file {_some(unlinked)}. One of the two was replaced.")
    if twice:
        chain.wrong.append(
            f"Two different files have the same number: {_some(twice)}. Either the whole server was put back to an "
            "earlier state, or somebody else has the worker's keys."
        )
    if jumps:
        chain.wrong.append(
            f"Numbers Office Sentry never gives: {_some(jumps)}. Somebody put an entry with a number of their own in "
            "the database, and what came after may have such a number too."
        )
    if taken:
        chain.wrong.append(f"Gone from the log before they could be copied: {_some(taken)}.")


def _one_was_sent_again(files: list[File]) -> bool:
    """Whether files with one number are one the worker sent twice, when the storage's answer never came: whatever is
    in one is in the next, which may have more."""
    sets = sorted(({tuple(e[:2]) + (e[3],) for e in f.entries} for f in files), key=len)
    return all(a <= b for a, b in zip(sets, sets[1:], strict=False))


def _span(what: str, first: int, last: int) -> str:
    if first == last:
        return f"{what} {first}"
    return f"{'entries' if what == 'entry' else what + 's'} {first} to {last}"


def _some(found: list[str]) -> str:
    shown = ", ".join(found[:SAID])
    return shown + (f" and {len(found) - SAID:,} more" if len(found) > SAID else "")


# -- The file ------------------------------------------------------------------------------------------------------


def _rows(chains: list[Chain]) -> tuple[list[list], int]:
    """A row for each entry, and how many were left out for being in an earlier copy exactly as they are."""
    rows, twice, listed = [], 0, {}
    for number, chain in enumerate(chains, 1):
        already = listed.setdefault(chain.folder, set())
        here, numbers = set(), set()
        for f in chain.files:
            for e in f.entries:
                entry = tuple(e)
                if entry in already or entry in here:
                    twice += 1
                    continue
                note = "Copied again: it had changed" if e[0] in numbers else ""
                here.add(entry)
                numbers.add(e[0])
                rows.append([chain.folder, number, f.n, *e, f.made_at, note])
        already |= here
    return rows, twice


def _write(out: Path, rows: list[list]) -> None:
    with open(out, "xb", opener=plainfile.plain) as f:  # new, and only its owner can read it
        f.write(to_csv(Table("Activity log", list(HEADINGS), rows)))


def _report(chains: list[Chain], entries: int, twice: int, shut: int, out: Path, say: Callable[[str], None]) -> None:
    for number, chain in enumerate(chains, 1):
        times = [e[1] for f in chain.files for e in f.entries]
        count = plural(sum(len(f.entries) for f in chain.files), "entry", "entries")
        say(f"Copy {number}, in {chain.folder}: {count} in {plural(len(chain.files), 'file')},")
        last = _when(chain.files[-1].made_at)
        say(f"  from {_when(min(times))} to {_when(max(times))} UTC. The last file went {last}.")
        for problem in chain.wrong:
            say(f"  ! {problem}")
    if len(chains) > 1:
        say(
            "A new copy starts, and sends the same entries again, when the storage is changed, after a restore on the "
            "command line, and when entries already copied were gone from the log on the server."
        )
    if twice:
        say(f"{plural(twice, 'entry', 'entries')} copied more than once, exactly the same, and listed once.")
    if shut:
        say(f"{plural(shut, 'file')} didn't open, so what's missing above may be in {'it' if shut == 1 else 'them'}.")
    if not any(c.wrong for c in chains):
        say("Nothing is missing between the first file and the last. Nothing here can show what came after the last.")
    say(f"Saved {plural(entries, 'entry', 'entries')} as {out}.")


def _when(stamp: str) -> str:
    """For the terminal, which mustn't be sent anything else that a false file has where the time goes."""
    return re.sub("[^0-9: -]", "?", stamp[:16].replace("T", " "))

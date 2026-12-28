"""The ordinary files in the demo clients' SharePoint libraries, beside the large ones in ``demo_data.py``, and how
SharePoint is set for the whole client: what the reports about kinds of file, old files, long paths and syncing show."""

from __future__ import annotations

KB, MB = 1024, 1024**2
# Kind of file, how many in each library, the size of each, and the days since the newest and the oldest was changed.
EVERYDAY = (
    ("Letter {}.docx", 26, 180 * KB, 2, 2200),
    ("Figures {}.xlsx", 14, 420 * KB, 1, 1500),
    ("Scan {}.pdf", 30, 1300 * KB, 4, 2900),
    ("Site photo {}.jpg", 18, 3400 * KB, 6, 1300),
    ("Presentation {}.pptx", 5, 9 * MB, 20, 1100),
    ("Email from client {}.msg", 8, 240 * KB, 12, 900),
)
# What only some libraries have: the last part of the site's address, the files, each one's size and age in days.
SOME = {
    "finance": (
        ("Old accounts/Ledger 2012.xls", 6 * MB, 4300),
        ("Old accounts/Ledger 2013.xls", 7 * MB, 3950),
        ("Old accounts/Letters/VAT letter.doc", 60 * KB, 3700),
        ("Company accounts.qbw", 210 * MB, 9),
        ("Tools/Payslip printer setup.exe", 48 * MB, 1600),
        ("Banking/Bank logins.xlsx", 24 * KB, 210),
        ("Banking/HMRC password.docx", 18 * KB, 1700),
        ("Uploads/Invoice 2291.pdf", 0, 14),
    ),
    "clients": (
        ("Intake/Client list.accdb", 34 * MB, 3),
        ("Intake/Scan0001.pdf", 0, 40),
        ("Intake/Scan0002.pdf", 0, 40),
        ("Templates/Terms 2011.doc", 90 * KB, 4600),
    ),
    "projects": (
        ("Drawings/Ground floor.dwg", 18 * MB, 60),
        ("Drawings/First floor.dwg", 21 * MB, 75),
        ("Tools/Rename photos.ps1", 4 * KB, 700),
        ("Tools/Site wifi passwords.txt", 2 * KB, 95),
        ("Tools/server.pfx", 5 * KB, 1900),
    ),
    "patient-records": (
        ("Imaging/Upper left.dcm", 9 * MB, 200),
        ("Imaging/Lower right.dcm", 9 * MB, 210),
        ("Old letters/Recall 2014.doc", 70 * KB, 4100),
    ),
}
DEEP = "/".join(["Correspondence with the client and their advisers, including drafts and signed copies"] * 4)


def everyday(slug: str) -> list[tuple[str, int, int]]:
    """Each file's place in the library, its size and how many days ago it was changed."""
    found = [
        (f"General/{name.format(n + 1)}", size + n * 1000, newest + (oldest - newest) * n * n // (count * count))
        for name, count, size, newest, oldest in EVERYDAY
        for n in range(count)
    ]
    if slug in ("clients", "patient-records"):
        found += [(f"{DEEP}/{name} {n}.docx", 80 * KB, 30 * n) for n in (1, 2) for name in ("Reply", "D" * 50)]
    return found + list(SOME.get(slug, ()))


def settings(careful: bool) -> dict:
    """What Microsoft says of SharePoint's settings, for a client that has been through them or one that hasn't."""
    return {
        "idleSessionSignOut": {
            "isEnabled": careful, "warnAfterInSeconds": 2700 * careful, "signOutAfterInSeconds": 3600 * careful,
        },
        "deletedUserPersonalSiteRetentionPeriodInDays": 365 if careful else 30,
        "personalSiteDefaultStorageLimitInMB": 1048576,
        "siteCreationDefaultStorageLimitInMB": 26214400,
        "isSitesStorageLimitAutomatic": True,
        "isSiteCreationEnabled": not careful,
        "isSiteCreationUIEnabled": not careful,
        "isSitePagesCreationEnabled": True,
        "isCommentingOnSitePagesEnabled": True,
        "isSyncButtonHiddenOnPersonalSite": False,
        "isMacSyncAppEnabled": True,
        "isUnmanagedSyncAppForTenantRestricted": False,
        "allowedDomainGuidsForSyncApp": [],
        "excludedFileExtensionsForSyncApp": ["pst"] if careful else [],
        "isLoopEnabled": True,
        "isFileActivityNotificationEnabled": True,
        "isSharePointMobileNotificationEnabled": True,
        "isSharePointNewsfeedEnabled": False,
        "tenantDefaultTimezone": "(UTC+00:00) Dublin, Edinburgh, Lisbon, London",
    }  # fmt: skip

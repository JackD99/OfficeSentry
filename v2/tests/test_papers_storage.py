"""The storage papers' own checks. ``test_papers`` has the ones every paper shares."""

from officesentry.reports.sharepoint import size


def _storage(r):
    """The deleted files and old copies together, and the files without what a policy keeps."""
    f = r.facts["storage"]
    return [size(f["bins"] + f["versions"]), size(f["used"] - f["bins"] - f["versions"] - f["holds"])]


WORKED_OUT = {"sharepoint-storage": _storage}

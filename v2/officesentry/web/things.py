"""The page of a person, device, mailbox, group or site as the signed-in person sees it, for its own route and for
whatever sums it up (``row_extras.py``), so both say the same. None when there's no such thing."""

from __future__ import annotations

from flask import g, request

from ..reports import branding, data_reports, device_page, group_page, mailbox_page, problems, site_page
from ..reports import profile as profiles
from ..reports.profile import stolen
from . import follow, leaving
from .access import current, tenant_or_404
from .reporting import page_seen


def person(tenant_id: int, user_id: str, dated: bool = True):
    t = tenant_or_404(tenant_id)
    # ?leaver=1 shows the leaver checklist for an account whose sign-in is still allowed. With ``dated`` a leaving date
    # does too: on the page alone, since a file somebody passes on would say that they're leaving.
    leaver = request.args.get("leaver") == "1" or (dated and leaving.is_leaving(t, user_id))
    profile = profiles.build(g.db, t, user_id, leaver=leaver, **page_seen(t["id"]))
    if profile is None:
        return None
    profile.name_closed = current().is_staff
    if profile.stolen and not current().is_staff:
        profile.stolen = stolen.for_client(profile.stolen, branding.load(g.db, t["id"]))
    follow.add_to(t, profile, data_reports.user_path(t["id"], user_id), (profile.upn, profile.user.get("mail") or ""))
    problems.once(profile)
    return profile


def _thing(module, followed: bool = True):
    def built(tenant_id: int, object_id: str):
        t = tenant_or_404(tenant_id)
        page = module.build(g.db, t, object_id, **page_seen(t["id"]))
        if page is None:
            return None
        if followed:
            follow.add_to(t, page, page.path)
        problems.once(page)
        return page

    return built


device, group, site = _thing(device_page), _thing(group_page), _thing(site_page)
mailbox = _thing(mailbox_page, followed=False)  # it's followed as the account it belongs to

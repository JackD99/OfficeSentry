"""The setup walkthrough: a pop-up on the home page that takes a new admin from nothing to their first reports, and a
small one that goes with them to the pages where each step is done.

What the steps are and which are done comes from ``first_run.py``. Nothing is signed in to or approved here: each step's
button opens the page that already does it. It shows to the person who created the first admin account, or opened it
again themselves, until they put it away. Settings, Setup guide says how Office Sentry is used and opens it again.
"""

from __future__ import annotations

from dataclasses import dataclass

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import app_setup, clouds, first_run, setup_guide, store
from ..db import audit
from . import home
from .access import can, needs
from .one_company import one_company

bp = Blueprint("setup_guide", __name__, url_prefix="/admin/setup-guide")

NEEDS = ("settings.manage", "clients.manage")
# Where the whole walkthrough opens. Anywhere else has the small one.
HOMES = ("home.today", "home.clients", "home.helpdesk", "tenants.dashboard")


@dataclass(frozen=True)
class Hint:
    """What the small pop-up says on one page, and what it points at: the first of ``points`` that's there."""

    title: str
    text: str
    points: tuple[str, ...] = ()
    button: tuple[str, str] | None = None  # words, address


@dataclass
class Guide:
    choice: setup_guide.Choice
    steps: list[first_run.Step]
    home: bool  # the whole walkthrough, on a home page
    hint: Hint | None = None
    connection_id: int | None = None  # for adding the first tenant from here
    cloud: str = clouds.DEFAULT
    own_tenant: str = ""  # the tenant they signed in to when the app was made
    first: dict | None = None  # the first tenant, once there is one

    @property
    def finished(self) -> bool:
        return self.steps[-1].done

    @property
    def now(self) -> str:
        """The step that's open: a question first, then the first job not done."""
        if self.finished:
            return "finished"
        if not self.choice.use:
            return "use"
        if not self.choice.made:
            return "way"
        return first_run.current(self.steps).key

    @property
    def rail(self) -> list[tuple[str, str, bool]]:
        """(key, name, done) of every step, the questions included."""
        asked = [("use", "How you'll use it", bool(self.choice.use))]
        if self.choice.use == setup_guide.MSP:
            asked.append(("way", "How you reach your clients", self.choice.made))
        # Until they've said, nothing names a client or a company.
        plain = {} if self.choice.use else {"tenant": "Choose what it reads", "consent": "Approve read-only access"}
        return asked + [(s.key, plain.get(s.key, s.title), s.done) for s in self.steps]

    @property
    def number(self) -> int:
        keys = [key for key, _, _ in self.rail]
        return keys.index(self.now) + 1 if self.now in keys else len(keys)


def may() -> bool:
    return all(can(c) for c in NEEDS)


def _first():
    row = g.db.execute("SELECT id, name FROM tenants WHERE archived_at IS NULL ORDER BY id LIMIT 1").fetchone()
    return dict(row) if row else None


def current() -> Guide | None:
    """The walkthrough as this page should show it, or None for everyone and everywhere it isn't open."""
    if request.method != "GET" or not g.get("user") or g.get("public_demo") or g.get("preview_tenant"):
        return None
    if g.user["role"] == "client" or g.get("closed") or (request.endpoint or "").startswith(("auth.", "setup_guide.")):
        return None
    if not setup_guide.is_open(g.db, g.user["id"]) or not may():
        return None
    steps = home.with_links(first_run.steps(g.db))
    guide = Guide(setup_guide.choice(g.db), steps, request.endpoint in HOMES, first=_first())
    signed_in = app_setup.current(g.db, g.user["id"])
    made = store.list_connections(g.db)
    ready = next((c for c in made if c["client_id"]), None)
    if ready is not None:
        guide.connection_id, guide.cloud = ready["id"], clouds.of(ready).key
        if signed_in and signed_in["status"] == "done" and signed_in["connection_id"] == ready["id"]:
            guide.own_tenant = signed_in["home_tenant"] or ""
    if not guide.home:
        guide.hint = _hint(guide, signed_in)
    return guide


_CODE = Hint(
    "Enter the code at Microsoft",
    "Copy the code, open Microsoft's page and sign in there. This page moves on by itself.",
    (".device-code",),
)


def _hint(guide: Guide, signed_in) -> Hint:
    """What to do on the page that's open, or the way back to the step from a page that isn't part of it."""
    ours, page, key = guide.choice.company, request.endpoint, guide.now
    if key == "finished":
        words = "Your first reports are ready"
        return Hint(
            words, "Have a look round, then see what's worth doing next.", (), ("What's next", home.home_url(g.user))
        )
    if key in ("use", "way"):
        return Hint("One question first", "How you'll use it decides the steps.", (), ("Choose", home.home_url(g.user)))
    step = first_run.current(guide.steps)
    waiting = signed_in is not None and signed_in["status"] in app_setup.ACTIVE
    if key == "connection" and page == "admin.connections":
        if waiting:
            return _CODE
        who = "an administrator of your company" if ours else "an administrator of your own company, not a client's"
        return Hint(
            "Sign in to Microsoft",
            f"Press the button and sign in as {who}. Office Sentry creates its read-only app and forgets the sign-in.",
            (".setup-start button.primary",),
        )
    if key == "tenant" and page in ("admin.connections", "tenants.new_tenant"):
        point = (".first-tenant", "#new-tenant")
        if ours:
            return Hint("Add your company", "The name you give it goes on your reports.", point)
        if not guide.choice.gdap:
            return Hint(
                "Add your first client", "Any client will do. Your own company is a good one to try first.", point
            )
    if key == "tenant" and page == "onboarding.partner_customers":
        partner = app_setup.current(g.db, g.user["id"], "partner")
        if partner is not None and partner["status"] in app_setup.ACTIVE:
            return _CODE
        if partner is not None and partner["status"] == "done":
            text = "Every customer you can approve for is ticked. Untick any you don't want, then add them."
            return Hint("Pick your customers", text, ("#partner-add .action-row button",))
        text = "Use your partner account. Office Sentry reads your customer list once and forgets the sign-in."
        return Hint("Sign in to Microsoft", text, (".setup-start button.primary",))
    if key == "consent" and page in ("tenants.tenant", "onboarding.approve"):
        who = {True: "a Global Administrator", False: "a Global Administrator there"}[ours]
        if guide.choice.gdap:
            who = "your partner account"
        text = (
            f"Microsoft lists what Office Sentry may read. Sign in as {who} and press Accept. You come straight back."
        )
        return Hint(
            "Approve read-only access", text, (".onboarding .step-action .btn.primary", ".approve-next .btn.primary")
        )
    if key == "collection" and page in ("tenants.tenant", "onboarding.approve", "tenants.collection"):
        text = "A few minutes, and it carries on if you leave. Mailbox reports also need Global Reader, on this page."
        return Hint("Reading your first data", text, ())
    return Hint(
        f"Next: {step.title[0].lower()}{step.title[1:]}", step.text, (), (step.action, step.href) if step.href else None
    )


bp.add_app_template_global(current, "setup_guide")
bp.add_app_template_global(one_company, "one_company")
bp.add_app_template_global(lambda: setup_guide.choice(g.db), "setup_choice")


@bp.get("")
@needs(*NEEDS)
def index():
    return render_template(
        "setup_guide.html",
        choice=setup_guide.choice(g.db),
        tenants=g.db.execute("SELECT COUNT(*) FROM tenants WHERE archived_at IS NULL").fetchone()[0],
        steps=home.get_started(),
    )


@bp.post("/use")
@needs(*NEEDS)
def use():
    """How Office Sentry is used, from the walkthrough or from Settings."""
    before = setup_guide.choice(g.db)
    try:
        after = setup_guide.choose(g.db, request.form.get("use", ""), request.form.get("way", ""))
    except ValueError:
        abort(400)
    if after != before:
        audit(g.db, g.user["username"], "setup_use_changed", detail=f"{after.use} {after.way}".strip())
    if request.form.get("back") == "guide":
        return redirect(home.home_url(g.user))
    flash("Saved.", "success")
    return redirect(url_for("setup_guide.index"))


@bp.post("/open")
@needs(*NEEDS)
def open_it():
    setup_guide.begin(g.db, g.user["id"])
    return redirect(home.home_url(g.user))


@bp.post("/later")
@needs(*NEEDS)
def later():
    """Put it away. The Get started card on the home page has the same steps, and opens it again."""
    setup_guide.put_away(g.db, g.user["id"])
    return redirect(home.home_url(g.user))

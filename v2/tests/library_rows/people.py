"""Accounts, guests, groups, admin rights and sign-ins."""

from . import day

NEVER = "Never"

ROWS = {
    "accounts-from-ad": (
        [{"Type": "Member", "Source": "On-premises AD"}],
        [{"Type": "Member", "Source": "Cloud"}, {"Type": "Guest", "Source": "On-premises AD"}],
    ),
    "starters-never-signed-in": ([{"Last sign-in": NEVER}], [{"Last sign-in": day(1)}]),
    "guests-new": ([{"Invited": day(3)}], [{"Invited": day(40)}, {"Invited": ""}]),
    "guests-blocked": ([{"Sign-in allowed": "No"}], [{"Sign-in allowed": "Yes"}]),
    "admins-quiet": ([{"Last sign-in": day(120)}], [{"Last sign-in": day(20)}]),
    "admin-people-new": ([{"Created": day(3)}], [{"Created": day(40)}]),
    "mfa-guests-none": ([{"Required by": "Nothing"}], [{"Required by": "Require MFA for all users"}]),
    "ca-sessions-stay": (
        [{"Persistent browser": "Always"}],
        [{"Persistent browser": "Never"}, {"Persistent browser": "Not set"}],
    ),
    "named-places-unused": ([{"Used by": "Not used"}], [{"Used by": "Require MFA, Block old sign-ins"}]),
    "signins-addresses-in": (
        [{"IP address": "203.0.113.66", "Failed sign-ins": 9, "Successful sign-ins from here": 1}],
        [{"IP address": "203.0.113.67", "Failed sign-ins": 9, "Successful sign-ins from here": 0}],
    ),
    "groups-new": ([{"Created": day(3)}], [{"Created": day(40)}]),
}

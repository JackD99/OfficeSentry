"""Computers, phones, policies, installed software and connected apps: all held to data as Microsoft sends it."""

from tests import (
    test_specific_app_people,
    test_specific_apps,
    test_specific_computer_apps,
    test_specific_details,
    test_specific_devices,
    test_specific_more,
)

TESTED = {
    *test_specific_devices.CASES,
    *test_specific_devices.THERE,
    *test_specific_devices.NEAR,
    *test_specific_details.CASES,
    *test_specific_apps.CASES,
    *test_specific_app_people.CASES,
    *test_specific_computer_apps.CASES,
    *test_specific_computer_apps.OWN,
    *test_specific_more.CASES,
}

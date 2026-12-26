"""Licences and usage: ``test_specific_licences.py`` and ``test_specific_licences_joined.py`` hold each entry to made-up
clients, whole."""

from tests import test_specific_licences_joined as joined
from tests import test_specific_licences_read as read
from tests.test_specific_licences import A_MONTH_ON, AZURE, FINDS

TESTED = {*FINDS, *A_MONTH_ON, *AZURE, *joined.FINDS, *joined.HISTORY, *read.FINDS}

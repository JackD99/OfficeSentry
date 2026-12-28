"""Sites, storage, sharing and Teams: each is held to data as Microsoft sends it."""

from tests.test_specific_file_names import TESTED as NAMES
from tests.test_specific_files import CHANNELS, PERSONAL, RARE, SHRINKING
from tests.test_specific_files_joined import TESTED as JOINED
from tests.test_specific_libraries import TESTED as LIBRARIES
from tests.test_specific_staff import TESTED as STAFF

TESTED = {case[0] for case in (*RARE, *CHANNELS)} | {SHRINKING, PERSONAL} | JOINED | LIBRARIES | NAMES | STAFF

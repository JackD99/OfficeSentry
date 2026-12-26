"""Sites, storage, sharing and Teams: each is held to data as Microsoft sends it."""

from tests.test_specific_files import CHANNELS, PERSONAL, RARE, SHRINKING
from tests.test_specific_files_joined import TESTED as JOINED

TESTED = {case[0] for case in (*RARE, *CHANNELS)} | {SHRINKING, PERSONAL} | JOINED

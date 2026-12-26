"""What was noticed overnight. Its own tests hold two nights of everything it compares."""

from tests.test_overnight import BACK, FINDS

TESTED = FINDS.keys() | BACK.keys()

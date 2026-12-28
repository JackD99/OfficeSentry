from __future__ import annotations

import time


def test_a_long_message_of_tags_that_never_close_is_read_quickly():
    from officesentry.text import plain_text

    started = time.perf_counter()
    assert plain_text("Back on Monday" + "<script" * 40_000) == "Back on Monday"
    plain_text("<" * 200_000)
    assert time.perf_counter() - started < 5
    assert plain_text("<style>p {}</style><p>Back <b>soon</b></p>") == "Back soon"

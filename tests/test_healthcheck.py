"""The dead-man's switch (D-60): Healthchecks hears from every finished run, and a ping can
never fail a run."""

from __future__ import annotations

from pipeline import healthcheck


class Resp:
    def __init__(self, code):
        self.status_code = code


def test_healthcheck_pings_success_and_fail_urls():
    sent = []
    ok = healthcheck.ping(
        "https://hc-ping.com/abc/",
        "fail",
        "boom",
        post=lambda u, c: sent.append((u, c)) or Resp(200),
        sleep=lambda s: 0,
    )
    assert ok and sent == [("https://hc-ping.com/abc/fail", b"boom")]
    healthcheck.ping(
        "https://hc-ping.com/abc",
        "success",
        post=lambda u, c: sent.append(u) or Resp(200),
        sleep=lambda s: 0,
    )
    assert sent[-1] == "https://hc-ping.com/abc"


def test_a_failed_ping_never_fails_the_run():
    def down(u, c):
        raise OSError("network down")

    assert (
        healthcheck.ping("https://hc-ping.com/abc", "success", post=down, sleep=lambda s: 0)
        is False
    )
    assert healthcheck.ping(None, "success") is False  # no secret: nothing sent
    assert healthcheck.main(["success"]) == 0

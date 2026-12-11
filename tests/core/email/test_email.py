import asyncio
import json

import httpx
import pytest

from gift_exchange.core.email import (
    ConsoleSender,
    Email,
    EmailError,
    ResendSender,
    game_started_email,
    login_email,
    make_sender,
    send_each,
)

LINK = "https://santa.example/auth?token=abc&next=%2Fe%2Fxmas-2026"


def test_login_email_contains_link_in_both_bodies() -> None:
    email = login_email("ann@example.com", LINK)
    assert email.to == "ann@example.com"
    assert LINK in email.text
    assert "token=abc&amp;next=%2Fe%2Fxmas-2026" in email.html  # HTML-escaped
    assert "15 minutes" in email.text


def test_login_email_escapes_html() -> None:
    email = login_email("a@example.com", 'https://x/"><script>')
    assert "<script>" not in email.html


def test_console_sender_prints(capsys: pytest.CaptureFixture[str]) -> None:
    asyncio.run(ConsoleSender().send(login_email("ann@example.com", LINK)))
    out = capsys.readouterr().out
    assert "ann@example.com" in out and LINK in out


def test_resend_sender_posts_expected_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc-123"})

    sender = ResendSender(
        "re_key", "Santa <santa@mail.example>", transport=httpx.MockTransport(handler)
    )
    asyncio.run(sender.send(login_email("ann@example.com", LINK)))

    (req,) = seen
    assert req.method == "POST" and str(req.url) == "https://api.resend.com/emails"
    assert req.headers["authorization"] == "Bearer re_key"
    assert req.headers["user-agent"] == "gift-exchange/0.1"
    body = json.loads(req.content)
    assert body["from"] == "Santa <santa@mail.example>"
    assert body["to"] == ["ann@example.com"]
    assert body["subject"] and LINK in body["text"] and body["html"]


def test_resend_error_status_raises() -> None:
    transport = httpx.MockTransport(
        lambda r: httpx.Response(403, json={"message": "domain not verified"})
    )
    with pytest.raises(EmailError, match="403"):
        asyncio.run(
            ResendSender("k", "s@x", transport=transport).send(login_email("a@x.com", LINK))
        )


def test_resend_network_error_raises() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with pytest.raises(EmailError, match="reach Resend"):
        sender = ResendSender("k", "s@x", transport=httpx.MockTransport(boom))
        asyncio.run(sender.send(login_email("a@x.com", LINK)))


def test_make_sender() -> None:
    assert isinstance(make_sender(True, "", ""), ConsoleSender)
    assert isinstance(make_sender(False, "re_key", "s@x"), ResendSender)


def test_resend_success_with_non_json_reply_is_fine() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="OK"))
    asyncio.run(ResendSender("k", "s@x", transport=transport).send(login_email("a@x.com", LINK)))


def test_game_started_email_links_the_event_page_and_is_impersonal() -> None:
    link = "https://santa.example/e/xmas-2026"
    email = game_started_email("ann@example.com", link)
    assert email.to == "ann@example.com"
    assert email.subject == "🕵️ The guessing game is live!"
    assert link in email.text and f'href="{link}"' in email.html
    assert "/game" not in email.text  # the event page, which links to the game
    assert game_started_email("bob@example.com", link).text == email.text  # same for all


class _FlakySender:
    def __init__(self, bad: set[str]) -> None:
        self.bad, self.sent = bad, []

    async def send(self, email: Email) -> None:
        if email.to in self.bad:
            raise EmailError("nope")
        self.sent.append(email.to)


def test_send_each_pauses_between_and_carries_on_past_failures() -> None:
    sender = _FlakySender({"b@x.com"})
    pauses: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        pauses.append(seconds)

    emails = [game_started_email(f"{n}@x.com", "https://x/e/s") for n in "abc"]
    failed = asyncio.run(send_each(sender, emails, pause=0.5, sleep=fake_sleep))
    assert failed == ["b@x.com"]
    assert sender.sent == ["a@x.com", "c@x.com"]
    assert pauses == [0.5, 0.5]  # between sends, not before the first

"""The emails the app sends."""

from html import escape

from gift_exchange.core.auth import LOGIN_LINK_MAX_AGE
from gift_exchange.core.email.senders import Email


def login_email(to: str, link: str) -> Email:
    """The magic-link email.

    Args:
        to: Recipient address.
        link: Full login URL, e.g. "https://santa.mangobello.dev/auth?token=…&next=/e/xmas-2026".
    """
    minutes = LOGIN_LINK_MAX_AGE // 60
    text = (
        "Hi!\n\n"
        f"Tap this link to log in to the gift exchange (it works for {minutes} minutes):\n\n"
        f"{link}\n\n"
        "If you didn't ask for this, you can ignore this email.\n\n— Santa 🎅"
    )
    safe_link = escape(link, quote=True)
    html = (
        "<p>Hi!</p>"
        f"<p>Tap the button to log in to the gift exchange (it works for {minutes} minutes):</p>"
        f'<p><a href="{safe_link}" style="display:inline-block;padding:12px 20px;'
        "background:#b91c1c;color:#fff;border-radius:8px;text-decoration:none;"
        'font-weight:600">Log in</a></p>'
        f'<p style="color:#666;font-size:13px">Or copy this link: {safe_link}</p>'
        "<p>If you didn't ask for this, you can ignore this email.</p><p>— Santa 🎅</p>"
    )
    return Email(to=to, subject="Your gift exchange login link", text=text, html=html)


def game_started_email(to: str, link: str) -> Email:
    """Tells a participant the guessing game is live (same text for everyone).

    Holds nothing personal: no nickname, giftee or names.

    Args:
        to: Recipient address.
        link: Full URL of the event page, e.g. "https://santa.mangobello.dev/e/xmas-2026".
    """
    text = (
        "Hi!\n\n"
        "Giftee guesses are locked. Now for round two: guess who's behind every nickname.\n\n"
        'Everyone\'s "About you" answers are now on the game page under their nickname (no '
        "names, and never your wish gift or reveal answers). Match each nickname to a real "
        "name, and you can use a name more than once.\n\n"
        f"Play the guessing game: {link}\n\n"
        "Scores are revealed at the party 🎉\n\n— Santa 🎅"
    )
    safe_link = escape(link, quote=True)
    html = (
        "<p>Hi!</p>"
        "<p>Giftee guesses are locked. Now for round two: guess who's behind every "
        "nickname.</p>"
        "<p>Everyone's &ldquo;About you&rdquo; answers are now on the game page under their "
        "nickname (no names, and never your wish gift or reveal answers). Match each "
        "nickname to a real name, and you can use a name more than once.</p>"
        f'<p><a href="{safe_link}" style="display:inline-block;padding:12px 20px;'
        "background:#b91c1c;color:#fff;border-radius:8px;text-decoration:none;"
        'font-weight:600">Play the guessing game</a></p>'
        f'<p style="color:#666;font-size:13px">Or copy this link: {safe_link}</p>'
        "<p>Scores are revealed at the party 🎉</p><p>— Santa 🎅</p>"
    )
    return Email(to=to, subject="🕵️ The guessing game is live!", text=text, html=html)

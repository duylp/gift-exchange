"""Sending email. Modules: `senders` (console for dev, Resend for prod), `messages` (content).

Plain Python: no NiceGUI imports.
"""

from gift_exchange.core.email.messages import game_started_email, login_email
from gift_exchange.core.email.senders import (
    ConsoleSender,
    Email,
    EmailError,
    EmailSender,
    ResendSender,
    make_sender,
    send_each,
)

__all__ = [
    "ConsoleSender",
    "Email",
    "EmailError",
    "EmailSender",
    "ResendSender",
    "game_started_email",
    "login_email",
    "make_sender",
    "send_each",
]

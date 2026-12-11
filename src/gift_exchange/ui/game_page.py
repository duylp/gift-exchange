"""The guessing game page /e/<slug>/game: match each nickname to a real name.

Opens once the organiser closes giftee guesses, and locks when they close the game. Every
participant's card is listed by nickname with their "About you" answers. The player's own
card and their giftee's card are locked (the giftee's shows their giftee guess); the rest
get a dropdown of every participant's real name. One Save button saves the whole game.

Secrecy: participant IDs never reach the browser (the dropdowns send positions, and card
targets stay in server-side closures), and nothing says whether a guess is right.
"""

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import ui

from gift_exchange.core import db
from gift_exchange.ui.dbconn import open_db
from gift_exchange.ui.event_page import RECONNECT_TIMEOUT
from gift_exchange.ui.layout import account_footer, page_frame
from gift_exchange.ui.login import login_url
from gift_exchange.ui.session import current_email

WARN_ON_LEAVE = "window.onbeforeunload = (e) => { e.preventDefault(); return ''; };"
STOP_WARNING = "window.onbeforeunload = null;"


@ui.page("/e/{slug}/game", reconnect_timeout=RECONNECT_TIMEOUT)
def game_page(slug: str, request: Request) -> RedirectResponse | None:
    """The guessing game for one event (participants only, after the draw).

    Args:
        slug: The event's URL slug (case is ignored).
        request: The incoming request (injected by NiceGUI), for the session cookie.
    """
    email = current_email(request)
    if email is None:
        return RedirectResponse(login_url(request.url.path), 303)
    with open_db() as conn:
        try:
            event = db.get_event_by_slug(conn, slug)
        except db.NotFound:
            return RedirectResponse("/", 303)
        giftee = None if event.is_open else db.get_giftee(conn, event.id, email)
        if giftee is None:  # not joined, or no draw yet
            return RedirectResponse(f"/e/{event.slug}", 303)
        if event.game_started:
            cards = db.game_cards(conn, event.id, email)
            options = db.game_options(conn, event.id)
            picks = db.get_game_picks(conn, event.id, email)
            giftee_guess = db.get_my_guess(conn, event.id, email)

    ui.page_title(f"Guessing game · {event.title}")
    with page_frame(theme=event.theme):
        ui.link("← Back to my giftee", f"/e/{event.slug}").classes("text-sm")
        ui.label("🕵️ Guess who's who").classes("text-2xl font-bold")
        if not event.game_started:
            ui.label("The game starts once giftee guesses are closed.")
        else:
            _game(event, email, cards, options, picks, giftee.nickname, giftee_guess)
        account_footer(email)
    return None


def _game(
    event: db.Event,
    email: str,
    cards: list[db.GameCard],
    options: list[db.GuessOption],
    picks: dict[int, int],
    giftee_nickname: str,
    giftee_guess: int | None,
) -> None:
    names = {o.id: o.name for o in options}
    editable = event.game_open
    # Open cards only (not mine, not my giftee's): target ID → picked ID or None.
    draft: dict[int, int | None] = {
        c.target_id: picks.get(c.target_id)
        for c in cards
        if not c.is_me and c.nickname != giftee_nickname
    }
    saved = dict(draft)

    if editable:
        ui.label(
            'Match each nickname to a real name from their "About you" answers. A name can '
            "be used more than once. Scores are revealed at the party!"
        ).classes("text-sm text-gray-600 -mt-2")
    else:
        ui.label("🔒 The game is closed. Scores at the party!").classes("-mt-2")

    pick_labels: dict[int, ui.label] = {}

    def pick_text(target: int) -> str:
        return names.get(draft[target]) or "— pick —"

    with ui.column().classes("w-full gap-0 border rounded-lg"):
        for i, card in enumerate(cards):
            if card.is_me:
                locked = "That's you! 🎉 🔒"
            elif card.nickname == giftee_nickname:
                guess = names.get(giftee_guess)
                locked = f"{guess} (giftee guess) 🔒" if guess else "No giftee guess 🔒"
            else:
                locked = None
            expansion = ui.expansion().classes("w-full" + (" border-t" if i else ""))
            with expansion.add_slot("header"):
                label = _card_header(card.nickname, locked or pick_text(card.target_id))
            if locked is None:
                pick_labels[card.target_id] = label
            with expansion:
                for question, answer in card.about:
                    ui.label(question).classes("text-sm text-gray-500")
                    ui.label(answer or "—").classes("-mt-3 mb-1 whitespace-pre-wrap")
                if locked is None and editable:
                    ui.select(
                        names,
                        label=f"Who is {card.nickname}?",
                        value=draft[card.target_id],
                        clearable=True,
                        on_change=lambda e, t=card.target_id: choose(t, e.value),
                    ).props("outlined dense").classes("w-full mb-2")

    if not editable:
        return

    with ui.row().classes(
        "w-full items-center justify-between no-wrap sticky bottom-0 z-10 bg-white border-t py-2"
    ):
        status = ui.label().classes("text-sm")
        ui.button("Save", on_click=lambda: save())

    def show_status() -> None:
        picked = sum(v is not None for v in draft.values())
        unsaved = draft != saved
        status.text = f"{picked} of {len(draft)} picked" + (" · unsaved" if unsaved else "")

    def choose(target: int, guessed: int | None) -> None:
        was_unsaved = draft != saved
        draft[target] = guessed
        pick_labels[target].text = pick_text(target)
        show_status()
        if (draft != saved) != was_unsaved:
            ui.run_javascript(WARN_ON_LEAVE if draft != saved else STOP_WARNING)

    def save() -> None:
        try:
            with open_db() as conn:
                db.save_game(conn, event.id, email, draft)
        except db.GameClosed as exc:
            ui.notify(f"{exc} Your last saved guesses are kept.", type="negative")
            ui.run_javascript(STOP_WARNING)
            ui.timer(3, lambda: ui.navigate.to(f"/e/{event.slug}/game"), once=True)
            return
        except (db.DbError, ValueError) as exc:
            ui.notify(str(exc), type="negative")
            return
        saved.clear()
        saved.update(draft)
        show_status()
        ui.run_javascript(STOP_WARNING)
        ui.notify("Saved ✓", type="positive")

    show_status()


def _card_header(nickname: str, pick: str) -> ui.label:
    """A card's header row: nickname left, current pick right. Returns the pick label."""
    with ui.row().classes("w-full items-center justify-between no-wrap gap-2"):
        ui.label(nickname).classes("font-semibold")
        return ui.label(pick).classes("text-sm text-gray-600 text-right")

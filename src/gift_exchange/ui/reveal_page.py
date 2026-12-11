"""The party reveal /admin/e/<slug>/reveal: one big card at a time, for a laptop on a TV.

Organisers only, and only after the guessing game is closed. The card on screen is stored
in the database (`events.reveal_step`), so a reload or another device picks up the same
place. Keys: → / Page Down / Space for next, ← / Page Up for back (presenter clickers send
Page Down / Page Up).

Secrecy: this page shows who got whom on purpose, one card at a time, so it is separate
from the admin pages (which never show nicknames) and asks before starting.
"""

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import ui
from nicegui.events import KeyEventArguments

from gift_exchange.core import db
from gift_exchange.ui.admin_page import admin_guard, confirm
from gift_exchange.ui.dbconn import open_db
from gift_exchange.ui.layout import page_frame

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
LONG_LINE = 60  # say/pose answers longer than this are sized by screen height

# The reveal keys must only change the card: stop the browser scrolling the page or
# pressing a focused button (Space), and drop button focus so the next key isn't
# swallowed. Left alone while a dialog (Restart's confirm) is open.
REVEAL_KEYS_SCRIPT = """
<script>
document.addEventListener('keydown', (e) => {
  const keys = ['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', ' '];
  if (!keys.includes(e.key) || document.querySelector('.q-dialog')) return;
  e.preventDefault();
  if (document.activeElement && document.activeElement !== document.body) {
    document.activeElement.blur();
  }
}, true);
</script>
"""


@ui.page("/admin/e/{slug}/reveal")
def reveal_page(slug: str, request: Request) -> RedirectResponse | None:
    """The party reveal for one event. Organisers only.

    Args:
        slug: The event's URL slug (case is ignored).
        request: The incoming request (injected by NiceGUI), for the session cookie.

    Returns:
        A redirect if the visitor isn't a logged-in organiser or the event doesn't
        exist, otherwise None (the page is built).
    """
    if redirect := admin_guard(request):
        return redirect
    with open_db() as conn:
        try:
            event = db.get_event_by_slug(conn, slug)
        except db.NotFound:
            return RedirectResponse("/admin", 303)
    here = f"/admin/e/{event.slug}/reveal"

    ui.page_title(f"Reveal · {event.title}")
    with page_frame("max-w-5xl", theme=event.theme):
        with ui.row().classes("w-full items-center justify-between"):
            ui.link("← Admin", f"/admin/e/{event.slug}").classes("text-sm")
            ui.label(event.title).classes("text-sm text-gray-500")
        if event.game_closed_at is None:
            ui.label("The reveal opens once the guessing game is closed.").classes("text-lg")
            ui.label("Close it on the admin page, just before the reveal.").classes("text-gray-500")
            return None
        if not event.reveal_started:
            _start_button(event, here)
            return None
        _show(event)
    return None


def _start_button(event: db.Event, here: str) -> None:
    async def start() -> None:
        if not await confirm(
            "Start the reveal? This shows who got whom on screen, one gift at a time.",
            "Start reveal",
        ):
            return
        try:
            with open_db() as conn:
                db.start_reveal(conn, event.id)
        except db.DbError as exc:
            ui.notify(str(exc), type="negative")
            return
        ui.navigate.to(here)

    with ui.column().classes("w-full items-center gap-4 py-16"):
        ui.label("🎄 Ready for the reveal?").classes("text-4xl font-bold text-center")
        ui.label("Put this page on the big screen, then start.").classes("text-gray-500")
        ui.button("Start reveal", on_click=start).props("size=lg")


def _show(event: db.Event) -> None:
    """The current card, Back/Next controls, keyboard shortcuts and Restart."""

    def move(by: int) -> None:
        try:
            with open_db() as conn:
                db.move_reveal(conn, event.id, by)
        except db.DbError as exc:
            ui.notify(str(exc), type="negative")
            return
        view.refresh()

    async def restart() -> None:
        if not await confirm("Go back to the first card?", "Restart"):
            return
        try:
            with open_db() as conn:
                db.restart_reveal(conn, event.id)
        except db.DbError as exc:
            ui.notify(str(exc), type="negative")
            return
        view.refresh()

    def on_key(e: KeyEventArguments) -> None:
        if not e.action.keydown:
            return
        if e.key.arrow_right or e.key.page_down or e.key.space:
            move(1)
        elif e.key.arrow_left or e.key.page_up:
            move(-1)

    @ui.refreshable
    def view() -> None:
        with open_db() as conn:
            card = db.reveal_card(conn, event.id)  # fresh from the DB on every refresh
        with ui.column().classes("w-full items-center gap-6 py-10 min-h-[60vh] text-center"):
            _card(card)
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            back = ui.button("← Back", on_click=lambda: move(-1)).props("outline")
            progress = f"Gift {card.gift} of {card.gifts}" if card.gift else ""
            ui.label(progress).classes("text-gray-500")
            nxt = ui.button("Next →", on_click=lambda: move(1))
            if card.step == 0:
                back.disable()
            if card.step == card.total - 1:
                nxt.disable()

    view()
    ui.add_body_html(REVEAL_KEYS_SCRIPT)
    # Buttons aren't ignored: the script above drops their focus instead, so a clicked
    # button (e.g. Restart) can't swallow the clicker's keys.
    ui.keyboard(on_key=on_key, repeating=False, ignore=["input", "textarea"])
    ui.button("Restart", on_click=restart).props("flat dense size=sm").classes(
        "self-end text-gray-400"
    )


def _card(card: db.RevealCard) -> None:
    """Draw one card in big type."""
    big, huge = "text-4xl font-bold", "text-6xl font-extrabold"
    if card.kind == "intro":
        ui.label("🎁 The big reveal 🎁").classes(huge)
        ui.label(f"{card.gifts} gifts. Who got whom?").classes("text-2xl text-gray-600")
        ui.label("Press → to begin").classes("text-gray-400")
    elif card.kind == "turn":
        ui.label(f"🎁 {card.santa}'s turn to give!").classes(big)
        ui.label("Their giftee is…").classes("text-2xl text-gray-600")
        ui.label(f"🎄 {card.nickname} 🎄").classes(huge)
        _answers("About you", card.about)
    elif card.kind == "guess":
        ui.label(f"{card.santa} guessed {card.nickname} is…").classes(big)
        if card.guess:
            ui.label(card.guess).classes(huge)
        else:
            ui.label("…nobody! No guess 🤷").classes("text-4xl text-gray-600")
    elif card.kind == "who":
        ui.label(f"{card.nickname} is…").classes(big)
        ui.label(f"✨ {card.giftee} ✨").classes("text-7xl font-extrabold")
        if card.guess_right:
            verdict = f"✅ {card.santa} got it right!"
        elif card.guess:
            verdict = f"❌ {card.santa} thought it was {card.guess}"
        else:
            verdict = f"{card.santa} didn't guess"
        ui.label(verdict).classes("text-3xl")
        ui.label(f"{card.players_right} of {card.players} guessed {card.nickname} right").classes(
            "text-2xl text-gray-600"
        )
    elif card.kind == "wish":
        ui.label(f"🎤 {card.santa}, tell us about the gift you chose for {card.giftee}!").classes(
            big
        )
        _answers(f"{card.giftee}'s wish gift", card.wish)
    elif card.kind == "handover":
        _lines(f"🎅 {card.santa}, when you hand it over:", card.santa_lines)
        if card.giftee_lines:
            _lines(f"🎁 {card.giftee}, when you receive it:", card.giftee_lines)
    elif card.kind == "standings":
        ui.label(f"📊 Scores after gift {card.gift} of {card.gifts}").classes(big)
        _ranking(card, show_gained=True)
    elif card.kind == "scores":
        ui.label("🕵️ Best detective").classes(huge)
        _ranking(card, show_gained=False)
    elif card.kind == "awards":
        ui.label("🏆 Awards").classes(huge)
        with ui.grid(columns=2).classes("w-full gap-x-10 gap-y-5 text-left"):
            for title, winner, detail in card.awards:
                with ui.column().classes("gap-0"):
                    ui.label(title).classes("text-xl font-semibold text-gray-600")
                    size = "text-2xl" if len(winner) > 24 else "text-3xl"
                    ui.label(winner).classes(f"{size} font-bold")
                    ui.label(detail).classes("text-lg text-gray-500")


def _ranking(card: db.RevealCard, show_gained: bool) -> None:
    """Everyone ranked by score, with medals; optionally what this reveal added."""
    with ui.column().classes("gap-1 items-stretch min-w-[28rem]"):
        for rank, name, score, gained in card.scores:
            with ui.row().classes("w-full items-center no-wrap gap-4 text-2xl"):
                ui.label(f"{MEDALS.get(rank, f'{rank}.')} {name}").classes("grow text-left")
                ui.label(str(score)).classes("font-semibold")
                if show_gained:
                    ui.label(f"+{gained}" if gained else "").classes(
                        "w-12 text-left text-green-700 font-bold"
                    )


def _answers(title: str, pairs: tuple[tuple[str, str], ...]) -> None:
    """Question/answer pairs in two columns, to fit ten on a TV."""
    ui.label(title).classes("text-xl font-semibold text-gray-600 -mb-2")
    with ui.grid(columns=2).classes("w-full gap-x-8 gap-y-3 text-left"):
        for question, answer in pairs:
            with ui.column().classes("gap-0"):
                ui.label(question).classes("text-base text-gray-500")
                ui.label(answer or "—").classes("text-2xl font-semibold whitespace-pre-wrap")


def _lines(title: str, lines: tuple[tuple[str, str], ...]) -> None:
    """A heading and its say/pose lines.

    Answers over `LONG_LINE` characters (the longest live one is about 400) are sized by
    screen height instead, so the card fits a 720p TV and stays big on 1080p.
    """
    ui.label(title).classes("text-4xl font-bold")
    for label, answer in lines:
        text = f"{label}: “{answer}”" if label == "say" else f"{label}: {answer}"
        line = ui.label(text).classes("-mt-3 whitespace-pre-wrap")
        if len(answer) > LONG_LINE:
            line.style("font-size: clamp(1.25rem, 2.8vh, 1.875rem); line-height: 1.3")
        else:
            line.classes("text-3xl")

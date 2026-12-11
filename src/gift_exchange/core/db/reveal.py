"""Party reveal: the organiser walks the room through every gift on a big screen.

The gifts go in chain order: whoever just received gives next, loop by loop (see
`matching.loops`). Each gift takes six cards (see `RevealKind`), ending with the standings
once the gift is handed over; an "intro" card comes first and the final "scores"
ranking and the fun awards last.

Scoring: everyone starts with `POINTS_START` (their own card). When a giftee is revealed,
their Santa gets `POINTS_GIFTEE` for a right giftee guess, and every other player
`POINTS_GAME` for picking them right in the game (a Santa's game pick for their own
giftee is ignored: the giftee guess counts instead).

Match secrecy: this module is, with `matches.get_giftee`, the only code that reads the
`matches` table. It works out the whole sequence but only ever returns the one card on
screen, and only after the organiser closed the guessing game and started the reveal.
Never add a function here that returns more than one card.
"""

import sqlite3
from collections import Counter
from collections.abc import Callable

from gift_exchange.core.db.connection import transaction
from gift_exchange.core.db.errors import RevealNotReady
from gift_exchange.core.db.events import get_event
from gift_exchange.core.db.models import (
    POINTS_GAME,
    POINTS_GIFTEE,
    POINTS_START,
    REVEAL_QUESTIONS,
    Event,
    Participant,
    RevealCard,
    pair_answers,
)
from gift_exchange.core.db.signups import list_participants
from gift_exchange.core.matching import loops


def start_reveal(conn: sqlite3.Connection, event_id: int) -> RevealCard:
    """Start the party reveal on its first card (or keep the current card if started).

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        The card on screen.

    Raises:
        RevealNotReady: If the guessing game isn't closed yet.
        NotFound: If there is no such event.
    """
    with transaction(conn):
        event = get_event(conn, event_id)
        if event.game_closed_at is None:
            raise RevealNotReady("Close the guessing game first.")
        if event.reveal_step is None:
            _set_step(conn, event_id, 0)
    return reveal_card(conn, event_id)


def move_reveal(conn: sqlite3.Connection, event_id: int, by: int) -> RevealCard:
    """Go forward or back through the reveal, staying between the first and last card.

    Args:
        conn: Database connection.
        event_id: The event.
        by: Cards to move: 1 for next, -1 for back. Use `restart_reveal` to go to the start.

    Returns:
        The card now on screen.

    Raises:
        RevealNotReady: If the reveal hasn't been started.
        NotFound: If there is no such event.
    """
    with transaction(conn):
        event = _started(conn, event_id)
        total = len(_cards(conn, event))
        _set_step(conn, event_id, max(0, min(total - 1, event.reveal_step + by)))
    return reveal_card(conn, event_id)


def restart_reveal(conn: sqlite3.Connection, event_id: int) -> RevealCard:
    """Go back to the first card.

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        The first card.

    Raises:
        RevealNotReady: If the reveal hasn't been started.
        NotFound: If there is no such event.
    """
    with transaction(conn):
        _started(conn, event_id)
        _set_step(conn, event_id, 0)
    return reveal_card(conn, event_id)


def reveal_card(conn: sqlite3.Connection, event_id: int) -> RevealCard:
    """The one card on screen now. Never returns any other card.

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        The current card.

    Raises:
        RevealNotReady: If the reveal hasn't been started.
        NotFound: If there is no such event.
    """
    event = _started(conn, event_id)
    cards = _cards(conn, event)
    return cards[min(event.reveal_step, len(cards) - 1)]


def _started(conn: sqlite3.Connection, event_id: int) -> Event:
    event = get_event(conn, event_id)
    if event.reveal_step is None:
        raise RevealNotReady("The reveal hasn't started.")
    return event


def _set_step(conn: sqlite3.Connection, event_id: int, step: int) -> None:
    conn.execute("UPDATE events SET reveal_step = ? WHERE id = ?", (step, event_id))


def _cards(conn: sqlite3.Connection, event: Event) -> list[RevealCard]:
    """Every card of the reveal, in order. Private: callers get one card at a time."""
    people = {p.id: p for p in list_participants(conn, event.id)}
    assignment = {
        r["giver_id"]: r["giftee_id"]
        for r in conn.execute(
            "SELECT giver_id, giftee_id FROM matches WHERE event_id = ? ORDER BY giver_id",
            (event.id,),
        )
    }
    giftee_guesses = {
        r["guesser_id"]: r["guessed_id"]
        for r in conn.execute(
            "SELECT guesser_id, guessed_id FROM guesses WHERE event_id = ?", (event.id,)
        )
    }
    game = {
        (r["guesser_id"], r["target_id"]): r["guessed_id"]
        for r in conn.execute(
            "SELECT guesser_id, target_id, guessed_id FROM game_guesses WHERE event_id = ?",
            (event.id,),
        )
    }

    def pick(player: int, target: int) -> int | None:
        """Who `player` said is behind `target`'s nickname (their giftee guess for their
        own giftee, where a stray game pick is ignored)."""
        if target == player:
            return player  # your own card: always right
        if assignment[player] == target:
            return giftee_guesses.get(player)
        return game.get((player, target))

    gifts = len(assignment)
    total = 1 + 6 * gifts + 2
    cards = [RevealCard("intro", 0, total, gifts)]
    score = dict.fromkeys(people, POINTS_START)

    def add(kind: str, **fields) -> None:
        cards.append(RevealCard(kind, len(cards), total, gifts, **fields))

    def ranked(gained: dict[int, int]) -> tuple[tuple[int, str, int, int], ...]:
        order = sorted(people, key=lambda p: (-score[p], people[p].name.casefold()))
        return tuple(
            (
                1 + sum(score[o] > score[p] for o in people),
                people[p].name,
                score[p],
                gained.get(p, 0),
            )
            for p in order
        )

    gift = 0
    for loop in loops(assignment):
        for santa_id in loop:
            gift += 1
            santa, giftee = people[santa_id], people[assignment[santa_id]]
            about, wish, giftee_reveal = _sections(event, giftee)
            _, _, santa_reveal = _sections(event, santa)
            guessed = giftee_guesses.get(santa.id)
            guess = people[guessed].name if guessed in people else None
            base = {"gift": gift, "santa": santa.name, "giftee": giftee.name}
            add("turn", **base, nickname=giftee.nickname, about=about)
            add("guess", **base, nickname=giftee.nickname, guess=guess)
            right = [p for p in people if p != giftee.id and pick(p, giftee.id) == giftee.id]
            add(
                "who",
                **base,
                nickname=giftee.nickname,
                guess=guess,
                guess_right=guessed == giftee.id,
                players_right=len(right),
                players=len(people) - 1,
            )
            gained = {p: POINTS_GIFTEE if p == santa.id else POINTS_GAME for p in right}
            for p, points in gained.items():
                score[p] += points
            add("wish", **base, nickname=giftee.nickname, wish=wish)
            santa_lines, giftee_lines = _lines(event, giftee_reveal, santa_reveal)
            add("handover", **base, santa_lines=santa_lines, giftee_lines=giftee_lines)
            add("standings", **base, scores=ranked(gained))

    add("scores", scores=ranked({}))
    last = conn.execute(
        "SELECT id FROM participants WHERE event_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
        (event.id,),
    ).fetchone()["id"]
    add("awards", awards=_awards(people, assignment, giftee_guesses, pick, last))
    return cards


def _awards(
    people: dict[int, Participant],
    assignment: dict[int, int],
    giftee_guesses: dict[int, int],
    pick: Callable[[int, int], int | None],
    last: int,
) -> tuple[tuple[str, str, str], ...]:
    """The fun awards for the last card: (title, winner, detail) each.

    An award that doesn't single anyone out (e.g. everyone equally well guessed, or no
    mix-ups at all) is left out. Tied winners share it.
    """
    ids = list(people)
    others = len(ids) - 1  # who can guess any one nickname
    awards = []

    def who(group: list[int], most: int = 3) -> str:
        names = sorted(people[p].name for p in group)
        if len(names) > most:
            return f"{len(names)} people"
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]

    def nicks(group: list[int]) -> str:
        if len(group) > 3:
            return f"{len(group)} nicknames"
        return ", ".join(f"{people[p].nickname} ({people[p].name})" for p in group)

    right = {t: sum(pick(p, t) == t for p in ids if p != t) for t in ids}
    low, high = min(right.values()), max(right.values())
    if low < high:
        hidden = [t for t in ids if right[t] == low]
        seen = "nobody saw through it" if low == 0 else f"only {low} of {others} saw through it"
        awards.append(("🥸 Master of Disguise", nicks(hidden), seen))
        known = [t for t in ids if right[t] == high]
        awards.append(("📖 Open Book", nicks(known), f"{high} of {others} guessed right"))

    wrong = [
        (t, guessed)
        for p in ids
        for t in ids
        if t != p and (guessed := pick(p, t)) is not None and guessed != t
    ]
    suspected = Counter(guessed for _, guessed in wrong)
    if suspected:
        top = max(suspected.values())
        winners = [p for p, count in suspected.items() if count == top]
        times = "once" if top == 1 else f"{top} times"
        awards.append(("🎭 Most Suspected", who(winners), f"picked {times} for someone else"))
    mixed = Counter(frozenset(pair) for pair in wrong)
    if mixed:
        top = max(mixed.values())
        pairs = sorted(
            sorted(people[p].name for p in pair) for pair, n in mixed.items() if n == top
        )
        twins = " · ".join(f"{a} & {b}" for a, b in pairs[:2])
        times = "once" if top == 1 else f"{top} times"
        awards.append(("👯 Twins", twins, f"mixed up with each other {times}"))

    santas = [p for p in ids if giftee_guesses.get(p) == assignment[p]]
    knew = f"{len(santas)} of {len(ids)} Santas guessed their giftee"
    if not santas:
        intuition = "Nobody 🙈"
    elif len(santas) == len(ids):
        intuition = "Everyone! 🎉"
    else:
        intuition = who(santas, most=5)
    awards.append(("🎯 Santa's Intuition", intuition, knew))
    awards.append(("🐢 Fashionably Late", people[last].name, "last to sign up"))
    return tuple(awards)


def _sections(event: Event, person: Participant) -> tuple[tuple[tuple[str, str], ...], ...]:
    """A person's (about, wish, reveal) (question, answer) pairs."""
    return tuple(pairs for _, pairs in pair_answers(event.sections, person.answers))


def _lines(
    event: Event,
    giftee_reveal: tuple[tuple[str, str], ...],
    santa_reveal: tuple[tuple[str, str], ...],
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """(lines for the Santa, lines for the giftee) at the handover.

    With the standard reveal questions, the giftee's first two answers say what their
    Santa should say and do, and the Santa's last two what their giftee should. Otherwise
    the giftee's reveal answers are shown with their questions.
    """
    if event.sections[2].questions != REVEAL_QUESTIONS:
        return giftee_reveal, ()

    def answers(pairs: tuple[tuple[str, str], ...]) -> list[str]:
        return [a for _, a in pairs] + [""] * (4 - len(pairs))  # pad a short row

    labels = ("say", "pose")
    santa_lines = tuple(zip(labels, answers(giftee_reveal)[:2], strict=True))
    giftee_lines = tuple(zip(labels, answers(santa_reveal)[2:4], strict=True))
    return santa_lines, giftee_lines

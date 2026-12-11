"""Guessing game: once giftee guessing is closed, everyone guesses which participant (by
real name) is behind each nickname, from the "About you" answers. The organiser closes the
game just before the party reveal.

Match secrecy: nothing here reads the `matches` table or checks a guess against it. Any
participant is a valid guess for any other nickname, and saving never says whether a guess
is right. The page uses `get_giftee` to lock the giftee's card; scoring comes with the
reveal page.
"""

import sqlite3
from collections.abc import Mapping

from gift_exchange.core.db.connection import transaction
from gift_exchange.core.db.errors import GameClosed, NotFound
from gift_exchange.core.db.events import get_event
from gift_exchange.core.db.models import (
    PARTICIPANT_SELECT,
    Event,
    GameCard,
    GuessOption,
    pair_answers,
    participant_from_row,
)
from gift_exchange.core.db.signups import get_participant


def game_cards(conn: sqlite3.Connection, event_id: int, email: str) -> list[GameCard]:
    """Every participant's nickname and "About you" answers, as one player sees them.

    Args:
        conn: Database connection.
        event_id: The event.
        email: The signed-in player's email (case and surrounding spaces are ignored).

    Returns:
        One card per participant, the player's own included, sorted by nickname (never
        by anything that could hint at who is who, such as join order).

    Raises:
        NotFound: If this email hasn't joined the event.
    """
    event = get_event(conn, event_id)
    me = get_participant(conn, event_id, email)
    rows = conn.execute(
        f"{PARTICIPANT_SELECT} WHERE p.event_id = ? ORDER BY p.nickname COLLATE NOCASE, p.id",
        (event_id,),
    )
    cards = []
    for person in map(participant_from_row, rows):
        about = next(
            pairs
            for section, pairs in pair_answers(event.sections, person.answers)
            if section.kind == "about"
        )
        cards.append(GameCard(person.id, person.nickname, about, person.id == me.id))
    return cards


def game_options(conn: sqlite3.Connection, event_id: int) -> list[GuessOption]:
    """Who can be picked for a nickname: every participant, by real name.

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        Every participant's ID and real name (the player included), sorted by name.
    """
    rows = conn.execute(
        "SELECT id, name FROM participants WHERE event_id = ? ORDER BY name COLLATE NOCASE, id",
        (event_id,),
    )
    return [GuessOption(r["id"], r["name"]) for r in rows]


def get_game_picks(conn: sqlite3.Connection, event_id: int, email: str) -> dict[int, int]:
    """This player's saved game guesses.

    Args:
        conn: Database connection.
        event_id: The event.
        email: The signed-in player's email (case and surrounding spaces are ignored).

    Returns:
        {target participant ID: guessed participant ID} for each nickname they picked
        (empty if they haven't played or haven't joined).
    """
    rows = conn.execute(
        "SELECT g.target_id, g.guessed_id FROM game_guesses AS g "
        "JOIN participants AS me ON me.id = g.guesser_id "
        "WHERE me.event_id = ? AND me.email = ?",
        (event_id, email.strip().lower()),
    )
    return {r["target_id"]: r["guessed_id"] for r in rows}


def save_game(
    conn: sqlite3.Connection, event_id: int, email: str, picks: Mapping[int, int | None]
) -> None:
    """Save the player's whole game, replacing what they saved before.

    Never checks a guess against the matches: any participant is accepted for any other
    nickname, and the same name can be picked several times. That includes the player's
    giftee, whose card the page locks to their giftee guess (core can't tell which card
    it is without reading the matches): scoring must ignore a game pick for the giftee.

    Args:
        conn: Database connection.
        event_id: The event.
        email: The signed-in player's email (case and surrounding spaces are ignored).
        picks: {target participant ID: guessed participant ID, or None for blank}. Targets
            left out are cleared too.

    Raises:
        GameClosed: If the game isn't open.
        NotFound: If this email hasn't joined the event, or a target or guess isn't in it.
        ValueError: If a pick is for the player's own nickname.
    """
    with transaction(conn):
        _check_game_open(get_event(conn, event_id))
        me = get_participant(conn, event_id, email)
        members = {
            r["id"]
            for r in conn.execute("SELECT id FROM participants WHERE event_id = ?", (event_id,))
        }
        if me.id in picks:
            raise ValueError("Your own nickname needs no guess.")
        chosen = {target: guessed for target, guessed in picks.items() if guessed is not None}
        if not set(picks) <= members or not set(chosen.values()) <= members:
            raise NotFound("That person isn't in this event.")
        conn.execute("DELETE FROM game_guesses WHERE guesser_id = ?", (me.id,))
        conn.executemany(
            "INSERT INTO game_guesses (event_id, guesser_id, target_id, guessed_id) "
            "VALUES (?, ?, ?, ?)",
            [(event_id, me.id, target, guessed) for target, guessed in chosen.items()],
        )


def game_progress(
    conn: sqlite3.Connection, event_id: int, email: str, giftee_nickname: str
) -> tuple[int, int]:
    """How many of their open cards this player has picked a name for.

    Args:
        conn: Database connection.
        event_id: The event.
        email: The signed-in player's email.
        giftee_nickname: Their giftee's nickname (from `get_giftee`): that card is locked
            to their giftee guess, so it isn't counted. Their own card isn't either.

    Returns:
        (picked, total): open cards with a saved pick, and the number of open cards.

    Raises:
        NotFound: If this email hasn't joined the event.
    """
    cards = game_cards(conn, event_id, email)
    locked = {c.target_id for c in cards if c.is_me or c.nickname == giftee_nickname}
    picks = get_game_picks(conn, event_id, email)
    return len(set(picks) - locked), len(cards) - len(locked)


def count_finished_players(conn: sqlite3.Connection, event_id: int) -> int:
    """How many people have picked a name for every card they can (organiser view: a
    number only).

    A player has one card per other participant except their giftee's, which shows their
    giftee guess instead; the game page never saves a pick for it. So a finished player
    has (participants - 2) saved picks.

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        The number of participants with every open card picked.
    """
    return conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT guesser_id FROM game_guesses WHERE event_id = ?
            GROUP BY guesser_id
            HAVING COUNT(*) >= (SELECT COUNT(*) FROM participants WHERE event_id = ?) - 2
        )
        """,
        (event_id, event_id),
    ).fetchone()[0]


def close_game(conn: sqlite3.Connection, event_id: int) -> Event:
    """Close the guessing game for good (the organiser does this just before the reveal).

    Args:
        conn: Database connection.
        event_id: The event.

    Returns:
        The updated event.

    Raises:
        GameClosed: If the game isn't open (not started yet, or already closed).
        NotFound: If there is no such event.
    """
    with transaction(conn):
        _check_game_open(get_event(conn, event_id))
        conn.execute(
            "UPDATE events SET game_closed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (event_id,),
        )
    return get_event(conn, event_id)


def _check_game_open(event: Event) -> None:
    if not event.game_started:
        raise GameClosed("The game starts once giftee guesses are closed.")
    if not event.game_open:
        raise GameClosed("The game is closed.")

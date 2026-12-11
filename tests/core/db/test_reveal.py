import itertools
import random
import sqlite3

import pytest
from sqlite_migrate import apply_migrations

from gift_exchange.core import db as q

SECTIONS = q.make_sections(["Hobby?"], ["Colour?"])
NAMES = ["Ann", "Bob", "Cat", "Dan", "Eve"]


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = q.connect(":memory:")
    apply_migrations(c, q.MIGRATIONS_DIR)
    return c


def setup_event(conn: sqlite3.Connection, seed: int = 1) -> q.Event:
    """5 people, matched with a seeded draw, giftee guessing and the game closed."""
    event = q.create_event(conn, "xmas", "Xmas", 30, SECTIONS)
    for name in NAMES:
        low = name.lower()
        q.join_event(
            conn,
            event.id,
            f"{low}@x.com",
            name,
            f"{low}-nick",
            [f"{low} hobby", f"{low} colour", f"{low} says", f"{low} poses", "say!", "pose!"],
        )
    q.run_matching(conn, event.id, random.Random(seed))
    q.close_guessing(conn, event.id)
    return q.close_game(conn, event.id)


def walk(conn: sqlite3.Connection, event: q.Event) -> list[q.RevealCard]:
    """Every card, by pressing Next from the start (the only way to see them all)."""
    cards = [q.start_reveal(conn, event.id)]
    while cards[-1].step < cards[-1].total - 1:
        cards.append(q.move_reveal(conn, event.id, 1))
    return cards


def test_reveal_needs_the_game_closed(conn: sqlite3.Connection) -> None:
    event = q.create_event(conn, "xmas", "Xmas", 30, SECTIONS)
    with pytest.raises(q.RevealNotReady, match="guessing game"):
        q.start_reveal(conn, event.id)
    with pytest.raises(q.RevealNotReady, match="hasn't started"):
        q.reveal_card(conn, event.id)
    with pytest.raises(q.RevealNotReady):
        q.move_reveal(conn, event.id, 1)
    with pytest.raises(sqlite3.IntegrityError, match="after the guessing game"):
        conn.execute("UPDATE events SET reveal_step = 0 WHERE id = ?", (event.id,))


@pytest.mark.parametrize("seed", range(6))  # different draws: one loop or several
def test_sequence_walks_every_gift_in_chain_order(conn: sqlite3.Connection, seed: int) -> None:
    cards = walk(conn, setup_event(conn, seed))
    assert [c.step for c in cards] == list(range(len(cards)))
    assert {c.total for c in cards} == {len(cards)}
    assert cards[0].kind == "intro" and cards[-1].kind == "scores"
    gifts = [c for c in cards if c.gift is not None]
    per_gift = ["turn", "guess", "who", "standings", "wish", "handover"]
    assert [c.kind for c in gifts] == per_gift * 5
    assert [c.gift for c in gifts] == [g for g in range(1, 6) for _ in per_gift]
    assert len(cards) == 1 + 6 * 5 + 1  # no loop cards
    who = [c for c in cards if c.kind == "who"]
    assert sorted(c.santa for c in who) == sorted(c.giftee for c in who) == NAMES
    assert all(c.santa != c.giftee for c in who)
    # Chain: within a loop the receiver gives next. When a loop closes (the giftee is
    # whoever started it), the next gift starts a new loop with someone who hasn't given.
    loop_start, given = who[0].santa, {who[0].santa}
    for before, after in itertools.pairwise(who):
        if before.giftee == loop_start:  # loop closed
            assert after.santa not in given
            loop_start = after.santa
        else:
            assert after.santa == before.giftee
        given.add(after.santa)
    assert who[-1].giftee == loop_start


def test_cards_show_the_right_sections(conn: sqlite3.Connection) -> None:
    cards = walk(conn, setup_event(conn))
    for card in cards:
        if card.kind == "turn":
            low = card.giftee.lower()
            assert card.nickname == f"{low}-nick"
            assert card.about == (("Hobby?", f"{low} hobby"),)
            assert not card.wish
        if card.kind == "wish":
            assert card.wish == (("Colour?", f"{card.giftee.lower()} colour"),)
        if card.kind == "handover":
            # The giftee wrote what their Santa says and does; the Santa wrote the giftee's.
            g = card.giftee.lower()
            assert card.santa_lines == (("say", f"{g} says"), ("pose", f"{g} poses"))
            assert card.giftee_lines == (("say", "say!"), ("pose", "pose!"))
        if card.kind in ("turn", "guess"):
            assert card.santa and card.nickname


def test_move_stays_in_bounds_and_survives_restart(conn: sqlite3.Connection) -> None:
    event = setup_event(conn)
    first = q.start_reveal(conn, event.id)
    assert q.move_reveal(conn, event.id, -1).step == 0
    q.move_reveal(conn, event.id, 3)
    assert q.start_reveal(conn, event.id).step == 3  # starting again keeps the place
    assert q.reveal_card(conn, event.id).step == 3
    assert q.move_reveal(conn, event.id, 999).step == first.total - 1
    assert q.move_reveal(conn, event.id, 1).step == first.total - 1
    assert q.restart_reveal(conn, event.id) == first


def test_guesses_and_scores(conn: sqlite3.Connection) -> None:
    event = q.create_event(conn, "xmas", "Xmas", 30, SECTIONS)
    people = {
        n: q.join_event(conn, event.id, f"{n}@x.com", n.title(), n, ["h", "c", *"abcd"])
        for n in ("ann", "bob", "cat", "dan")
    }
    q.run_matching(conn, event.id, random.Random(3))
    giftee_of = {
        n: next(
            p
            for p in people.values()
            if p.nickname == q.get_giftee(conn, event.id, f"{n}@x.com").nickname
        )
        for n in people
    }
    ann, bob = people["ann"], people["bob"]
    # Ann: giftee guess right, and every game pick right (one stray pick for her giftee,
    # set wrong, must be ignored). Bob: giftee guess wrong, no game picks.
    q.save_guess(conn, event.id, ann.email, giftee_of["ann"].id)
    wrong = next(p for p in people.values() if p.id not in (bob.id, giftee_of["bob"].id))
    q.save_guess(conn, event.id, bob.email, wrong.id)
    q.close_guessing(conn, event.id)
    picks = {p.id: p.id for p in people.values() if p.id != ann.id}
    picks[giftee_of["ann"].id] = ann.id  # stray, wrong pick for her own giftee
    q.save_game(conn, event.id, ann.email, picks)
    q.close_game(conn, event.id)

    cards = walk(conn, event)
    final = cards[-1]
    assert final.kind == "scores"
    assert final.max_score == q.POINTS_START + q.POINTS_GIFTEE + q.POINTS_GAME * 2 == 6
    by_name = {name: (rank, score) for rank, name, score, _ in final.scores}
    assert by_name["Ann"] == (1, 1 + 3 + 2)  # own card + giftee guess + 2 game picks
    assert by_name["Bob"] == (2, 1)  # own card only
    assert by_name["Cat"] == by_name["Dan"] == (2, 1)  # ties share a rank
    assert [name for _, name, _, _ in final.scores] == ["Ann", "Bob", "Cat", "Dan"]
    assert all(gained == 0 for *_, gained in final.scores)

    who = {c.santa: c for c in cards if c.kind == "who"}
    assert who["Ann"].guess == giftee_of["ann"].name and who["Ann"].guess_right
    assert who["Bob"].guess == wrong.name and not who["Bob"].guess_right
    assert who["Cat"].guess is None and not who["Cat"].guess_right
    # Ann's giftee: only Ann (by her giftee guess) got them right; her stray game pick
    # doesn't count against or for anyone else.
    assert (who["Ann"].players_right, who["Ann"].players) == (1, 3)

    # Standings after each reveal: points arrive as each giftee is revealed and add up
    # to the final scores. Ann's giftee earns her 3; every other giftee but herself 1.
    standings = [c for c in cards if c.kind == "standings"]
    assert len(standings) == 4
    running = dict.fromkeys(by_name, 1)
    for card in standings:
        gained = {name: g for _, name, _, g in card.scores if g}
        if card.santa == "Ann":
            assert gained == {"Ann": 3}
        elif card.giftee == "Ann":
            assert gained == {}  # nobody picked Ann for her own nickname
        else:
            assert gained == {"Ann": 1}
        for name, g in gained.items():
            running[name] += g
        assert {name: s for _, name, s, _ in card.scores} == running
    assert running == {name: s for name, (_, s) in by_name.items()}

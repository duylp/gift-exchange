import json
import random
import re
import sqlite3

import pytest
from sqlite_migrate import apply_migrations

from gift_exchange.core import db as q
from gift_exchange.core.db.models import decode_sections
from gift_exchange.core.matching import MatchingError, Verdict

QUESTIONS = q.make_sections(["Hobbies?"], ["Favourite colour?"])
REVEAL = ["Ho ho!", "Wave", "Thanks!", "Bow"]


def answers(about: str, wish: str) -> list[str]:
    """One answer per QUESTIONS question: about, wish, then the 4 reveal answers."""
    return [about, wish, *REVEAL]


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = q.connect(":memory:")
    apply_migrations(c, q.MIGRATIONS_DIR)
    return c


@pytest.fixture
def event(conn: sqlite3.Connection) -> q.Event:
    return q.create_event(conn, "xmas-2026", "Xmas 2026", 30, QUESTIONS)


def signup(conn: sqlite3.Connection, event: q.Event, who: str) -> q.Participant:
    return q.join_event(
        conn, event.id, f"{who}@example.com", who.title(), f"{who}-nick", answers("a", "b")
    )


# --- events -----------------------------------------------------------------------------


def test_create_and_get_event(conn: sqlite3.Connection) -> None:
    e = q.create_event(conn, "xmas-2026", " Xmas ", 30, QUESTIONS)
    assert e.title == "Xmas" and e.is_open
    assert e.sections == QUESTIONS
    assert e.questions == ("Hobbies?", "Favourite colour?", *q.REVEAL_QUESTIONS)
    assert q.get_event_by_slug(conn, "xmas-2026") == e
    assert q.list_events(conn) == [e]


def test_slug_taken(conn: sqlite3.Connection, event: q.Event) -> None:
    with pytest.raises(q.SlugTaken):
        q.create_event(conn, "xmas-2026", "Again", 30, QUESTIONS)


@pytest.mark.parametrize(
    ("slug", "title", "budget"),
    [("Bad Slug", "T", 30), ("ok", "", 30), ("ok", "T", 0), ("ok", "T", 10**19)],
)
def test_invalid_event(conn: sqlite3.Connection, slug: str, title: str, budget: int) -> None:
    with pytest.raises(ValueError):
        q.create_event(conn, slug, title, budget, QUESTIONS)


def test_update_event_budget_limit(conn: sqlite3.Connection, event: q.Event) -> None:
    with pytest.raises(ValueError, match="budget"):
        q.update_event(conn, event.id, "T", 10**19, None)
    assert q.update_event(conn, event.id, "T", 10_000, None).budget == 10_000


def test_event_not_found(conn: sqlite3.Connection) -> None:
    with pytest.raises(q.NotFound):
        q.get_event_by_slug(conn, "nope")
    with pytest.raises(q.NotFound):
        q.update_event(conn, 999, "T", 30, None)


def test_update_event_questions_locked_after_signup(
    conn: sqlite3.Connection, event: q.Event
) -> None:
    q.update_event(conn, event.id, "New title", 40, q.make_sections(["Only one?"], ["Two?"]))
    signup(conn, event, "ann")
    # Same questions + other changes: fine.
    e = q.update_event(conn, event.id, "Newer", 50, q.make_sections(["Only one?"], ["Two?"]))
    assert (e.title, e.budget) == ("Newer", 50)
    with pytest.raises(q.QuestionsLocked):
        q.update_event(conn, event.id, "Newer", 50, q.make_sections(["Changed?"], ["Two?"]))


def test_event_theme(conn: sqlite3.Connection, event: q.Event) -> None:
    assert event.theme == q.DEFAULT_THEME == "christmas"
    e = q.create_event(conn, "xmas-2027", "Xmas 2027", 30, QUESTIONS, theme="christmas")
    assert e.theme == "christmas"
    assert q.update_event(conn, e.id, "Xmas", 30, None).theme == "christmas"  # None keeps it
    assert q.update_event(conn, e.id, "Xmas", 30, None, theme="plain").theme == "plain"
    with pytest.raises(ValueError, match="theme"):
        q.create_event(conn, "bad", "Bad", 30, QUESTIONS, theme="nope")
    with pytest.raises(ValueError, match="theme"):
        q.update_event(conn, e.id, "Xmas", 30, None, theme="nope")


# --- sign-ups --------------------------------------------------------------------------


def test_join_normalises_and_returns_participant(conn: sqlite3.Connection, event: q.Event) -> None:
    p = q.join_event(
        conn, event.id, " Ann@Example.COM ", " Ann Tan ", " Rudolph ", [" ski ", "red", *REVEAL]
    )
    assert (p.name, p.nickname, p.answers, p.email) == (
        "Ann Tan",
        "Rudolph",
        ("ski", "red", *REVEAL),
        "ann@example.com",
    )
    assert q.get_participant(conn, event.id, "ANN@example.com") == p


def test_join_errors(conn: sqlite3.Connection, event: q.Event) -> None:
    ann = signup(conn, event, "ann")
    bob = "bob@example.com"
    with pytest.raises(q.AlreadyJoined):
        q.join_event(conn, event.id, "ANN@example.com", "Ann", "other", answers("a", "b"))
    with pytest.raises(q.NicknameTaken):
        q.join_event(conn, event.id, bob, "Bob", "ANN-NICK", answers("a", "b"))
    with pytest.raises(ValueError, match="answers"):
        q.join_event(conn, event.id, bob, "Bob", "bob", ["only one"])
    with pytest.raises(ValueError, match="name"):
        q.join_event(conn, event.id, bob, "  ", "bob", answers("a", "b"))
    with pytest.raises(ValueError, match="email"):
        q.join_event(conn, event.id, "not-an-email", "Bob", "bob", answers("a", "b"))
    with pytest.raises(q.NotFound):
        q.join_event(conn, 999, bob, "Bob", "bob", answers("a", "b"))
    # Failed joins changed nothing.
    assert [p.id for p in q.list_participants(conn, event.id)] == [ann.id]
    assert not conn.in_transaction


def test_signup_refused_if_questions_changed(conn: sqlite3.Connection, event: q.Event) -> None:
    shown = event.sections
    # The organiser reorders the questions while the form is open (allowed: nobody joined).
    q.update_event(
        conn, event.id, event.title, 30, q.make_sections(["Favourite colour?"], ["Hobbies?"])
    )
    with pytest.raises(q.QuestionsChanged):
        q.join_event(
            conn,
            event.id,
            "ann@example.com",
            "Ann",
            "ann",
            answers("ski", "red"),
            shown_sections=shown,
        )
    assert q.list_participants(conn, event.id) == []
    # A form built from the current questions is accepted.
    current = q.get_event(conn, event.id).sections
    p = q.join_event(
        conn,
        event.id,
        "ann@example.com",
        "Ann",
        "ann",
        answers("red", "ski"),
        shown_sections=current,
    )
    assert p.answers == tuple(answers("red", "ski"))
    with pytest.raises(q.QuestionsChanged):
        q.update_signup(
            conn, event.id, p.email, "Ann", "ann", answers("a", "b"), shown_sections=shown
        )


def test_update_signup(conn: sqlite3.Connection, event: q.Event) -> None:
    ann = signup(conn, event, "ann")
    p = q.update_signup(conn, event.id, ann.email, "Ann T", "Comet", answers("x", "y"))
    assert (p.id, p.name, p.nickname, p.answers) == (
        ann.id,
        "Ann T",
        "Comet",
        tuple(answers("x", "y")),
    )
    with pytest.raises(q.NotFound):
        q.update_signup(conn, event.id, "zed@example.com", "Zed", "zed", answers("a", "b"))
    assert not conn.in_transaction


def test_remove_participant(conn: sqlite3.Connection, event: q.Event) -> None:
    ann, bob = signup(conn, event, "ann"), signup(conn, event, "bob")
    q.add_exclusion(conn, event.id, ann.id, bob.id)
    q.remove_participant(conn, ann.id)
    assert [p.id for p in q.list_participants(conn, event.id)] == [bob.id]
    assert q.list_exclusions(conn, event.id) == []


# --- exclusions -------------------------------------------------------------------------


def test_exclusions_are_unordered_and_idempotent(conn: sqlite3.Connection, event: q.Event) -> None:
    ann, bob = signup(conn, event, "ann"), signup(conn, event, "bob")
    q.add_exclusion(conn, event.id, bob.id, ann.id)
    q.add_exclusion(conn, event.id, ann.id, bob.id)
    assert q.list_exclusions(conn, event.id) == [(ann.id, bob.id)]
    q.remove_exclusion(conn, event.id, bob.id, ann.id)
    assert q.list_exclusions(conn, event.id) == []


def test_exclusion_errors(conn: sqlite3.Connection, event: q.Event) -> None:
    ann = signup(conn, event, "ann")
    with pytest.raises(ValueError, match="different"):
        q.add_exclusion(conn, event.id, ann.id, ann.id)
    other = q.create_event(conn, "other", "Other", 10, q.make_sections(["a?"], ["b?"]))
    zed = signup(conn, other, "zed")
    with pytest.raises(ValueError, match="this event"):
        q.add_exclusion(conn, event.id, ann.id, zed.id)


# --- matching ---------------------------------------------------------------------------


def test_feasibility(conn: sqlite3.Connection, event: q.Event) -> None:
    a, b, _ = (signup(conn, event, n) for n in ("ann", "bob", "cat"))
    assert q.event_feasibility(conn, event.id).verdict is Verdict.GUARANTEED
    q.add_exclusion(conn, event.id, a.id, b.id)
    feas = q.event_feasibility(conn, event.id)
    assert feas.verdict is Verdict.IMPOSSIBLE and set(feas.stuck) == {a.id, b.id}


def test_full_flow(conn: sqlite3.Connection, event: q.Event) -> None:
    people = [signup(conn, event, n) for n in ("ann", "bob", "cat", "dan", "eve", "fay")]
    q.add_exclusion(conn, event.id, people[0].id, people[1].id)

    assert q.get_giftee(conn, event.id, people[0].email) is None  # not matched yet
    assert q.run_matching(conn, event.id, random.Random(1)) == 6

    event = q.get_event(conn, event.id)
    assert event.status == "matched" and event.matched_at
    nicknames = {p.nickname for p in people}
    received = []
    for p in people:
        g = q.get_giftee(conn, event.id, p.email)
        assert g is not None and g.nickname != p.nickname and g.budget == 30
        assert g.clues == (
            ("About you", (("Hobbies?", "a"),)),
            ("Your wish gift", (("Favourite colour?", "b"),)),
        )
        received.append(g.nickname)
    assert sorted(received) == sorted(nicknames)  # everyone receives exactly once
    # The excluded pair never gives to each other.
    assert q.get_giftee(conn, event.id, people[0].email).nickname != people[1].nickname
    assert q.get_giftee(conn, event.id, people[1].email).nickname != people[0].nickname


def test_after_matching_everything_is_closed(conn: sqlite3.Connection, event: q.Event) -> None:
    a, b, _ = (signup(conn, event, n) for n in ("ann", "bob", "cat"))
    q.run_matching(conn, event.id)
    with pytest.raises(q.EventClosed):
        q.run_matching(conn, event.id)
    with pytest.raises(q.EventClosed):
        signup(conn, event, "late")
    with pytest.raises(q.EventClosed):
        q.update_signup(conn, event.id, a.email, "Ann", "new", answers("a", "b"))
    with pytest.raises(q.EventClosed):
        q.remove_participant(conn, a.id)
    with pytest.raises(q.EventClosed):
        q.add_exclusion(conn, event.id, a.id, b.id)
    with pytest.raises(q.EventClosed):
        q.remove_exclusion(conn, event.id, a.id, b.id)


def test_impossible_matching_saves_nothing(conn: sqlite3.Connection, event: q.Event) -> None:
    a, b, _ = (signup(conn, event, n) for n in ("ann", "bob", "cat"))
    q.add_exclusion(conn, event.id, a.id, b.id)
    with pytest.raises(MatchingError) as exc:
        q.run_matching(conn, event.id)
    assert set(exc.value.people) == {a.id, b.id}
    assert q.get_event(conn, event.id).is_open
    assert conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0
    assert not conn.in_transaction


def test_get_giftee_for_non_participant_is_none(conn: sqlite3.Connection, event: q.Event) -> None:
    for n in ("ann", "bob", "cat"):
        signup(conn, event, n)
    q.run_matching(conn, event.id)
    assert q.get_giftee(conn, event.id, "out@example.com") is None


READS_MATCHES = re.compile(r"\b(from|join)\s+[\"`\[]?matches\b", re.IGNORECASE)


def test_only_get_giftee_reads_matches() -> None:
    # Secrecy guard: no Python code in the app except get_giftee and the party reveal (one
    # card at a time) may read the matches table.
    # Scans every module under src/ as whole text (queries may span lines), ignoring case
    # and identifier quotes, for FROM/JOIN matches.
    from pathlib import Path

    import gift_exchange

    src = Path(gift_exchange.__file__).parent.parent
    readers = [
        (str(path.relative_to(src)), m.group(0))
        for path in sorted(src.rglob("*.py"))
        for m in READS_MATCHES.finditer(path.read_text())
    ]
    assert readers == [
        ("gift_exchange/core/db/matches.py", "JOIN matches"),
        ("gift_exchange/core/db/reveal.py", "FROM matches"),
    ]


def test_secrecy_guard_catches_other_spellings() -> None:
    for sql in ("select * from matches", "SELECT *\nFROM\n    matches", 'FROM "matches"'):
        assert READS_MATCHES.search(sql), sql


# --- review fixes -------------------------------------------------------------------


def test_failed_commit_rolls_back_and_connection_stays_usable(conn: sqlite3.Connection) -> None:
    # A deferred foreign key is only checked at COMMIT, so COMMIT itself fails.
    conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE child (p INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)"
    )
    with pytest.raises(sqlite3.IntegrityError), q.transaction(conn):
        conn.execute("INSERT INTO child VALUES (42)")
    assert not conn.in_transaction
    assert conn.execute("SELECT COUNT(*) FROM child").fetchone()[0] == 0
    with q.transaction(conn):  # next transaction works
        conn.execute("INSERT INTO parent VALUES (1)")


def test_budget_fixed_after_match_but_title_editable(
    conn: sqlite3.Connection, event: q.Event
) -> None:
    for n in ("ann", "bob", "cat"):
        signup(conn, event, n)
    q.run_matching(conn, event.id)
    with pytest.raises(q.EventClosed, match="budget"):
        q.update_event(conn, event.id, event.title, 999, QUESTIONS)
    renamed = q.update_event(conn, event.id, "Renamed", event.budget, QUESTIONS, "christmas")
    assert (renamed.title, renamed.budget, renamed.theme) == ("Renamed", 30, "christmas")
    kept = q.update_event(conn, event.id, "Again", event.budget, None)  # None keeps sections
    assert (kept.title, kept.sections) == ("Again", event.sections)


def test_delete_event_is_soft(conn: sqlite3.Connection, event: q.Event) -> None:
    a, b, _ = (signup(conn, event, n) for n in ("ann", "bob", "cat"))
    q.add_exclusion(conn, event.id, a.id, b.id)
    other = q.create_event(conn, "other", "Other", 10, q.make_sections(["a?"], ["b?"]))
    signup(conn, other, "ann")  # same person in another event
    q.delete_event(conn, event.id)
    # Gone from the app ...
    with pytest.raises(q.NotFound):
        q.get_event(conn, event.id)
    with pytest.raises(q.NotFound):
        q.get_event_by_slug(conn, event.slug)
    with pytest.raises(q.NotFound):
        q.update_event(conn, event.id, "T", 30, None)
    with pytest.raises(q.NotFound):
        q.join_event(conn, event.id, "dan@example.com", "Dan", "dan", answers("a", "b"))
    with pytest.raises(q.NotFound):
        q.run_matching(conn, event.id)
    assert q.list_events(conn) == [other]
    assert q.list_events_joined_by(conn, "ann@example.com") == [other]
    # ... but nothing is erased, and setting deleted_at back to NULL restores it.
    assert len(q.list_participants(conn, event.id)) == 3
    assert len(q.list_exclusions(conn, event.id)) == 1
    with pytest.raises(q.SlugTaken, match="deleted"):
        q.create_event(conn, event.slug, "Again", 30, QUESTIONS)
    q.delete_event(conn, event.id)  # already deleted: no-op
    q.delete_event(conn, 999)  # missing: no-op
    conn.execute("UPDATE events SET deleted_at = NULL WHERE id = ?", (event.id,))
    assert q.get_event(conn, event.id) == event


def test_matched_event_cannot_be_deleted(conn: sqlite3.Connection, event: q.Event) -> None:
    for n in ("ann", "bob", "cat"):
        signup(conn, event, n)
    q.run_matching(conn, event.id)
    with pytest.raises(q.EventClosed):
        q.delete_event(conn, event.id)


def test_count_participants(conn: sqlite3.Connection, event: q.Event) -> None:
    assert q.count_participants(conn, event.id) == 0
    signup(conn, event, "ann")
    signup(conn, event, "bob")
    assert q.count_participants(conn, event.id) == 2


def test_list_events_joined_by(conn: sqlite3.Connection, event: q.Event) -> None:
    other = q.create_event(conn, "other", "Other", 10, q.make_sections(["a?"], ["b?"]))
    q.create_event(conn, "not-joined", "Not joined", 10, QUESTIONS)
    signup(conn, event, "ann")
    signup(conn, other, "ann")
    signup(conn, event, "bob")
    assert [e.slug for e in q.list_events_joined_by(conn, " ANN@example.com ")] == [
        "other",
        "xmas-2026",
    ]
    assert [e.slug for e in q.list_events_joined_by(conn, "bob@example.com")] == ["xmas-2026"]
    assert q.list_events_joined_by(conn, "nobody@example.com") == []


def test_get_event_by_slug_ignores_case(conn: sqlite3.Connection, event: q.Event) -> None:
    assert q.get_event_by_slug(conn, " Xmas-2026 ").id == event.id


def test_make_sections_cleans_and_adds_the_fixed_reveal() -> None:
    sections = q.make_sections([" Hobbies? ", "", "  ", "Colour?"], ["Size?"])
    assert sections == (
        q.Section("about", ("Hobbies?", "Colour?")),
        q.Section("wish", ("Size?",)),
        q.Section("reveal", q.REVEAL_QUESTIONS),
    )
    assert [s.title for s in sections] == [
        "About you",
        "Your wish gift",
        "Reveal (hidden from your Santa) 🤫",
    ]
    assert [s.hidden for s in sections] == [False, False, True]


@pytest.mark.parametrize("about, wish", [([], ["Size?"]), (["Hobbies?"], ["  "])])
def test_make_sections_needs_about_and_wish_questions(about: list[str], wish: list[str]) -> None:
    with pytest.raises(ValueError, match="at least one question"):
        q.make_sections(about, wish)


@pytest.mark.parametrize(
    "sections",
    [
        [],
        list(QUESTIONS[:2]),  # no reveal
        [QUESTIONS[1], QUESTIONS[0], QUESTIONS[2]],  # out of order
        [*QUESTIONS[:2], q.Section("reveal", ("Custom?",))],  # reveal isn't fixed
        [q.Section("about", ("",)), *QUESTIONS[1:]],  # blank question
    ],
)
def test_create_event_refuses_bad_sections(
    conn: sqlite3.Connection, sections: list[q.Section]
) -> None:
    with pytest.raises(ValueError):
        q.create_event(conn, "bad", "Bad", 30, sections)
    assert q.list_events(conn) == []


# The live xmas-2026 event's layout, stored before sections were fixed (shortened).
OLD_FORMAT = json.dumps(
    [
        {"title": "About you", "questions": ["Zoo animal?", "Tabs open?"], "hidden": False},
        {"title": "Your wish gift", "questions": ["Colour?"], "hidden": False},
        {
            "title": "Reveal (hidden from your Santa)",
            "questions": list(q.REVEAL_QUESTIONS),
            "hidden": True,
        },
    ]
)


def _old_format_event(conn: sqlite3.Connection) -> q.Event:
    """An event as older code stored it (written directly, as that code did)."""
    conn.execute(
        "INSERT INTO events (slug, title, budget, questions) VALUES ('old', 'Old', 30, ?)",
        (OLD_FORMAT,),
    )
    return q.get_event_by_slug(conn, "old")


def test_old_format_reads_as_about_wish_reveal(conn: sqlite3.Connection) -> None:
    event = _old_format_event(conn)
    assert event.sections == (
        q.Section("about", ("Zoo animal?", "Tabs open?")),
        q.Section("wish", ("Colour?",)),
        q.Section("reveal", q.REVEAL_QUESTIONS),
    )
    assert event.questions[:3] == ("Zoo animal?", "Tabs open?", "Colour?")


def test_old_format_event_keeps_working(conn: sqlite3.Connection) -> None:
    """Sign-up, saving settings, matching and the giftee view all work on an old event."""
    event = _old_format_event(conn)
    people = [
        q.join_event(
            conn,
            event.id,
            f"{n}@x.com",
            n,
            f"{n}-nick",
            ["zebra", "9", "red", "SECRET", "s", "s", "s"],
            shown_sections=event.sections,
        )
        for n in ("ann", "bob", "cat")
    ]
    # Saving the settings with the unchanged questions leaves the stored text alone.
    e = q.update_event(conn, event.id, "Renamed", 30, event.sections)
    assert e.title == "Renamed"
    stored = conn.execute("SELECT questions FROM events WHERE id = ?", (event.id,)).fetchone()[0]
    assert stored == OLD_FORMAT
    with pytest.raises(q.QuestionsLocked):
        q.update_event(conn, event.id, "Renamed", 30, q.make_sections(["New?"], ["Colour?"]))
    q.run_matching(conn, event.id, random.Random(1))
    g = q.get_giftee(conn, event.id, people[0].email)
    assert g.clues == (
        ("About you", (("Zoo animal?", "zebra"), ("Tabs open?", "9"))),
        ("Your wish gift", (("Colour?", "red"),)),
    )
    assert "SECRET" not in repr(g)


def test_new_format_also_readable_by_older_code(conn: sqlite3.Connection) -> None:
    """New events keep the older keys too, so a rolled-back app can still read them."""
    event = q.create_event(conn, "new", "New", 30, QUESTIONS)
    stored = conn.execute("SELECT questions FROM events WHERE id = ?", (event.id,)).fetchone()[0]
    assert [(s["kind"], s["title"], s["hidden"]) for s in json.loads(stored)] == [
        ("about", "About you", False),
        ("wish", "Your wish gift", False),
        ("reveal", "Reveal (hidden from your Santa) 🤫", True),
    ]


@pytest.mark.parametrize(
    "stored",
    [
        "[]",
        json.dumps([{"title": "", "questions": ["a?"], "hidden": False}]),  # one section
        json.dumps(  # two visible sections, no reveal
            [{"title": "A", "questions": ["a?"]}, {"title": "B", "questions": ["b?"]}]
        ),
        json.dumps(  # hidden section not last
            [
                {"title": "A", "questions": ["a?"], "hidden": True},
                {"title": "B", "questions": ["b?"], "hidden": False},
                {"title": "C", "questions": ["c?"], "hidden": False},
            ]
        ),
        json.dumps([{"kind": "wish", "questions": ["a?"]}]),
        json.dumps(  # some sections typed, some not: never guessed by position
            [
                {"kind": "wish", "questions": ["a?"], "hidden": False},
                {"title": "B", "questions": ["b?"], "hidden": False},
                {"kind": "reveal", "questions": ["c?"], "hidden": True},
            ]
        ),
    ],
)
def test_unexpected_stored_sections_are_refused(stored: str) -> None:
    with pytest.raises(ValueError, match="Unexpected question sections"):
        decode_sections(stored)


def test_reveal_answers_never_reach_the_santa(conn: sqlite3.Connection) -> None:
    event = q.create_event(conn, "hidden", "Hidden", 30, QUESTIONS)
    people = [
        q.join_event(conn, event.id, f"{n}@x.com", n, f"{n}-nick", ["fun", "red", *["SECRET"] * 4])
        for n in ("ann", "bob", "cat")
    ]
    q.run_matching(conn, event.id, random.Random(1))
    for p in people:
        g = q.get_giftee(conn, event.id, p.email)
        assert g.clues == (
            ("About you", (("Hobbies?", "fun"),)),
            ("Your wish gift", (("Favourite colour?", "red"),)),
        )
        assert "SECRET" not in repr(g)


def test_pair_answers_splits_by_section() -> None:
    assert q.pair_answers(QUESTIONS, answers("x", "y")) == [
        (QUESTIONS[0], (("Hobbies?", "x"),)),
        (QUESTIONS[1], (("Favourite colour?", "y"),)),
        (QUESTIONS[2], tuple(zip(q.REVEAL_QUESTIONS, REVEAL, strict=True))),
    ]


# --- giftee guesses -------------------------------------------------------------------


@pytest.fixture
def matched(conn: sqlite3.Connection, event: q.Event) -> list[q.Participant]:
    people = [signup(conn, event, n) for n in ("dan", "ann", "cat", "bob")]
    q.run_matching(conn, event.id, random.Random(1))
    return people


def test_guess_options_are_everyone_else_by_name(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan = matched[0]
    options = q.guess_options(conn, event.id, " DAN@example.com ")
    assert [o.name for o in options] == ["Ann", "Bob", "Cat"]
    assert dan.id not in {o.id for o in options}
    with pytest.raises(q.NotFound):
        q.guess_options(conn, event.id, "out@example.com")


def test_save_and_change_guess(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, cat, _ = matched
    assert q.get_my_guess(conn, event.id, dan.email) is None
    q.save_guess(conn, event.id, dan.email, ann.id)
    q.save_guess(conn, event.id, "Dan@Example.com", cat.id)
    assert q.get_my_guess(conn, event.id, dan.email) == cat.id
    assert q.get_my_guess(conn, event.id, ann.email) is None
    assert q.count_guesses(conn, event.id) == 1


def test_any_other_participant_is_accepted(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    # Secrecy: saving never depends on the matches, so it can't be used to probe them.
    # Every guesser can save every other participant, right or wrong, without error.
    for guesser in matched:
        for other in matched:
            if other.id != guesser.id:
                q.save_guess(conn, event.id, guesser.email, other.id)
                assert q.get_my_guess(conn, event.id, guesser.email) == other.id


def test_bad_guesses(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan = matched[0]
    other = q.create_event(conn, "other", "Other", 10, QUESTIONS)
    outsider = signup(conn, other, "eve")
    with pytest.raises(ValueError):
        q.save_guess(conn, event.id, dan.email, dan.id)
    with pytest.raises(q.NotFound):
        q.save_guess(conn, event.id, dan.email, outsider.id)
    with pytest.raises(q.NotFound):
        q.save_guess(conn, event.id, "out@example.com", dan.id)
    assert q.count_guesses(conn, event.id) == 0


def test_no_guessing_before_matching(conn: sqlite3.Connection, event: q.Event) -> None:
    a, b = signup(conn, event, "ann"), signup(conn, event, "bob")
    with pytest.raises(q.GuessingClosed, match="after the draw"):
        q.save_guess(conn, event.id, a.email, b.id)
    with pytest.raises(q.GuessingClosed):
        q.close_guessing(conn, event.id)
    assert not q.get_event(conn, event.id).guessing_open


def test_close_guessing(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, cat, _ = matched
    assert q.get_event(conn, event.id).guessing_open
    q.save_guess(conn, event.id, dan.email, ann.id)
    closed = q.close_guessing(conn, event.id)
    assert not closed.guessing_open and closed.guesses_closed_at
    with pytest.raises(q.GuessingClosed, match="closed"):
        q.save_guess(conn, event.id, dan.email, cat.id)
    with pytest.raises(q.GuessingClosed):
        q.close_guessing(conn, event.id)
    assert q.get_my_guess(conn, event.id, dan.email) == ann.id
    assert not conn.in_transaction


# --- guessing game --------------------------------------------------------------------


@pytest.fixture
def game(conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]) -> q.Event:
    """The matched event with giftee guessing closed, so the game is open."""
    return q.close_guessing(conn, event.id)


def test_game_cards_show_about_answers_by_nickname(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan = matched[0]
    cards = q.game_cards(conn, event.id, " DAN@example.com ")
    assert [c.nickname for c in cards] == ["ann-nick", "bob-nick", "cat-nick", "dan-nick"]
    assert [c.is_me for c in cards] == [False, False, False, True]
    assert cards[3].target_id == dan.id
    # Only the about section: wish and reveal answers never reach other players.
    assert all(c.about == (("Hobbies?", "a"),) for c in cards)
    assert "Ho ho!" not in repr(cards) and "Favourite colour?" not in repr(cards)
    with pytest.raises(q.NotFound):
        q.game_cards(conn, event.id, "out@example.com")


def test_game_options_are_everyone_by_name(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    assert [o.name for o in q.game_options(conn, event.id)] == ["Ann", "Bob", "Cat", "Dan"]


def test_game_opens_only_after_giftee_guessing_closes(
    conn: sqlite3.Connection, event: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, _, _ = matched
    assert not event.game_started
    with pytest.raises(q.GameClosed, match="starts once"):
        q.save_game(conn, event.id, dan.email, {ann.id: ann.id})
    with pytest.raises(q.GameClosed, match="starts once"):
        q.close_game(conn, event.id)
    e = q.close_guessing(conn, event.id)
    assert e.game_started and e.game_open


def test_save_game_replaces_the_whole_game(
    conn: sqlite3.Connection, game: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, cat, bob = matched
    assert q.get_game_picks(conn, game.id, dan.email) == {}
    q.save_game(conn, game.id, dan.email, {ann.id: cat.id, cat.id: cat.id, bob.id: None})
    assert q.get_game_picks(conn, game.id, "Dan@Example.com") == {ann.id: cat.id, cat.id: cat.id}
    # 4 people: each has 2 open cards (not their own, not their giftee's). Dan picked 2.
    assert q.count_finished_players(conn, game.id) == 1
    q.save_game(conn, game.id, dan.email, {bob.id: dan.id})  # left out → cleared
    assert q.get_game_picks(conn, game.id, dan.email) == {bob.id: dan.id}
    assert q.get_game_picks(conn, game.id, ann.email) == {}
    assert q.count_finished_players(conn, game.id) == 0  # 1 of 2: not finished
    q.save_game(conn, game.id, dan.email, {})  # everything blank
    assert q.count_finished_players(conn, game.id) == 0


def test_any_game_guess_is_accepted(
    conn: sqlite3.Connection, game: q.Event, matched: list[q.Participant]
) -> None:
    # Secrecy: saving never depends on the matches, so it can't be used to probe them.
    for player in matched:
        others = [p for p in matched if p.id != player.id]
        for guessed in matched:
            picks = {target.id: guessed.id for target in others}
            q.save_game(conn, game.id, player.email, picks)
            assert q.get_game_picks(conn, game.id, player.email) == picks


def test_bad_game_saves(
    conn: sqlite3.Connection, game: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, _, _ = matched
    other = q.create_event(conn, "other", "Other", 10, QUESTIONS)
    outsider = signup(conn, other, "eve")
    with pytest.raises(ValueError, match="own nickname"):
        q.save_game(conn, game.id, dan.email, {dan.id: ann.id})
    with pytest.raises(q.NotFound):
        q.save_game(conn, game.id, dan.email, {ann.id: outsider.id})
    with pytest.raises(q.NotFound):
        q.save_game(conn, game.id, dan.email, {outsider.id: ann.id})
    with pytest.raises(q.NotFound):
        q.save_game(conn, game.id, "out@example.com", {ann.id: ann.id})
    assert q.count_finished_players(conn, game.id) == 0
    assert not conn.in_transaction


def test_close_game_is_final(
    conn: sqlite3.Connection, game: q.Event, matched: list[q.Participant]
) -> None:
    dan, ann, _, _ = matched
    q.save_game(conn, game.id, dan.email, {ann.id: ann.id})
    closed = q.close_game(conn, game.id)
    assert closed.game_closed_at and closed.game_started and not closed.game_open
    with pytest.raises(q.GameClosed, match="is closed"):
        q.save_game(conn, game.id, dan.email, {ann.id: dan.id})
    with pytest.raises(q.GameClosed, match="is closed"):
        q.close_game(conn, game.id)
    assert q.get_game_picks(conn, game.id, dan.email) == {ann.id: ann.id}


def test_game_progress_counts_open_cards_only(
    conn: sqlite3.Connection, game: q.Event, matched: list[q.Participant]
) -> None:
    dan = matched[0]
    giftee = q.get_giftee(conn, game.id, dan.email)
    others = [p for p in matched if p.id != dan.id]
    open_cards = [p for p in others if p.nickname != giftee.nickname]
    assert q.game_progress(conn, game.id, dan.email, giftee.nickname) == (0, 2)
    # A pick for the giftee's card (not sent by the page) isn't counted.
    giftee_card = next(p for p in others if p.nickname == giftee.nickname)
    q.save_game(conn, game.id, dan.email, {open_cards[0].id: dan.id, giftee_card.id: dan.id})
    assert q.game_progress(conn, game.id, dan.email, giftee.nickname) == (1, 2)

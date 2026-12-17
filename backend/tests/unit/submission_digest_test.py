"""The daily moderation digest: rendering (backend.helpers.submission_digest) and sending
(backend.prefect.submission_digest_pipeline)."""

import logging
from datetime import UTC, date, datetime, timedelta

import pytest

import backend.prefect.submission_digest_pipeline as pipeline
from backend.helpers.submission_digest import DigestItem, about, build_digest, summary, type_label

SITE = "https://mshsfootball.com/"
NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)


def _score(status: str = "pending", **payload) -> DigestItem:
    """A score correction for Oxford on Oct 10 with Tupelo on the site at 14–16."""
    return DigestItem(
        id=7,
        type="score",
        status=status,
        school="Oxford",
        payload={"date": "2026-10-10", "points_for": 21, "points_against": 16, **payload},
        current_game={"opponent": "Tupelo", "points_for": 14, "points_against": 16},
    )


def _feedback(**payload) -> DigestItem:
    """An odds report from a region page."""
    return DigestItem(
        id=8,
        type="feedback",
        status="pending",
        school=None,
        payload={
            "subject": "Odds or scenarios · Region 2-7A · Oxford",
            "message": "Oxford can't\n\n be 4th",
            "category": "odds",
            **payload,
        },
    )


class TestSummary:
    """One line per submission."""

    def test_score_shows_reported_and_current(self):
        """Reported score, the site's score, and the source."""
        line = summary(_score(note="MaxPreps box score"))
        assert line == "Oxford vs Tupelo, Sat Oct 10: reported 21–16 (site shows 14–16). Source: MaxPreps box score"

    def test_score_without_a_game_row(self):
        """No live game: says so instead of a score."""
        item = DigestItem(7, "score", "pending", "Oxford", {"date": "2026-10-10", "points_for": 1, "points_against": 0})
        assert summary(item).endswith("reported 1–0 (no game on the site that day)")

    def test_date_shows_reported_and_current_date(self):
        item = DigestItem(
            8,
            "date",
            "pending",
            "Oxford",
            {"date": "2026-10-09", "game_id": 77, "new_date": "2026-10-10", "note": "Moved for weather"},
            current_game={"opponent": "Tupelo", "points_for": None, "points_against": None, "date": "2026-10-09"},
        )
        assert type_label(item) == "Date correction"
        assert (
            summary(item)
            == "Oxford vs Tupelo: reported on Sat Oct 10 (site shows Fri Oct 9). Source: Moved for weather"
        )
        gone = DigestItem(8, "date", "pending", "Oxford", {"date": "2026-10-09", "new_date": "2026-10-10"})
        assert summary(gone) == "Oxford: reported on Sat Oct 10 (the game is no longer on the site)"

    def test_playoff_score_for_a_new_game_says_approving_adds_it(self):
        item = DigestItem(
            12,
            "score",
            "pending",
            "Union",
            {
                "date": "2026-11-20",
                "points_for": 21,
                "points_against": 35,
                "playoff": {"round": "Quarterfinals", "opponent": "Raleigh", "host": "b"},
            },
        )
        assert summary(item) == (
            "Union vs Raleigh, Fri Nov 20: reported 21–35 (a Quarterfinals game not on the schedule yet: approving adds it)"
        )

    def test_feedback_drops_the_category_from_the_subject(self):
        """The label carries the category; the line carries what it's about and the message, flattened."""
        assert type_label(_feedback()) == "Feedback · Odds or scenarios"
        assert type_label(_feedback(category="other")) == "Feedback"
        assert summary(_feedback()) == "Region 2-7A · Oxford: Oxford can't be 4th"

    def test_feedback_with_only_a_category_subject(self):
        """A subject that is only the category leaves just the message."""
        item = _feedback(subject="Feedback", category="other")
        assert about(item) == ""
        assert summary(item) == "Oxford can't be 4th"

    def test_long_messages_are_clipped(self):
        """Messages are cut to a preview."""
        assert summary(_feedback(message="x" * 1000)).endswith("…")

    def test_other_types(self):
        """Other types show their label and school."""
        item = DigestItem(9, "helmet_assignment", "pending", "Tupelo", {})
        assert (type_label(item), summary(item)) == ("Helmet worn", "Tupelo")


class TestBuildDigest:
    """The reminder as a whole."""

    def _old(self, item_id=5, days=3, status="pending"):
        """A score correction that has been waiting *days*."""
        return DigestItem(
            item_id,
            "score",
            status,
            "Tupelo",
            {"date": "2026-10-03", "points_for": 7, "points_against": 3},
            is_new=False,
            submitted_at=NOW - timedelta(days=days, hours=2),
        )

    def test_subject_and_header_count_everything_waiting(self):
        """Subject: counts only. Header: the breakdown, and what's new."""
        email = build_digest([_score(), _feedback(), self._old()], SITE, NOW)
        assert email.subject == "MSHSFB Moderation: 3 waiting, 2 new"
        assert email.text.startswith(
            "3 submissions waiting for a decision (2 score corrections, 1 feedback). 2 new since yesterday."
        )
        assert "https://mshsfootball.com/moderate" in email.text

    def test_new_come_first_then_older_with_their_age(self):
        """Two sections; older items say how long they've waited, logos say they need an asset."""
        logo = DigestItem(
            9, "logo", "accepted_pending_asset", "Tupelo", {}, is_new=False, submitted_at=NOW - timedelta(days=9)
        )
        text = build_digest([_feedback(), self._old(), logo], SITE, NOW).text
        assert text.index("New (1)") < text.index("#8 Feedback") < text.index("Still waiting (2)")
        assert "#5 Score correction [waiting 3 days]" in text
        assert "#9 Logo [needs asset, waiting 9 days]" in text

    def test_nothing_new_is_still_a_reminder(self):
        """Only older items: the reminder says nothing is new."""
        email = build_digest([self._old()], SITE, NOW, hours=48)
        assert email.subject == "MSHSFB Moderation: 1 waiting"
        assert "Nothing new since the last 48 hours." in email.text
        assert "New (" not in email.text

    def test_long_backlogs_are_cut_short(self):
        """Past the limit, the rest are counted, not listed."""
        older = [self._old(item_id=100 + i) for i in range(5)]
        text = build_digest([_feedback(), *older], SITE, NOW, limit=3).text
        assert "#101" in text and "#102" not in text
        assert "…and 3 more on the moderation page." in text

    def test_visitor_text_is_escaped_in_html(self):
        """Anything a visitor typed is escaped in the HTML part."""
        email = build_digest([_feedback(message="<script>alert(1)</script>", email="a@b.co")], SITE, NOW)
        assert "<script>" not in email.html
        assert "&lt;script&gt;" in email.html
        assert "Reply to: a@b.co" in email.text


class FakeSMTP:
    """Records what the pipeline does with an SMTP connection."""

    instances: list = []

    def __init__(self, host, port, **kw):
        """Remember where it connected."""
        self.host, self.port, self.kw, self.actions = host, port, kw, []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, *exc):
        """Context manager exit."""
        return False

    def starttls(self, context=None):
        """Record STARTTLS."""
        self.actions.append("starttls")

    def login(self, user, password):
        """Record the login."""
        self.actions.append(("login", user))

    def send_message(self, message):
        """Record the message."""
        self.actions.append(("send", message["To"], message["Subject"]))


@pytest.fixture
def smtp_env(monkeypatch):
    """A STARTTLS server with a login and two recipients."""
    for key, value in {
        "SMTP_HOST": "smtp.example.com",
        "SMTP_USERNAME": "bot@example.com",
        "SMTP_PASSWORD": "pw",
        "DIGEST_TO": "a@example.com, b@example.com",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("SMTP_PORT", "SMTP_SECURITY", "SMTP_FROM"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(pipeline, "get_run_logger", lambda: logging.getLogger("test"))
    monkeypatch.setattr(pipeline, "forget_old_contact_emails", lambda: 0)
    FakeSMTP.instances = []


class TestSending:
    """SMTP settings and delivery."""

    def test_settings_default_to_starttls_on_587(self, smtp_env):
        """Defaults: port 587, STARTTLS, From = the login."""
        settings = pipeline.smtp_settings()
        assert (settings["port"], settings["security"], settings["sender"]) == (587, "starttls", "bot@example.com")
        assert settings["recipients"] == ["a@example.com", "b@example.com"]

    def test_port_465_means_ssl(self, smtp_env, monkeypatch):
        """Port 465 implies implicit TLS."""
        monkeypatch.setenv("SMTP_PORT", "465")
        assert pipeline.smtp_settings()["security"] == "ssl"

    def test_unencrypted_mail_only_in_local(self, smtp_env, monkeypatch):
        """SMTP_SECURITY=none is a local-testing setting: elsewhere it's refused, as is a typo."""
        monkeypatch.setenv("SMTP_SECURITY", "none")
        monkeypatch.setenv("ENVIRONMENT", "local")
        assert pipeline.smtp_settings()["security"] == "none"
        monkeypatch.setenv("ENVIRONMENT", "production")
        with pytest.raises(ValueError, match="unencrypted"):
            pipeline.smtp_settings()
        monkeypatch.setenv("SMTP_SECURITY", "tls")
        with pytest.raises(ValueError, match="starttls, ssl, or none"):
            pipeline.smtp_settings()

    def test_unconfigured_sends_nothing(self, smtp_env, monkeypatch):
        """No host: the digest is logged, not sent."""
        monkeypatch.delenv("SMTP_HOST")
        assert pipeline.smtp_settings() is None
        assert pipeline.send_digest.fn(build_digest([_score()], SITE, NOW)) is False

    def test_sends_over_starttls_with_login(self, smtp_env, monkeypatch):
        """STARTTLS, login, then one message to every recipient."""
        monkeypatch.setattr(pipeline.smtplib, "SMTP", FakeSMTP)
        assert pipeline.send_digest.fn(build_digest([_score()], SITE, NOW)) is True
        (server,) = FakeSMTP.instances
        assert server.actions == [
            "starttls",
            ("login", "bot@example.com"),
            ("send", "a@example.com, b@example.com", "MSHSFB Moderation: 1 waiting, 1 new"),
        ]

    def test_ssl_uses_smtp_ssl(self, smtp_env, monkeypatch):
        """Implicit TLS connects with SMTP_SSL and skips STARTTLS."""
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.setattr(pipeline.smtplib, "SMTP_SSL", FakeSMTP)
        pipeline.send_digest.fn(build_digest([_score()], SITE, NOW))
        assert "starttls" not in FakeSMTP.instances[0].actions

    def test_message_has_text_and_html(self):
        """Multipart: the plain text first, then HTML."""
        message = pipeline.build_message(build_digest([_feedback()], SITE, NOW), "bot@example.com", ["a@example.com"])
        assert [p.get_content_type() for p in message.iter_parts()] == ["text/plain", "text/html"]


class TestFlow:
    """The flow sends a reminder whenever anything is waiting."""

    @pytest.fixture(autouse=True)
    def _no_database(self, monkeypatch):
        """No update lock or report closing to do: a database isn't there."""
        from contextlib import nullcontext

        monkeypatch.setattr(pipeline, "exclusive_run", lambda: nullcontext(True))
        monkeypatch.setattr(pipeline, "close_reports_the_site_has", lambda: [])
        monkeypatch.setattr(pipeline, "forget_old_contact_emails", lambda: 0)

    def test_reports_are_closed_after_any_running_update_and_before_the_email(self, smtp_env, monkeypatch):
        """The lock is taken (waiting for a running update), reports are closed under it, then the rest is sent."""
        from contextlib import contextmanager

        order = []

        @contextmanager
        def lock():
            """The update lock: taken, then let go."""
            order.append("lock")
            yield True
            order.append("unlock")

        monkeypatch.setattr(pipeline, "exclusive_run", lock)
        monkeypatch.setattr(pipeline, "close_reports_the_site_has", lambda: order.append("close") or [])
        monkeypatch.setattr(
            pipeline, "load_waiting_submissions", lambda hours: order.append("load") or ([_score()], NOW)
        )
        monkeypatch.setattr(pipeline, "send_digest", lambda d: order.append("send"))
        assert pipeline.submission_digest_flow.fn() == 1
        assert order == ["lock", "close", "unlock", "load", "send"]

    def test_nothing_waiting_sends_nothing(self, smtp_env, monkeypatch):
        """An empty queue: no email."""
        monkeypatch.setattr(pipeline, "load_waiting_submissions", lambda hours: ([], NOW))
        monkeypatch.setattr(pipeline, "send_digest", lambda d: pytest.fail("should not send"))
        assert pipeline.submission_digest_flow.fn() == 0

    def test_anything_waiting_is_sent(self, smtp_env, monkeypatch):
        """Waiting items, new or not: one reminder listing all of them."""
        sent = []
        old = DigestItem(
            5, "feedback", "pending", None, {"message": "old"}, is_new=False, submitted_at=NOW - timedelta(days=4)
        )
        monkeypatch.setattr(pipeline, "load_waiting_submissions", lambda hours: ([_score(), old], NOW))
        monkeypatch.setattr(pipeline, "send_digest", sent.append)
        assert pipeline.submission_digest_flow.fn() == 2
        assert sent[0].subject == "MSHSFB Moderation: 2 waiting, 1 new"

    def test_only_older_items_still_remind(self, smtp_env, monkeypatch):
        """Nothing new today but something still open: the reminder still goes out."""
        sent = []
        old = DigestItem(
            5, "logo", "accepted_pending_asset", "Tupelo", {}, is_new=False, submitted_at=NOW - timedelta(days=2)
        )
        monkeypatch.setattr(pipeline, "load_waiting_submissions", lambda hours: ([old], NOW))
        monkeypatch.setattr(pipeline, "send_digest", sent.append)
        assert pipeline.submission_digest_flow.fn() == 1
        assert sent[0].subject == "MSHSFB Moderation: 1 waiting"

    def test_row_to_item_reads_new_and_age(self):
        """The query's new flag and submitted time carry through."""
        when = NOW - timedelta(days=1)
        item = pipeline.row_to_item((3, "feedback", "pending", None, None, False, None, None, None, False, when, NOW))
        assert (item.payload, item.current_game, item.is_new, item.submitted_at) == ({}, None, False, when)


def test_old_contact_emails_are_forgotten(monkeypatch):
    """Decided submissions past the retention window lose payload.email; pending ones keep it."""
    from contextlib import contextmanager

    seen = {}

    class Cur:
        """Records the UPDATE."""

        rowcount = 3

        def execute(self, sql, params):
            """Record it."""
            seen.update(sql=sql, params=params)

    class Conn:
        """A connection whose cursor is Cur."""

        @contextmanager
        def cursor(self):
            """Yield the recording cursor."""
            yield Cur()

    @contextmanager
    def connect():
        """Yield the fake connection."""
        yield Conn()

    monkeypatch.setattr(pipeline, "get_database_connection", connect)
    monkeypatch.setattr(pipeline, "get_run_logger", lambda: logging.getLogger("test"))
    assert pipeline.forget_old_contact_emails.fn() == 3
    assert "payload - 'email'" in seen["sql"]
    assert "status IN ('approved', 'rejected')" in seen["sql"]
    assert seen["params"] == (pipeline.EMAIL_RETENTION_DAYS,)


class TestClosingReports:
    """Score and date reports the site already agrees with are closed, with a note that says why."""

    def test_a_score_the_daily_update_pulled_in(self):
        row = (7, "score", "Calhoun City", "French Camp", 46, 28, date(2026, 11, 13), False)
        assert pipeline.closing_note(row) == (
            "Closed automatically: the daily update pulled in this score from AHSFHS (Calhoun City 46, French Camp 28)."
        )

    def test_a_score_an_approved_correction_already_gave(self):
        row = (8, "score", "Calhoun City", "French Camp", 46, 28, date(2026, 11, 13), True)
        assert pipeline.closing_note(row) == (
            "Closed automatically: an approved correction already gives this game this score "
            "(Calhoun City 46, French Camp 28)."
        )

    def test_a_date_the_site_already_has(self):
        row = (9, "date", "Oxford", "Tupelo", None, None, date(2026, 10, 9), False)
        assert pipeline.closing_note(row) == (
            "Closed automatically: the site already has Oxford's game against Tupelo on Oct 9."
        )

    def test_each_is_rejected_unless_decided_meanwhile(self, monkeypatch):
        """Each matching report is rejected with its note; one a moderator decided in the meantime isn't counted."""
        from contextlib import contextmanager

        rows = [
            (7, "score", "Calhoun City", "French Camp", 46, 28, date(2026, 11, 13), False),
            (9, "date", "Oxford", "Tupelo", None, None, date(2026, 10, 9), False),
        ]
        updates = []

        class Cur:
            """Answers the SELECT with *rows*; the UPDATE of report 9 finds it already decided."""

            rowcount = 0

            def execute(self, sql, params=None):
                """Record an UPDATE."""
                if sql.lstrip().startswith("UPDATE"):
                    updates.append((" ".join(sql.split()), params))
                    self.rowcount = 0 if params[1] == 9 else 1

            def fetchall(self):
                """The matching reports."""
                return rows

        class Conn:
            """A connection whose cursor is Cur."""

            @contextmanager
            def cursor(self):
                """Yield the cursor."""
                yield Cur()

        @contextmanager
        def connect():
            """Yield the fake connection."""
            yield Conn()

        monkeypatch.setattr(pipeline, "get_database_connection", connect)
        monkeypatch.setattr(pipeline, "get_run_logger", lambda: logging.getLogger("test"))
        closed = pipeline.close_reports_the_site_has.fn()
        assert [c[0] for c in closed] == [7]
        assert len(updates) == 2
        sql, params = updates[0]
        assert "SET status = 'rejected', reviewed_at = NOW(), moderator_notes = %s" in sql
        assert "WHERE id = %s AND status = 'pending'" in sql
        assert params == (pipeline.closing_note(rows[0]), 7)


def test_the_uniform_archives_designs_read_plainly():
    """A new design says it isn't on the site yet; a dropped one when its drawings stop loading; both count in the
    breakdown in their own plural."""
    shells = [{"shell": "speed"}, {"shell": "speedflex"}]
    new = DigestItem(1, "archive_helmet_new", "pending", "Taylorsville", {"design": "2027 Gold", "shells": shells[1:]})
    gone = DigestItem(2, "archive_helmet_gone", "pending", "Raleigh",
                      {"design": "2017 Maroon", "shells": shells, "year_first_worn": 2017, "year_last_worn": 2019},
                      submitted_at=datetime(2026, 12, 17, 13, tzinfo=UTC))  # fmt: skip
    assert type_label(new) == "New helmet from the uniform archive"
    assert summary(new) == "Taylorsville, 2027 Gold (Speedflex): not on the site until its details are added"
    assert summary(gone) == (
        "Raleigh, 2017 Maroon (Speed, Speedflex), on the site for 2017 to 2019: its drawings stop loading from about"
        " Mar 17, 2027"
    )
    open_ended = DigestItem(
        3, "archive_helmet_gone", "pending", "Raleigh", {"design": "2026 White", "year_first_worn": 2026}
    )
    assert summary(open_ended) == "Raleigh, 2026 White, on the site for 2026 on"
    digest = build_digest([new, DigestItem(4, "archive_helmet_new", "pending", "Bay", {"design": "2027 Gold"}), gone],
                          "https://mshsfootball.com", datetime(2026, 12, 18, tzinfo=UTC))  # fmt: skip
    assert "2 new helmets from the uniform archive, 1 helmet gone from the uniform archive" in digest.text

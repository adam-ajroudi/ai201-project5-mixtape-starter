"""
tests/test_feed.py — Mixtape

Regression tests for feed recency behavior.
"""

import pytest
from datetime import datetime, date, time, timedelta, timezone
from app import create_app, db
from models import User, Song, ListeningEvent, friendships
from services.feed_service import get_friends_listening_now


@pytest.fixture
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


def test_listening_now_excludes_yesterday_even_if_within_24h(app):
    """Friends Listening Now should include only events from today."""
    with app.app_context():
        user = User(username="nova", email="nova@example.com")
        friend = User(username="darius", email="darius@example.com")
        db.session.add_all([user, friend])
        db.session.flush()

        db.session.execute(
            friendships.insert().values(user_id=user.id, friend_id=friend.id)
        )

        song = Song(title="Night Shift", artist="Clockwork", shared_by=friend.id)
        db.session.add(song)
        db.session.flush()

        now = datetime.now(timezone.utc)
        yesterday = now.date() - timedelta(days=1)
        listened_yesterday_late = datetime.combine(
            yesterday,
            time(23, 59),
            tzinfo=timezone.utc,
        )

        db.session.add(
            ListeningEvent(
                user_id=friend.id,
                song_id=song.id,
                listened_at=listened_yesterday_late,
            )
        )
        db.session.commit()

        feed = get_friends_listening_now(user.id)
        assert feed == []

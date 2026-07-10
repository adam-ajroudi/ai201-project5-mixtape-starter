"""
tests/test_notifications.py — Mixtape

Regression tests for rating notifications.
"""

import pytest
from app import create_app, db
from models import User, Song, Notification
from services.notification_service import rate_song


@pytest.fixture
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


def test_rate_song_creates_notification_for_song_sharer(app):
    with app.app_context():
        sharer = User(username="aaliya", email="aaliya@example.com")
        rater = User(username="kenji", email="kenji@example.com")
        db.session.add_all([sharer, rater])
        db.session.flush()

        song = Song(title="Sunset Tape", artist="Analog Hearts", shared_by=sharer.id)
        db.session.add(song)
        db.session.commit()

        rate_song(rater.id, song.id, 5)

        notifications = db.session.query(Notification).filter_by(user_id=sharer.id).all()
        assert len(notifications) == 1
        assert notifications[0].notification_type == "song_rated"
        assert "rated your song" in notifications[0].body


def test_rate_song_does_not_notify_self_rating(app):
    with app.app_context():
        user = User(username="simone", email="simone@example.com")
        db.session.add(user)
        db.session.flush()

        song = Song(title="Self Reflection", artist="Simone", shared_by=user.id)
        db.session.add(song)
        db.session.commit()

        rate_song(user.id, song.id, 4)

        notifications = db.session.query(Notification).filter_by(user_id=user.id).all()
        assert notifications == []

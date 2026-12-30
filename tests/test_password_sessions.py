"""Changing the password signs the account out everywhere else."""
from auth import generate_password_reset_token
from models import User, db
from tests.conftest import create_user, login

NEW = "newpassword456"


def _signed_in(client):
    return client.get("/dashboard").status_code == 200


def _change(client, new=NEW):
    return client.post(
        "/account/password",
        data={"current_password": "password123", "new_password": new, "confirm_password": new},
    )


def test_password_change_ends_other_sessions_and_keeps_this_one(app):
    with app.app_context():
        create_user()
    here, other = app.test_client(), app.test_client()
    login(here)
    login(other)
    _change(here)
    assert _signed_in(here)
    assert not _signed_in(other)


def test_remember_me_cookies_follow_the_password(app):
    with app.app_context():
        create_user()
    here, other = app.test_client(), app.test_client()
    for client in (here, other):
        client.post("/auth/login", data={"email": "user@example.com", "password": "password123", "remember": "y"})
    _change(here)
    for client in (here, other):
        client.delete_cookie("session")  # browser closed: only the remember-me cookie is left
    assert _signed_in(here)
    assert not _signed_in(other)


def test_session_only_login_does_not_become_remembered(app):
    with app.app_context():
        create_user()
    client = app.test_client()
    login(client)
    _change(client)
    assert client.get_cookie("remember_token") is None


def test_refused_password_change_keeps_every_session(app):
    with app.app_context():
        create_user()
    here, other = app.test_client(), app.test_client()
    login(here)
    login(other)
    _change(here, new="short")
    assert _signed_in(here) and _signed_in(other)


def test_password_reset_ends_existing_sessions(app):
    with app.app_context():
        token = generate_password_reset_token(create_user())
    old, fresh = app.test_client(), app.test_client()
    login(old)
    fresh.post(f"/auth/reset-password/{token}", data={"password": NEW, "confirm": NEW})
    assert not _signed_in(old)
    login(fresh, password=NEW)
    assert _signed_in(fresh)


def test_old_and_broken_session_ids_are_signed_out(app):
    with app.app_context():
        uid = create_user().id
    for value in (str(uid), f"{uid}.", f"{uid}.0000", "x.y", ""):
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = value
        assert client.get("/dashboard").status_code == 302, value


def test_google_only_account_stays_signed_in(app):
    with app.app_context():
        user = User(email="g@example.com", username="G", google_id="g1")
        db.session.add(user)
        db.session.commit()
        session_id = user.get_id()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = session_id
    assert _signed_in(client)

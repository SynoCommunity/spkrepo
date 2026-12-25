# -*- coding: utf-8 -*-
"""Base Flask-Testing case with per-test database and app lifecycle."""

import shutil
import tempfile
from contextlib import contextmanager

from flask import url_for
from flask_testing import TestCase

from spkrepo import create_app
from spkrepo.adapters.seed import populate_reference_data
from spkrepo.ext import db
from spkrepo.models import Role
from tests.factories import UserFactory


class BaseTestCase(TestCase):
    DEBUG = True
    TESTING = True
    CACHE_TYPE = "SimpleCache"
    LOGIN_DISABLED = False
    WTF_CSRF_ENABLED = False
    CACHE_NO_NULL_WARNING = True
    # Rate limiter uses isolated in-memory storage per test app (each test
    # builds a fresh app, so counters never leak between tests).
    RATELIMIT_STORAGE_URI = "memory://"
    # Keep the production sha512_crypt scheme but lower its rounds: every user
    # create/login in the suite pays the KDF and production cost isn't under test.
    SECURITY_PASSWORD_HASH_PASSLIB_OPTIONS = {"sha512_crypt__rounds": 1000}

    def create_app(self):
        self.DATA_PATH = tempfile.mkdtemp("spkrepo")
        self.SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.DATA_PATH}/test.db"
        return create_app(config=self)

    def setUp(self):
        db.drop_all()
        db.create_all()
        populate_reference_data()
        db.session.commit()
        db.session.autoflush = False

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        db.session.autoflush = True
        shutil.rmtree(self.DATA_PATH)

    def login(self, email, password):
        return self.client.post(
            url_for("security.login"),
            data=dict(email=email, password=password),
            follow_redirects=False,
        )

    def logout(self):
        return self.client.post(url_for("security.logout"), follow_redirects=True)

    def create_user(self, *args, **kwargs):
        user = UserFactory(
            roles=[
                db.session.execute(db.select(Role).filter_by(name=role)).scalars().one()
                for role in args
            ],
            **kwargs,
        )
        db.session.commit()
        return user

    @contextmanager
    def logged_user(self, *args, **kwargs):
        user = self.create_user(*args, **kwargs)
        self.login(user.email, user.orig_pass)
        yield user
        self.logout()

    def assert201(self, response, message=None):
        self.assertStatus(response, 201, message)

    def assert302(self, response, message=None):
        self.assertStatus(response, 302, message)

    def assertRedirectsTo(self, response, location, message=None):
        self.assertEqual(response.location, location, message)

    def assert409(self, response, message=None):
        self.assertStatus(response, 409, message)

    def assert422(self, response, message=None):
        self.assertStatus(response, 422, message)

    def assertHeader(self, response, header, value, message=None):
        self.assertIn(header, response.headers, message)
        self.assertEqual(response.headers[header], value, message)

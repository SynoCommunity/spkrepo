# -*- coding: utf-8 -*-
"""Flask application factory: extension and blueprint wiring."""

import logging
import sys

import jinja2
from flask import Flask, request
from flask_admin import Admin
from flask_security.signals import user_registered

from . import config as default_config
from .cli import spkrepo as spkrepo_cli
from .ext import (
    babel,
    cache,
    celery,
    csrf,
    db,
    debug_toolbar,
    limiter,
    mail,
    migrate,
    security,
)
from .filters import register_filters
from .models import user_datastore
from .views import (
    ArchitectureView,
    BuildView,
    FirmwareView,
    IndexView,
    PackageView,
    ScreenshotView,
    ServiceView,
    SpkrepoRegisterForm,
    TaskStatusView,
    UserView,
    VersionView,
    api,
    frontend,
    nas,
)

CACHEABLE_ENDPOINTS = {
    "nas.catalog",
    "nas.data",
    "frontend.index",
    "frontend.packages",
    "frontend.package",
}


def create_app(config=None, register_blueprints=True, init_admin=True):
    """Create and configure the Flask application.

    Loads the built-in :mod:`spkrepo.config` defaults, then any
    ``SPKREPO_CONFIG`` file, then ``config`` on top, and wires the
    extensions, blueprints, admin interface, CLI, and Celery.

    :param config: extra config object or dotted import path applied last
                   (after the defaults and the ``SPKREPO_CONFIG`` file)
    :param register_blueprints: register the frontend, API, and NAS
                                blueprints; disable to build a bare app
    :param init_admin: initialise the Flask-Admin interface
    :return: the configured Flask app
    """
    app = Flask("spkrepo")

    # Logging setup
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Avoid duplicate handlers if reloaded
    if not root.handlers:
        root.addHandler(handler)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("boto3").setLevel(logging.WARNING)
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    # Configuration
    app.config.from_object(default_config)
    app.config.from_envvar("SPKREPO_CONFIG", silent=True)
    if config is not None:
        app.config.from_object(config)

    # Subdomain routing
    app.subdomain_matching = app.config.get("SUBDOMAIN_MATCHING", False)

    # Disable strict slashes
    app.url_map.strict_slashes = False

    # Extra template path
    if app.config["TEMPLATE_PATH"] is not None:
        app.jinja_loader = jinja2.ChoiceLoader(
            [jinja2.FileSystemLoader(app.config["TEMPLATE_PATH"]), app.jinja_loader]
        )

    # Blueprints
    if register_blueprints:
        app.register_blueprint(frontend)
        app.register_blueprint(api, url_prefix="/api")
        app.register_blueprint(nas, url_prefix="/nas")

    # Admin
    if init_admin:
        admin = Admin(index_view=IndexView())
        admin.add_view(UserView())
        admin.add_view(ArchitectureView())
        admin.add_view(FirmwareView())
        admin.add_view(ServiceView())
        admin.add_view(ScreenshotView())
        admin.add_view(PackageView())
        admin.add_view(VersionView())
        admin.add_view(BuildView())
        admin.add_view(
            TaskStatusView(name="Task Status", endpoint="tasks", url="/admin/tasks/")
        )
        admin.init_app(app)

    # Commands
    app.cli.add_command(spkrepo_cli)

    # Core
    db.init_app(app)
    migrate.init_app(app, db, directory=app.config["MIGRATE_DIRECTORY"])

    # CSRF (before Flask-Security; exempt the Basic-auth API blueprint)
    csrf.init_app(app)
    csrf.exempt(api)

    # Auth
    security.init_app(app, user_datastore, register_form=SpkrepoRegisterForm)

    @user_registered.connect_via(app)
    def _on_user_registered(sender, user, **extra):
        """New registrations start inactive — an admin must activate them."""
        user.active = False
        db.session.commit()

    # Services
    mail.init_app(app)
    cache.init_app(app)
    babel.init_app(app)
    limiter.init_app(app)

    # Rate-limit the mail-emitting auth endpoints per client IP. The views
    # belong to flask-security (registered above), so limits are applied by
    # wrapping the registered view functions. Generous for humans (a real
    # user rarely hits these twice in an hour); fatal for mail-relay abuse.
    for _endpoint, _limit in {
        "security.register": "10/hour",
        "security.forgot_password": "10/hour",
        "security.send_confirmation": "10/hour",
        "security.login": "20/minute",
        "api.packages": "60/minute",
    }.items():
        if _endpoint in app.view_functions:
            app.view_functions[_endpoint] = limiter.limit(_limit)(
                app.view_functions[_endpoint]
            )

    # Dev only
    if debug_toolbar is not None:
        debug_toolbar.init_app(app)

    # Jinja2 whitespace control
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True

    # Jinja2 filters
    register_filters(app)

    # Celery. Deployments may replace the CELERY dict wholesale, so re-assert
    # the ops routing here (the per-task queue= attribute is deprecated).
    celery_conf = dict(app.config.get("CELERY", {}))
    task_routes = dict(celery_conf.get("task_routes") or {})
    task_routes.setdefault("spkrepo.views.tasks.*", {"queue": "ops"})
    celery_conf["task_routes"] = task_routes
    celery.config_from_object(celery_conf)

    # The task base (ext.SpkrepoTask) resolves the app from this attribute at
    # call time, so repeated create_app() calls rebind it (see ext.py).
    celery.spkrepo_app = app
    app.extensions["celery"] = celery

    @app.after_request
    def set_cache_control(response):
        """Set Cache-Control: no-store for auth/admin pages, public for catalog."""
        endpoint = request.endpoint or ""

        if (
            endpoint.startswith("security.")
            or request.path.startswith("/admin")
            or endpoint == "frontend.profile"
        ):
            response.headers["Cache-Control"] = "no-store, private"
        elif endpoint in CACHEABLE_ENDPOINTS:
            response.headers["Cache-Control"] = "public"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        if request.is_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    return app

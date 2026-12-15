"""Flask ``spkrepo`` administrative commands and CDN log ingestion.

See the :doc:`cli` page for command usage.
"""

import os
import shutil
from datetime import datetime, timezone

import click
from flask import current_app
from flask.cli import with_appcontext
from flask_security import hash_password

from .ext import db
from .models import Build, Package, Role, User, user_datastore


def _create_user(username, email, password):
    """Create a confirmed, active user."""
    user_datastore.create_user(
        username=username,
        email=email,
        password=hash_password(password),
        confirmed_at=datetime.now(timezone.utc),
    )
    db.session.commit()


@click.group()
def spkrepo():
    """Spkrepo admin commands."""


@spkrepo.command("create_user")
@click.option("-u", "--username", prompt=True, help="username")
@click.option("-e", "--email", prompt=True, help="email")
@click.option("-p", "--password", prompt=True, hide_input=True, help="password")
@with_appcontext
def create_user(username, email, password):
    """Create a new user with an activated account."""
    _create_user(username, email, password)
    click.echo("User Created")


@spkrepo.command("populate_db")
@with_appcontext
def populate_db():
    """Populate the database with some sample packages (development only)."""

    from spkrepo.models import Architecture, BuildManifest

    try:
        from spkrepo.tests.common import BuildFactory, PackageFactory, VersionFactory
    except ImportError as exc:  # pragma: no cover - exercised without dev deps
        raise click.ClickException(
            "populate_db needs the development dependencies (run `uv sync`)"
        ) from exc

    def attach_manifest(build, *, dependencies=None):
        """Attach a simple manifest to a build with optional dependencies."""
        manifest = BuildManifest(
            dependencies=dependencies,
            conf_dependencies=None,
            conflicts=None,
            conf_conflicts=None,
            conf_privilege=None,
            conf_resource=None,
        )
        build.buildmanifest = manifest

    with db.session.no_autoflush:
        # nzbget
        nzbget_package = PackageFactory(name="nzbget")
        nzbget_versions = [
            VersionFactory(
                package=nzbget_package,
                upstream_version="12.0",
                version=10,
                report_url=None,
            ),
            VersionFactory(
                package=nzbget_package,
                upstream_version="13.0",
                version=11,
                report_url=None,
            ),
        ]
        nzbget_builds = []
        for version in nzbget_versions:
            builds = BuildFactory.create_batch(
                2,
                version=version,
                active=True,
                buildmanifest=False,
                install_wizard=True,
            )
            nzbget_builds.extend(builds)

        # sickbeard
        sickbeard_package = PackageFactory(name="sickbeard")
        sickbeard_versions = [
            VersionFactory(
                package=sickbeard_package,
                upstream_version="20140528",
                version=3,
                report_url=None,
            ),
            VersionFactory(
                package=sickbeard_package,
                upstream_version="20140702",
                version=4,
                report_url=None,
            ),
        ]
        sickbeard_builds = []
        for version in sickbeard_versions:
            sickbeard_builds.append(
                BuildFactory(
                    version=version,
                    architectures=[Architecture.find("noarch")],
                    active=True,
                    buildmanifest=False,
                    startable=True,
                )
            )
            attach_manifest(sickbeard_builds[-1], dependencies="git")

        # git
        git_package = PackageFactory(name="git")
        git_versions = [
            VersionFactory(
                package=git_package,
                upstream_version="1.8.4",
                version=3,
                report_url=None,
            ),
            VersionFactory(
                package=git_package,
                upstream_version="2.1.2",
                version=4,
                report_url=None,
            ),
        ]
        git_builds = []
        for version in git_versions:
            builds = BuildFactory.create_batch(
                3,
                version=version,
                active=True,
                buildmanifest=False,
                startable=False,
            )
            git_builds.extend(builds)

        # bitlbee
        bitlbee_package = PackageFactory(name="bitlbee")
        bitlbee_versions = [
            VersionFactory(
                package=bitlbee_package,
                upstream_version="3.2.2",
                version=9,
                report_url=None,
            ),
            VersionFactory(
                package=bitlbee_package,
                upstream_version="3.2.3",
                version=10,
                report_url=None,
            ),
            VersionFactory(
                package=bitlbee_package,
                upstream_version="3.3.0",
                version=11,
            ),
        ]
        bitlbee_builds = []
        for version in bitlbee_versions:
            builds = BuildFactory.create_batch(
                3,
                version=version,
                active=True,
                buildmanifest=False,
                startable=True,
            )
            bitlbee_builds.extend(builds)
    db.session.commit()


@spkrepo.command("depopulate_db")
@with_appcontext
def depopulate_db():
    """Delete all packages from database and file system."""
    if (
        db.session.execute(db.select(Build).filter(Build.storage != "local"))
        .scalars()
        .first()
    ):
        click.echo("Refusing: builds in Object Storage. Use local-only DB.")
        return
    for package in db.session.execute(db.select(Package)).scalars().all():
        db.session.delete(package)
        shutil.rmtree(
            os.path.join(current_app.config["DATA_PATH"], package.name),
            ignore_errors=True,
        )

    db.session.commit()
    click.echo("Done")


@spkrepo.command("create_admin")
@click.option("-u", "--username", prompt=True, default="admin", help="username")
@click.option(
    "-e", "--email", prompt=True, default="admin@synocommunity.com", help="email"
)
@click.option("-p", "--password", prompt=True, hide_input=True, help="password")
@with_appcontext
def create_admin(username, email, password):
    """Create a new super admin user."""
    existing_user = (
        db.session.execute(db.select(User).filter_by(email=email)).scalars().first()
    )
    if existing_user:
        click.echo(f"User '{username}' already exists. No changes made.")
        return

    click.echo("Creating admin user…")
    _create_user(
        username=username,
        email=email,
        password=password,
    )

    user = db.session.execute(db.select(User).filter_by(email=email)).scalars().first()
    if not user:
        raise ValueError(f"No user with email {email}")

    for role_name in ("admin", "package_admin", "developer"):
        role = Role.find(role_name)
        if not role:
            raise ValueError(f"No role with name '{role_name}'")

        if role not in user.roles:
            user.roles.append(role)
            db.session.commit()
            click.echo(f"'{username}' user assigned '{role}' role")

    click.echo("Admin user created")


@spkrepo.command("clean")
@with_appcontext
def clean():
    """Clean data path, removes all packages on filesystem."""
    if (
        db.session.execute(db.select(Build).filter(Build.storage != "local"))
        .scalars()
        .first()
    ):
        click.echo("Refusing: builds in Object Storage. Use local-only DB.")
        return
    # do not remove and recreate the path since it may be a docker volume
    for root, dirs, files in os.walk(
        os.path.join(current_app.config["DATA_PATH"]), topdown=False
    ):
        for name in files:
            os.remove(os.path.join(root, name))
        for name in dirs:
            os.rmdir(os.path.join(root, name))
    click.echo("Done")


@spkrepo.command("ingest_logs")
@with_appcontext
def ingest_logs():
    """Ingest download stats from Object Storage log files.

    Thin command adapter: wires the S3 log source and SQLAlchemy store to
    :func:`spkrepo.application.ingest.ingest_download_logs`.
    """
    from .adapters.download_stats import SqlAlchemyDownloadStatStore
    from .adapters.log_source import S3LogSource
    from .application.ingest import ingest_download_logs
    from .views.nas import clear_catalog_cache

    ingest_download_logs(
        S3LogSource.from_config(current_app.config),
        SqlAlchemyDownloadStatStore(db.session, db.engine),
        clear_catalog_cache,
    )

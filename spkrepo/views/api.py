# -*- coding: utf-8 -*-
"""SPK upload API adapter (Flask-RESTful).

Implements ``POST /api/packages``. Parses raw request bytes with
:mod:`spkrepo.adapters.spk_io`, delegates the upload pipeline to
:func:`spkrepo.application.upload.create_upload`, and maps typed outcomes to
HTTP status codes.
"""

import io
from functools import wraps

from flask import Blueprint, current_app, request
from flask_login import login_user
from flask_principal import Identity, identity_changed
from flask_restful import Api, Resource, abort
from flask_security import current_user

from ..adapters.spk_io import SPK
from ..adapters.upload_files import LocalUploadFiles
from ..adapters.upload_store import SqlAlchemyUploadStore
from ..application.upload import (
    UploadConflictError,
    UploadPermissionError,
    UploadSigningError,
    UploadStorageError,
    UploadValidationError,
    create_upload,
)
from ..exceptions import SPKParseError
from ..ext import db
from ..models import user_datastore

api = Blueprint("api", __name__)


def api_auth_required(f):
    """Require HTTP Basic auth with a ``developer``-role API key (else 401)."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.authorization and request.authorization.type == "basic":
            user = user_datastore.find_user(api_key=request.authorization.username)
            if user and user.has_role("developer"):
                login_user(user)
                identity_changed.send(
                    current_app._get_current_object(),
                    identity=Identity(user.fs_uniquifier),
                )
                return f(*args, **kwargs)
        abort(401)

    return wrapper


class Packages(Resource):
    """Packages resource"""

    def post(self):
        """Post a :abbr:`SPK (Synology Package)` to the repository.

        First a :class:`~spkrepo.models.Package` is created if not existing already,
        based on the :attr:`~spkrepo.models.Package.name`. Only users with the
        ``package_admin`` role can create new packages (and become its author);
        other users must be listed as :attr:`~spkrepo.models.Package.maintainers`
        of the existing package to publish to it.

        Then a :class:`~spkrepo.models.Version` is created with its appropriate
        relationships if not existing already, based on the
        :attr:`~spkrepo.models.Version.package` and the
        :attr:`~spkrepo.models.Version.version`.

        Lastly, a :class:`~spkrepo.models.Build` is created with its appropriate
        relationships and files saved on the filesystem.

        .. note::

           The created :class:`~spkrepo.models.Build` is not
           :attr:`~spkrepo.models.Build.active` by default

        **Example response:**

        .. sourcecode:: http

            HTTP/1.1 201 CREATED
            Content-Length: 97

            {
                "architectures": ["88f628x"],
                "firmware": "3.1-1594",
                "package": "btsync",
                "version": "1.4.103-10"
            }

        :statuscode 201: SPK registered
        :statuscode 400: Request contained no body
        :statuscode 403: Insufficient permission
        :statuscode 409: A :class:`~spkrepo.models.Build` already exists
        :statuscode 422: Invalid or malformed SPK
        :statuscode 500: Signing or filesystem issue
        """
        if not request.data:
            abort(400, message="No data to process")

        try:
            spk = SPK(io.BytesIO(request.data))
        except SPKParseError as e:
            abort(422, message=str(e))

        signer = None
        if current_app.config["GNUPG_PATH"] is not None:
            timestamp_url = current_app.config["GNUPG_TIMESTAMP_URL"]
            gnupg_path = current_app.config["GNUPG_PATH"]

            def sign_package(target):
                target.sign(timestamp_url, gnupg_path)

            signer = sign_package

        try:
            result = create_upload(
                spk,
                current_user,
                store=SqlAlchemyUploadStore(db.session),
                files=LocalUploadFiles(current_app.config["DATA_PATH"]),
                signer=signer,
            )
        except UploadValidationError as e:
            abort(422, message=str(e))
        except UploadPermissionError as e:
            abort(403, message=str(e))
        except UploadConflictError as e:
            abort(409, message=str(e))
        except UploadSigningError as e:
            abort(500, message="Failed to sign package", details=e.details)
        except UploadStorageError as e:
            abort(500, message="Failed to save files", details=e.details)

        return result.to_dict(), 201


restful_api = Api(api, decorators=[api_auth_required])
restful_api.add_resource(Packages, "/packages")

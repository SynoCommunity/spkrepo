Deployment
==========

Architecture
------------
The production stack consists of:

- **PostgreSQL** — primary database
- **Redis** — Celery broker and Flask cache backend
- **Gunicorn** — WSGI server, reverse-proxied behind **nginx**
- **Celery worker** — processes background tasks on the ``ops`` queue
- **nginx** — reverse proxy and static file server
- **CDN** — edge caching for the NAS catalog endpoint
- **Object Storage** — S3-compatible storage (e.g. Fastly Object Storage) for SPK packages

Configuration
-------------
The ``SPKREPO_CONFIG`` environment variable points to a Python config file with production settings:

.. code-block:: console

    export SPKREPO_CONFIG=/etc/spkrepo/production.cfg

A minimal production config file looks like this:

.. code-block:: python

    SECRET_KEY = "replace-with-a-long-random-string"
    SECURITY_PASSWORD_SALT = "replace-with-another-long-random-string"
    SQLALCHEMY_DATABASE_URI = "postgresql+psycopg2://spkrepo:password@db/spkrepo"

    # Session hardening (serve production over HTTPS)
    SESSION_COOKIE_SECURE = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"

    # Celery. This dict *replaces* the built-in default, so keep the keys the
    # admin Task Status page relies on (result_backend) plus the queues and
    # ops task routing.
    CELERY = {
        "broker_url": "redis://redis:6379/1",
        "result_backend": "redis://redis:6379/1",
        "result_expires": 86400,
        "task_queues": {"celery": {}, "ops": {}},
        "task_default_queue": "celery",
        "task_routes": {"spkrepo.views.tasks.*": {"queue": "ops"}},
    }

    # Rate limiting (per-IP counters shared across workers; memory fallback
    # covers redis outages)
    RATELIMIT_STORAGE_URI = "redis://redis:6379/2"

    # Cloudflare Turnstile (bot protection on registration) — keys from the
    # Turnstile widget dashboard, "Add widget manually"
    TURNSTILE_SITE_KEY = "your-turnstile-site-key"
    TURNSTILE_SECRET_KEY = "your-turnstile-secret-key"
    # Must match the hostname the widget is registered for
    TURNSTILE_HOSTNAME = "example.com"

    # S3-compatible object storage (packages)
    OBJECT_STORAGE_PACKAGES_ENDPOINT = "https://s3.example.com"
    OBJECT_STORAGE_PACKAGES_REGION = "us-east-1"
    OBJECT_STORAGE_PACKAGES_BUCKET = "spkrepo-packages"
    OBJECT_STORAGE_PACKAGES_ACCESS_KEY = "your-access-key"
    OBJECT_STORAGE_PACKAGES_SECRET_KEY = "your-secret-key"
    CDN_PURGE_TOKEN = "your-cdn-api-token"
    PACKAGES_CDN_HOST = "packages.example.com"

    # S3-compatible object storage (CDN access logs, for ingest_logs)
    OBJECT_STORAGE_LOGS_ENDPOINT = "https://s3.example.com"
    OBJECT_STORAGE_LOGS_REGION = "us-east-1"
    OBJECT_STORAGE_LOGS_BUCKET = "spkrepo-logs"
    OBJECT_STORAGE_LOGS_PREFIX = "logs/"
    OBJECT_STORAGE_LOGS_ACCESS_KEY = "your-read-key"
    OBJECT_STORAGE_LOGS_SECRET_KEY = "your-read-secret"

    # GPG signing
    GNUPG_PATH = "/path/to/gnupg-home"
    GNUPG_FINGERPRINT = "ABCDEF1234567890"
    GNUPG_TIMESTAMP_URL = "https://timestamp.synology.com/timestamp.php"

Container images
----------------
Multi-arch images are published to ``ghcr.io/synocommunity/spkrepo`` by the
``Publish`` workflow, which runs when a GitHub **Release** is published, not
when a tag is pushed. Publish the release after merging the version bump so the
image tag (for example ``v0.9.1``) exists before you deploy it.

Gunicorn
--------
Run Gunicorn with enough workers to handle concurrent NAS catalog requests:

.. code-block:: console

    gunicorn "spkrepo:create_app()" \
        --workers 4 \
        --bind 0.0.0.0:8000 \
        --access-logfile - \
        --error-logfile -

nginx
-----
A minimal nginx reverse proxy configuration:

.. code-block:: nginx

    server {
        listen 80;
        server_name packages.example.com;
        # Redirect to HTTPS at the TLS-terminating edge/proxy in production.

        client_max_body_size 200M;  # allow large SPK uploads

        location / {
            proxy_pass http://127.0.0.1:8000;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
        }
    }

Celery workers
--------------
Start the worker:

.. code-block:: console

    uv run celery -A celery_app:celery_app worker -Q ops --loglevel=info

Database migrations
-------------------
Always run migrations before starting the application after an upgrade:

.. code-block:: console

    uv run flask db upgrade

See :doc:`migrations` for full migration reference.

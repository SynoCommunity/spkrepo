Architecture
============

spkrepo follows a hexagonal (ports-and-adapters) layout. Dependencies point
inwards: transports depend on the application layer, which depends on the
domain, and the domain depends on nothing.

.. code-block:: text

    transports      views/ (Flask), cli.py (click), celery tasks
                    |  (wire adapters via composition.py)
                    v
    application     orchestration use-cases + port contracts
                    |
                    v
    domain          pure business logic
                    ^
                    | implemented by
    adapters        DB / filesystem / S3 / tar / GPG / HTTP I/O
                    (implement application.ports; depend on domain)

Layers
------

**Domain** (``spkrepo.domain``)
    Pure functions and value objects: no Flask, database, filesystem, or
    network imports. This is where the business rules live (SPK parsing,
    firmware/version handling, conflict detection, catalog shaping, download
    aggregation). Importable without an application context — see
    :doc:`domain`.

**Application** (``spkrepo.application``)
    Use-case orchestration over the domain and the port contracts
    (``application.ports``), still free of infrastructure imports. See
    :doc:`application`.

**Adapters** (``spkrepo.adapters``)
    All reusable I/O: SPK tar handling, lookup/read repositories, use-case
    stores and files, object storage/CDN, mail/request adapters, ORM writers,
    and seed data. Implements the ports declared in
    ``spkrepo.application.ports``. See :doc:`utils`.

**Composition** (``spkrepo.composition``)
    Single composition root that wires transports to concrete adapters:
    use-case helpers, read projections, parser/storage/mail/request adapters,
    and task collaborators.

**Transports**
    Flask blueprints and Celery tasks in :doc:`operations` (``views/``,
    ``cli.py``). They resolve infrastructure state, call the application and
    domain layers, and map typed outcomes/errors to HTTP flashes, status codes,
    or task result payloads. They import adapters through
    :mod:`spkrepo.composition` (or direct pure domain/application APIs), never
    concrete adapter modules.

**Flask integration modules**
    ``spkrepo.app``, ``spkrepo.ext``, ``spkrepo.models``, ``spkrepo.config``,
    and ``spkrepo.filters`` remain at the package root because they are the
    Flask application factory, extension singletons, SQLAlchemy schema, and
    Jinja presentation layer; they are intentionally not reusable I/O
    adapters.

Where things live
-----------------

+---------------------------+-----------------------------------------------------------------------------+
| Concern                   | Module                                                                      |
+===========================+=============================================================================+
| SPK parse / INFO rules    | ``domain.spk``                                                              |
+---------------------------+-----------------------------------------------------------------------------+
| Shared parsing / helpers  | ``domain.shared_kernel``                                                    |
+---------------------------+-----------------------------------------------------------------------------+
| Version consistency       | ``domain.versions``                                                         |
+---------------------------+-----------------------------------------------------------------------------+
| Upload conflicts / authz  | ``domain.upload``                                                           |
+---------------------------+-----------------------------------------------------------------------------+
| Browsing / registration   | ``domain.browsing``, ``domain.registration``                                |
+---------------------------+-----------------------------------------------------------------------------+
| NAS catalog shaping       | ``domain.catalog``                                                          |
+---------------------------+-----------------------------------------------------------------------------+
| CDN log aggregation       | ``domain.downloads``                                                        |
+---------------------------+-----------------------------------------------------------------------------+
| Client IP / storage rules | ``domain.access``, ``domain.storage_policy``                                |
+---------------------------+-----------------------------------------------------------------------------+
| Use-case port contracts   | ``application.ports``                                                       |
+---------------------------+-----------------------------------------------------------------------------+
| Planners                  | ``application.activation``, ``application.signing``, ``application.charts`` |
+---------------------------+-----------------------------------------------------------------------------+
| Use cases                 | ``application.ingest``, ``application.tasks``, ``application.upload``       |
+---------------------------+-----------------------------------------------------------------------------+
| Adapter composition       | ``composition``                                                             |
+---------------------------+-----------------------------------------------------------------------------+
| Tar I/O                   | ``adapters.spk_io``                                                         |
+---------------------------+-----------------------------------------------------------------------------+
| Lookups / writers         | ``adapters.repositories``, ``adapters.persistence``                         |
+---------------------------+-----------------------------------------------------------------------------+
| Read repositories         | ``adapters.package_repository``, ``adapters.catalog_repository``,           |
|                           | ``adapters.admin_repository``                                               |
+---------------------------+-----------------------------------------------------------------------------+
| Task I/O adapters         | ``adapters.task_store``, ``adapters.task_files``                            |
+---------------------------+-----------------------------------------------------------------------------+
| Upload I/O adapters       | ``adapters.upload_store``, ``adapters.upload_files``                        |
+---------------------------+-----------------------------------------------------------------------------+
| Ingest I/O adapters       | ``adapters.download_stats``, ``adapters.log_source``                        |
+---------------------------+-----------------------------------------------------------------------------+
| Storage / HTTP / mail     | ``adapters.storage``, ``adapters.net``, ``adapters.mail``                   |
+---------------------------+-----------------------------------------------------------------------------+
| HTTP endpoints            | :doc:`api` (``views/api``, ``views/nas``)                                   |
+---------------------------+-----------------------------------------------------------------------------+
| Admin UI / actions        | :doc:`admin` (``views/admin/`` package)                                     |
+---------------------------+-----------------------------------------------------------------------------+
| Background tasks          | :doc:`operations` (``views/tasks``)                                         |
+---------------------------+-----------------------------------------------------------------------------+

Testing
-------
Tests mirror the layering and the testing pyramid under the top-level
``tests/`` directory:

- **Pure unit tests:** ``tests/domain/``, ``tests/application/``, and
  ``tests/presentation/test_filters.py`` (no Flask app, DB, or I/O).
- **Architecture guards:** ``tests/architecture/test_import_isolation.py``
  enforces pure-layer imports and the transport→adapter boundary;
  ``tests/architecture/test_celery_routing.py`` guards task queue wiring.
- **Integration tests:** ``tests/integration/`` exercises one cross-boundary
  invariant each through Flask, SQLAlchemy, or an adapter.
- **End-to-end tests:** ``tests/e2e/test_e2e.py`` covers two happy-path
  workflows.

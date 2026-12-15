Architecture
============

spkrepo follows a hexagonal (ports-and-adapters) layout. Dependencies point
inwards: transports depend on the application layer, which depends on the
domain, and the domain depends on nothing.

.. code-block:: text

    transports      views/ (Flask), cli.py (click), celery tasks
                    |  (wire adapters via composition.py)
                    v
    application     orchestration use-cases (plan + execute)
                    |
                    v
    domain          pure business logic + port contracts
                    ^
                    | implemented by
    adapters        DB / filesystem / S3 / tar / GPG / HTTP I/O

Layers
------

**Domain** (``spkrepo.domain``)
    Pure functions and value objects: no Flask, database, filesystem, or
    network imports. This is where the business rules live (SPK parsing,
    firmware/version handling, conflict detection, catalog shaping, download
    aggregation). Importable without an application context — see
    :doc:`domain`.

**Application** (``spkrepo.application``)
    Use-case orchestration over the domain and the port contracts, still free
    of infrastructure imports. See :doc:`application`.

**Adapters** (``spkrepo.adapters``)
    All I/O: SPK tar handling, lookup/read repositories, use-case stores and
    files, ORM writers, and seed data. Implements the ports declared in
    ``spkrepo.domain.ports``. See :doc:`utils`.

**Composition** (``spkrepo.composition``)
    Small composition-root helpers that wire concrete adapters to application
    use cases so transports do not import I/O adapters directly.

**Transports**
    Flask blueprints and Celery tasks in :doc:`operations` (``views/``,
    ``cli.py``). They resolve infrastructure state, compose adapters, call the
    application layer, and map typed outcomes/errors to HTTP flashes, status
    codes, or task result payloads.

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
| Domain port contracts     | ``domain.ports``                                                            |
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
| Read repositories         | ``adapters.package_repository``, ``adapters.catalog_repository``            |
+---------------------------+-----------------------------------------------------------------------------+
| Task I/O adapters         | ``adapters.task_store``, ``adapters.task_files``                            |
+---------------------------+-----------------------------------------------------------------------------+
| Upload I/O adapters       | ``adapters.upload_store``, ``adapters.upload_files``                        |
+---------------------------+-----------------------------------------------------------------------------+
| Ingest I/O adapters       | ``adapters.download_stats``, ``adapters.log_source``                        |
+---------------------------+-----------------------------------------------------------------------------+
| HTTP endpoints            | :doc:`api` (``views/api``, ``views/nas``)                                   |
+---------------------------+-----------------------------------------------------------------------------+
| Admin UI / actions        | :doc:`admin` (``views/admin/`` package)                                     |
+---------------------------+-----------------------------------------------------------------------------+
| Background tasks          | :doc:`operations` (``views/tasks``)                                         |
+---------------------------+-----------------------------------------------------------------------------+

Testing
-------
Tests mirror the layering: ``test_domain`` / ``test_application`` are pure
units (no app, DB, or I/O), the remaining suites are integration tests of
one cross-boundary invariant each, and ``test_e2e`` covers two happy-path
workflows end to end.

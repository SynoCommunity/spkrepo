Persistence Adapters
====================
.. module:: spkrepo.adapters

Tar I/O, repository lookups/read queries, use-case stores and file
adapters, ORM writers, and seed data, split out of the former
``spkrepo.utils`` grab-bag during the hexagonal refactor. Concrete
adapters are wired to use cases through :mod:`spkrepo.composition`.

SPK Archives
------------

.. automodule:: spkrepo.adapters.spk_io
    :members:

Lookups and Writers
-------------------

.. automodule:: spkrepo.adapters.repositories
    :members:

.. automodule:: spkrepo.adapters.persistence
    :members:

Read Repositories
-----------------

.. automodule:: spkrepo.adapters.package_repository
    :members:

.. automodule:: spkrepo.adapters.catalog_repository
    :members:

.. automodule:: spkrepo.adapters.admin_repository
    :members:

Use-case Adapters
-----------------

.. automodule:: spkrepo.adapters.task_store
    :members:

.. automodule:: spkrepo.adapters.task_files
    :members:

.. automodule:: spkrepo.adapters.upload_store
    :members:

.. automodule:: spkrepo.adapters.upload_files
    :members:

.. automodule:: spkrepo.adapters.download_stats
    :members:

.. automodule:: spkrepo.adapters.log_source
    :members:

Seed
----

.. automodule:: spkrepo.adapters.seed
    :members:

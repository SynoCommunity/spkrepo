Application Layer
=================
.. module:: spkrepo.application

Use-case orchestration over the :doc:`domain` layer and port contracts.
Transports (views, tasks, CLI) resolve infrastructure state and wire concrete
adapters (through :mod:`spkrepo.composition`), then call these planners and
use cases — no Flask, database, filesystem, or network access here.

Activation
----------

.. automodule:: spkrepo.application.activation
    :members:

Signing
-------

.. automodule:: spkrepo.application.signing
    :members:

Charts
------

.. automodule:: spkrepo.application.charts
    :members:

Download-log Ingestion
----------------------

.. automodule:: spkrepo.application.ingest
    :members:

Background Tasks
----------------

.. automodule:: spkrepo.application.tasks
    :members:

Ports
-----

.. automodule:: spkrepo.application.ports
    :members:

Upload
------

.. automodule:: spkrepo.application.upload
    :members:

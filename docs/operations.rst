Storage & Tasks
===============

Object Storage
--------------

.. automodule:: spkrepo.adapters.storage
    :members:

Background Tasks
----------------

The Celery task definitions are thin transport adapters; metadata resync,
upload and rehome orchestration lives in :mod:`spkrepo.application.tasks`.

.. automodule:: spkrepo.views.tasks
    :members:

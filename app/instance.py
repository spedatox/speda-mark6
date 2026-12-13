"""This process's identity, so a probe can tell this server apart from anything else that answers.

A parked domain, a registrar's landing page or a stale proxy can all return 200 on a health
path. Only this process knows this id, so a hostname that returns it really reaches here.
"""
from uuid import uuid4

INSTANCE_ID = uuid4().hex

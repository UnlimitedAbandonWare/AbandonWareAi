"""Apply integration-only safety rules to Python test subprocesses."""
import os

if os.environ.get("RE_GOT_INTEGRATION_GUARD") == "1":
    from safety import install

    install()

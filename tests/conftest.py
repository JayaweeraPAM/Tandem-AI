"""pytest only: every test run gets its own empty profile, set before any Tandem module is imported.

The test files used to do this themselves, but when several run in one process the first import of `settings` decides
the path, and a file without the override made a later one write its fake server into the user's real settings.json."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="tandem-tests-")
os.environ["APPDATA"] = _tmp
os.environ["TANDEM_PROXY_DIR"] = _tmp
os.environ["TANDEM_KEYRING_SERVICE"] = "TandemAI-test"

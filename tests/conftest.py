import os
import tempfile

# Django reads its settings once per process; give the test run its own database and secret key.
os.environ["PENLIFT_DATA"] = tempfile.mkdtemp(prefix="penlift-test-")
os.environ.pop("PENLIFT_PASSWORD", None)

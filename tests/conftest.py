import os
import tempfile

# Settings must be set before the app is imported.
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["ENFORCE_HOURS"] = "false"

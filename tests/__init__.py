"""Point the app at a throwaway data folder before any finmgr module is imported."""
import atexit
import os
import shutil
import tempfile

_dir = tempfile.mkdtemp(prefix="finmgr-test-")
os.environ["FINMGR_DATA_DIR"] = _dir
atexit.register(shutil.rmtree, _dir, True)

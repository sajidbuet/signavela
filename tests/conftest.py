import os
import shutil
import sys
import tempfile

ROOT = tempfile.mkdtemp(prefix="signage-test-")
for k, sub in (("SIGNAGE_VAR_DIR", "var"), ("SIGNAGE_RUN_DIR", "run"), ("SIGNAGE_ETC_DIR", "etc"),
               ("SIGNAGE_OPT_DIR", "opt")):
    os.environ[k] = os.path.join(ROOT, sub)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "lib"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_dirs():
    for sub in ("var", "run", "etc", "opt"):
        p = os.path.join(ROOT, sub)
        shutil.rmtree(p, ignore_errors=True)
        os.makedirs(p)
    os.makedirs(os.path.join(ROOT, "run"), exist_ok=True)
    os.environ.pop("SIGNAGE_FAKE_NOW", None)
    yield

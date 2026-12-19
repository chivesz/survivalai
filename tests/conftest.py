import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from survivalai.config import Paths  # noqa: E402


@pytest.fixture
def paths(tmp_path):
    cfg = {"DATA_DIR": str(tmp_path / "srv"), "LOG_DIR": str(tmp_path / "log"),
           "STATE_DIR": str(tmp_path / "state")}
    p = Paths(cfg)
    p.ensure()
    return p


@pytest.fixture
def base_cfg(paths):
    return {
        "DATA_DIR": str(paths.data), "STATE_DIR": str(paths.state), "LOG_DIR": str(paths.logs),
        "BACKEND": "nvidia", "MODEL_ID": "qwen4-35b-a3b", "MODEL_FLAVOR": "uncensored",
        "MODEL_BOTH_FLAVORS": "yes", "MODEL_NGL": "99", "MODEL_N_CPU_MOE": "37",
        "MODEL_CTX": "65536", "HOSTNAME_BASE": "survivalai", "HTTPS": "yes",
        "PACKS": "fm21-76,appropedia",
    }

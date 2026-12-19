"""Write a compose .env for a backend (used by CI to validate the compose files)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from survivalai import render  # noqa: E402
from survivalai.config import Paths  # noqa: E402

backend, out = sys.argv[1], Path(sys.argv[2])
cfg = {"DATA_DIR": str(out.parent), "BACKEND": backend.split("-")[0],
       "AMD_RUNTIME": "vulkan" if backend.endswith("vulkan") else "rocm",
       "HOSTNAME_BASE": "survivalai", "HTTPS": "yes", "OWUI_SECRET_KEY": "x"}
out.write_text(render.compose_env(cfg, Paths(cfg)))

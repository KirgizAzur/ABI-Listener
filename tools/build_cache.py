"""Build (or refresh) the template cache without starting the web server."""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from listener import config as C
from listener.library import ReferenceLibrary


def main() -> int:
    t0 = time.perf_counter()
    lib = ReferenceLibrary(C.BASE_DIR)
    print("library:", lib.status())
    print(f"total {time.perf_counter() - t0:.3f}s")
    return 0 if lib.templates else 2


if __name__ == "__main__":
    raise SystemExit(main())

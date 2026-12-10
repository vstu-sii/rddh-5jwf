"""One-command entry point: python scripts/demo-seed/seed.py --help."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.demo_seed.cli import main  # noqa: E402

if __name__ == "__main__":
    main()

"""Create secrets and explicitly raised synthetic-only budgets for an isolated Lab 5 stand."""

import argparse
from pathlib import Path

from scripts.init_environment import create


def main(args):
    target = Path(args.output)
    if not target.name.startswith(".env.lab5"):
        raise ValueError("Use an ignored .env.lab5* file for experiment secrets")
    create("staging", target, args.port_offset)
    with target.open("a", encoding="utf-8") as file:
        file.write(
            "APP_IMAGE=rddh-app:lab5\nOCR_IMAGE=rddh-ocr:lab5\nRELEASE_ID=lab5-experiments\n"
            "DAILY_REQUEST_LIMIT=100000\nDAILY_LLM_REQUEST_LIMIT=100000\nDAILY_TOKEN_LIMIT=10000000\n"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=".env.lab5")
    parser.add_argument("--port-offset", type=int, default=300)
    main(parser.parse_args())

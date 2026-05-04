import sys

import agent.config as cfg
from agent.cli import run_cli_menu
from agent.runtime import configure_logging, run_service


def main() -> None:
    cfg.load_runtime_config()
    if len(sys.argv) > 1 and sys.argv[1] in {"--start", "start"}:
        run_service()
        return

    configure_logging()
    run_cli_menu()

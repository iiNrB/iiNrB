import argparse
import logging
import sys

from . import bot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="doomsday_bot",
        description="Avengers: Doomsday ticket-alert bot for Star Cineplex (Bangladesh)",
    )
    parser.add_argument("--config", default="config.toml", help="Path to config.toml (default: config.toml)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("inspect", help="Fetch the real pages and save them to inspect_out/ for review")
    sub.add_parser("test-email", help="Send a test email to verify Gmail SMTP credentials")

    run_p = sub.add_parser("run", help="Run the bot (loops with jittered polling by default)")
    run_p.add_argument("--once", action="store_true", help="Check once and exit (used by the GitHub Actions workflow)")

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    cfg = bot.load_config(args.config)

    if args.command == "inspect":
        bot.cmd_inspect(cfg)
    elif args.command == "test-email":
        bot.cmd_test_email(cfg)
    elif args.command == "run":
        bot.cmd_run(cfg, once=args.once)

    return 0


if __name__ == "__main__":
    sys.exit(main())

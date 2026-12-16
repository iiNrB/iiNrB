import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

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

    sub.add_parser("set-password", help="Store the Gmail login in Windows Credential Manager (you type it)")
    sub.add_parser("shows", help="Show live showtimes, your matches and the seats it would pick")

    run_p = sub.add_parser("run", help="Run the bot (loops with jittered polling by default)")
    run_p.add_argument("--once", action="store_true", help="Check once and exit (used by the GitHub Actions workflow)")

    run_p.add_argument("--dry-run", action="store_true", help="Print the emails instead of sending them")
    run_p.add_argument("--log-file", help="Also write the log to this file (used by the scheduled task)")

    args = parser.parse_args(argv)

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # None under pythonw
        handlers.append(logging.StreamHandler())
    if getattr(args, "log_file", None):
        handlers.append(RotatingFileHandler(args.log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8"))

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )

    if args.command == "set-password":
        bot.cmd_set_password()
        return 0

    cfg = bot.load_config(args.config)

    if args.command == "inspect":
        bot.cmd_inspect(cfg)
    elif args.command == "test-email":
        bot.cmd_test_email(cfg)
    elif args.command == "run":
        bot.cmd_run(cfg, once=args.once, dry_run=args.dry_run)
    elif args.command == "shows":
        bot.cmd_shows(cfg)

    return 0


if __name__ == "__main__":
    sys.exit(main())

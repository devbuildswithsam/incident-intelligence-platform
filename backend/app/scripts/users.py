"""Manage Incident Intelligence users from the command line (OPS-85).

    uv run python -m app.scripts.users create you@example.com --role admin
    uv run python -m app.scripts.users create ana@example.com --name "Ana" --role engineer
    uv run python -m app.scripts.users list
    uv run python -m app.scripts.users set-password ana@example.com

In Docker:

    docker compose exec backend python -m app.scripts.users create you@example.com --role admin

The password is typed at a hidden prompt (twice), or read from standard input
with `--password-stdin` (for automation: `echo "$PW" | ... --password-stdin`).
It is never a command-line argument, because those show up in shell
history and in the process list.
"""

import argparse
import getpass
import sys
from collections.abc import Sequence

from app.core.errors import RequestRejected, RuleViolation
from app.core.request_context import acting_as
from app.db.session import get_sessionmaker
from app.models.user import Role
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService

ACTOR = "cli"


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Password (12+ characters): ")
    if getpass.getpass("Repeat it: ") != first:
        raise SystemExit("The passwords don't match.")
    return first


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.users", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="create a user")
    create.add_argument("email")
    create.add_argument("--role", choices=[role.value for role in Role], default="engineer")
    create.add_argument("--name", help="display name (default: the part before @)")
    create.add_argument("--password-stdin", action="store_true")

    commands.add_parser("list", help="list users")

    change = commands.add_parser("set-password", help="set a new password (ends their sessions)")
    change.add_argument("email")
    change.add_argument("--password-stdin", action="store_true")

    args = parser.parse_args(argv)

    with get_sessionmaker()() as session, acting_as(ACTOR):
        service = AuthService(session)
        try:
            if args.command == "list":
                users = UserRepository(session).list_all()
                for user in users:
                    state = "active" if user.is_active else "inactive"
                    print(f"{user.id:>4}  {user.email:<40} {user.role:<9} {state}")
                print(f"{len(users)} user(s).")
            elif args.command == "create":
                password = read_password(args.password_stdin)
                user = service.create_user(args.email, password, Role(args.role), args.name)
                print(f"Created {user.role} {user.email} (id {user.id}).")
            else:
                user = UserRepository(session).by_email(args.email)
                if user is None:
                    print(f"No user {args.email}.")
                    return 1
                service.set_password(user, read_password(args.password_stdin))
                print(f"Password changed for {user.email}; their sessions were ended.")
        except RuleViolation as error:
            print(f"Not done: {error.message}")
            return 2
        except RequestRejected as error:
            print(f"Not done: {error.message}")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

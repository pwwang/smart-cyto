"""CLI for issuing, revoking, and listing per-account MCP bearer tokens."""

from __future__ import annotations

import argparse
import secrets
import sys

from src import users


def _issue(args: argparse.Namespace) -> int:
    user = users.get_user_by_username(args.username)
    if user is None:
        if not args.create:
            print(
                f"ERROR: unknown user {args.username!r} "
                "(pass --create to create the account)",
                file=sys.stderr,
            )
            return 1
        user = users.create_user(
            args.username, secrets.token_urlsafe(24), role="user"
        )
    token = users.issue_token(user["id"], label=args.label)
    if args.verbose:
        print(
            f"user={user['username']} id={user['id']} "
            f"label={args.label or ''} token={token}"
        )
    else:
        print(token)
    return 0


def _revoke(args: argparse.Namespace) -> int:
    user = users.get_user_by_username(args.username)
    if user is None:
        print(f"ERROR: unknown user {args.username!r}", file=sys.stderr)
        return 1
    count = users.revoke_user_tokens(user["id"])
    print(f"revoked {count} token(s) for {user['username']}")
    return 0


def _list(_args: argparse.Namespace) -> int:
    counts = users.list_user_token_counts()
    for user in users.list_users():
        disabled = "true" if user["disabled"] else "false"
        print(
            f"{user['username']}\t{user['id']}\trole={user['role']}"
            f"\tdisabled={disabled}\ttokens={counts.get(user['id'], 0)}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage MCP bearer tokens")
    sub = parser.add_subparsers(dest="command", required=True)

    p_issue = sub.add_parser("issue", help="Issue a token for a user")
    p_issue.add_argument("username")
    p_issue.add_argument(
        "--create", action="store_true", help="Create the user if missing"
    )
    p_issue.add_argument("--label", default=None)
    p_issue.add_argument("--verbose", action="store_true")
    p_issue.set_defaults(func=_issue)

    p_revoke = sub.add_parser("revoke", help="Revoke all tokens for a user")
    p_revoke.add_argument("username")
    p_revoke.set_defaults(func=_revoke)

    p_list = sub.add_parser("list", help="List users and token counts")
    p_list.set_defaults(func=_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

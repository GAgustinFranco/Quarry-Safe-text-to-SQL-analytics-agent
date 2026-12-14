"""Create a user: `uv run python -m quarry_api.auth.cli user@example.com`.

There is no public sign-up endpoint. The password is read from QUARRY_USER_PASSWORD or prompted
(never passed as an argument, so it stays out of shell history and process lists).
"""

import argparse
import asyncio
import getpass
import os
import sys

from sqlalchemy.ext.asyncio import AsyncSession

from quarry_api.auth.store import AuthStore
from quarry_api.config import get_settings
from quarry_api.db import create_engine


async def create_user(email: str, password: str) -> None:
    engine = create_engine(get_settings())
    try:
        async with AsyncSession(engine) as session:
            user = await AuthStore(session).create_user(email, password)
            created = f"created user {user.email} ({user.id})"  # read before commit expires them
            await session.commit()
            print(created)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Quarry user.")
    parser.add_argument("email")
    args = parser.parse_args()
    password = os.environ.get("QUARRY_USER_PASSWORD") or getpass.getpass("Password: ")
    try:
        asyncio.run(create_user(args.email, password))
    except ValueError as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()

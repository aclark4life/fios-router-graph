"""The `fios-router-graph` command (Typer CLI).

With no subcommand it:

  1. Makes sure MongoDB is reachable. With no MONGODB_URI and nothing on
     localhost:27017, it uses a local MongoDB that `mongodb-runner` keeps
     running under the id fios-router-graph-dev, starting it if needed, so
     every command (the server, `collect`) shares one database. Stop it with
     `npx mongodb-runner stop --id fios-router-graph-dev`.
  2. Applies database migrations.
  3. Starts Django's development server and opens it in a browser.

`fios-router-graph django <command>` forwards to Django's manage.py commands
(`migrate`, `createsuperuser`, `makemigrations`, ...). Pass `--debug` for full
tracebacks instead of short error messages.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser

import typer

NAME = "fios-router-graph"
HOST = "127.0.0.1"
PORT = "8000"
DEFAULT_MONGODB_URI = "mongodb://localhost:27017/"
RUNNER_ID = "fios-router-graph-dev"

app = typer.Typer(
    name=NAME,
    help="Traffic graphs and a device list for a Verizon Fios router.",
    add_completion=False,
)


class FriendlyError(Exception):
    """An error whose message alone (no traceback) should be shown."""


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    debug: bool = typer.Option(False, "--debug", help="Show full tracebacks and verbose output."),
) -> None:
    ctx.obj = {"debug": debug}
    if ctx.invoked_subcommand is None:
        _safe_run(_serve, debug=debug)


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=f"Forward to a Django manage.py command, e.g. `{NAME} django createsuperuser`.",
)
def django(ctx: typer.Context) -> None:
    _safe_run(_run_django_command, ctx.args, debug=ctx.obj["debug"])


def _safe_run(func, *args, debug: bool, **kwargs) -> None:
    try:
        func(*args, debug=debug, **kwargs)
    except KeyboardInterrupt:
        print()
    except FriendlyError as exc:
        _fail(str(exc))
    except Exception as exc:  # noqa: BLE001 - intentionally broad at the top level
        if debug:
            raise
        _fail(f"unexpected error ({exc}). Re-run with --debug for details.")


def _run_django_command(args: list[str], *, debug: bool) -> None:
    _ensure_mongodb(debug=debug)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fios_router_graph.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line([NAME, *args])


def _serve(*, debug: bool) -> None:
    _ensure_mongodb(debug=debug)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fios_router_graph.settings")
    import django

    django.setup()
    from django.core.management import call_command

    verbosity = 1 if debug else 0
    # The autoreloader re-runs this module in a child process (RUN_MAIN=true)
    # after every code change; do the one-time setup only in the parent.
    if os.environ.get("RUN_MAIN") != "true":
        call_command("migrate", interactive=False, verbosity=verbosity)
        url = f"http://{HOST}:{PORT}/"
        print(f"{NAME} running at {url} (Ctrl+C to stop)")
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    call_command("runserver", f"{HOST}:{PORT}", use_reloader=True, verbosity=verbosity)


def _mongo_reachable(uri: str, timeout: float = 1.0) -> bool:
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    client = MongoClient(uri, serverSelectionTimeoutMS=int(timeout * 1000))
    try:
        client.admin.command("ping")
        return True
    except PyMongoError:
        return False
    finally:
        client.close()


def _ensure_mongodb(*, debug: bool) -> None:
    """Point MONGODB_URI at a reachable MongoDB, starting one if needed."""
    uri = os.environ.get("MONGODB_URI")
    if uri:
        if _mongo_reachable(uri):
            return
        raise FriendlyError(f"could not reach MongoDB at {uri!r}. Is it running?")

    if _mongo_reachable(DEFAULT_MONGODB_URI):
        os.environ["MONGODB_URI"] = DEFAULT_MONGODB_URI
        return

    npx = shutil.which("npx")
    if not npx:
        raise FriendlyError(
            "no MongoDB is running locally, and npx (Node.js) isn't installed to start one.\n"
            "  Start MongoDB yourself and set MONGODB_URI, or install Node.js."
        )
    uri = _runner_uri(npx)
    if not uri or not _mongo_reachable(uri):
        print(f"{NAME}: starting a local MongoDB with mongodb-runner (id {RUNNER_ID})...")
        _runner(npx, "start", "--id", RUNNER_ID, debug=debug)
        uri = _runner_uri(npx)
    if not uri or not _mongo_reachable(uri):
        raise FriendlyError("mongodb-runner didn't start MongoDB. Re-run with --debug for details.")
    os.environ["MONGODB_URI"] = uri


def _runner(npx: str, *args: str, debug: bool = False) -> str:
    result = subprocess.run(
        [npx, "--yes", "mongodb-runner", *args],
        capture_output=not debug,
        text=True,
        check=False,
    )
    return result.stdout or ""


def _runner_uri(npx: str) -> str | None:
    """The connection string of our mongodb-runner instance, if it's running."""
    try:
        instances = json.loads(_runner(npx, "ls", "--json") or "[]")
    except ValueError:
        return None
    for instance in instances:
        if instance.get("id") == RUNNER_ID:
            return instance.get("connectionString")
    return None


def _fail(message: str) -> None:
    print(f"{NAME}: {message}", file=sys.stderr)
    sys.exit(1)


def main_entry() -> None:
    app()


if __name__ == "__main__":
    main_entry()

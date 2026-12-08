import argparse
import dataclasses
import functools
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence

import httpx

from romledger import (
    __version__,
    canary,
    config,
    dats,
    extension,
    fetch,
    http,
    igir,
    importer,
    links,
    registry,
    scan,
    setup,
    state,
    term,
    watch,
)
from romledger.context import Context, load_context
from romledger.sources import SOURCES

STATUS_COLUMNS = ("wanted", "have", "inbox", "missing", "unmatched", "done")


EPILOG = """\
Typical use:
  romledger init            create the config, the library and the inbox
  romledger import          file what is in the inbox into the library
  romledger status          see what you have and what is missing
  romledger missing snes    list the games a platform is missing
  romledger fetch           download missing games where a source allows it

Exit status: 0 success; 1 something failed (a download, a hook, a browser host);
2 a usage or configuration error; 130 cancelled with Ctrl-C.
Docs: https://github.com/kjiwa/romledger/tree/master/docs
"""


def build_parser() -> argparse.ArgumentParser:
    options: dict[str, object] = {}
    if sys.version_info >= (3, 14):
        options = {"suggest_on_error": True, "color": term.color_enabled(sys.stdout)}
    parser = argparse.ArgumentParser(
        prog="romledger",
        description="Track which retro games you have and which are missing.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        **options,  # type: ignore[arg-type]
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--config",
        metavar="FILE",
        help="config file (default: $ROMLEDGER_CONFIG, else ~/.config/romledger/config.toml)",
    )
    commands = parser.add_subparsers(dest="command", metavar="command")
    status_parser = commands.add_parser("status", help="show have and missing counts per platform")
    status_parser.add_argument(
        "--all", action="store_true", help="include platforms that have no games"
    )
    missing = commands.add_parser("missing", help="list the games a platform is missing")
    missing.add_argument("platform", metavar="PLATFORM")
    missing.add_argument(
        "--links",
        action="store_true",
        help="append the Vimm's Lair search URL, tab-separated",
    )
    import_parser = commands.add_parser("import", help="file inbox games into the library")
    import_parser.add_argument(
        "--dry-run", action="store_true", help="show what would happen; move nothing"
    )
    import_parser.add_argument(
        "--watch",
        action="store_true",
        help="keep running and import files once they stop changing",
    )
    fetch_parser = commands.add_parser("fetch", help="download missing games from the sources")
    fetch_parser.add_argument(
        "platforms", nargs="*", metavar="PLATFORM", help="default: platforms that have games"
    )
    fetch_parser.add_argument(
        "--limit", type=positive_int, metavar="N", help="fetch at most N games"
    )
    fetch_parser.add_argument(
        "--dry-run", action="store_true", help="show matches; download nothing"
    )
    fetch_parser.add_argument(
        "--no-import", action="store_true", help="leave the downloads in the inbox"
    )
    fetch_parser.add_argument("--source", metavar="NAME", help="use only this source")
    scan_parser = commands.add_parser("scan", help="match library and inbox files to DATs")
    scan_parser.add_argument("platforms", nargs="*", metavar="PLATFORM", help="default: all")
    init_parser = commands.add_parser("init", help="create the config file and library folders")
    init_parser.add_argument("--roms", metavar="DIR", help="ROM folder (default: ~/roms)")
    init_parser.add_argument("--force", action="store_true", help="overwrite an existing config")
    commands.add_parser("config", help="validate the config file and print a summary")
    commands.add_parser("platforms", help="list the platforms romledger knows")
    dats_parser = commands.add_parser("dats", help="manage platform DATs")
    dats_commands = dats_parser.add_subparsers(dest="dats_command", required=True, metavar="action")
    update = dats_commands.add_parser("update", help="download the latest DATs")
    update.set_defaults(command="dats update")
    update.add_argument("platforms", nargs="*", metavar="PLATFORM", help="default: all")
    extension_parser = commands.add_parser("extension", help="connect the browser extension")
    extension_commands = extension_parser.add_subparsers(
        dest="extension_command", required=True, metavar="action"
    )
    for name, text in (
        ("install", "let the browser extension talk to romledger"),
        ("uninstall", "remove that connection"),
        ("status", "show which browsers are connected"),
    ):
        extension_commands.add_parser(name, help=text).set_defaults(command=f"extension {name}")
    # No help text on purpose: argparse then leaves this maintainer command out of the list.
    canary_parser = commands.add_parser(
        "canary", description="Check that the sites and pins still match."
    )
    canary_parser.add_argument(
        "--json", action="store_true", help="print findings as JSON; notes go to stderr"
    )
    return parser


def positive_int(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive integer")
    return int(text)


def selected(context: Context, names: Sequence[str]) -> list[str]:
    for name in names:
        if name not in context.config.platforms:
            raise config.ConfigError(registry.unknown(name, context.platforms))
    return list(dict.fromkeys(names)) or list(context.config.platforms)


def init_config(args: argparse.Namespace) -> int:
    path = config.config_path(args.config)
    setup.run_init(path, args.roms, args.force, setup.stdin_is_terminal())
    return 0


def show_platforms(args: argparse.Namespace) -> int:
    rows = [
        (slug, entry.dat.partition("/")[2], entry.dat.partition("/")[0], _sources(entry))
        for slug, entry in registry.load().items()
    ]
    header = ("platform", "name", "dat", "sources")
    for line in term.table(
        header, rows, flex=1, columns=term.width(), enabled=term.color_enabled(sys.stdout)
    ):
        print(line)
    return 0


def _sources(entry: registry.Entry) -> str:
    return ", ".join(name for name in SOURCES if getattr(entry, name)) or "-"


def show_config(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    wanted = context.config.wanted
    print(f"config:  {context.path}")
    print(f"data:    {context.data_dir}")
    print(f"roms:    {context.config.library.roms}")
    for inbox in context.config.library.inboxes:
        print(f"inbox:   {inbox}")
    print(f"wanted:  {_wanted_text(wanted)}")
    for slug, platform in context.config.platforms.items():
        own = config.Wanted(platform.regions, platform.languages, platform.include)
        if own != wanted:
            print(f"{slug}:  {_wanted_text(own)}")
    if context.config.network.proxy:
        print(f"proxy:   {http.redact(context.config.network.proxy)}")
    for argv in context.config.hooks.after_import:
        print(f"hook:    after_import {' '.join(argv)}")
    return 0


def _wanted_text(wanted: config.Wanted) -> str:
    parts = [f"regions {', '.join(wanted.regions)}", f"languages {', '.join(wanted.languages)}"]
    if wanted.include:
        parts.append(f"include {', '.join(wanted.include)}")
    return "; ".join(parts)


def update_dats(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    slugs = selected(context, args.platforms)
    wanted = {slug: context.config.platforms[slug].dat for slug in slugs}
    with http.client(context.config.network.proxy) as client:
        failed = sum(not update_dat(context, slug, dat, client) for slug, dat in wanted.items())
    if not failed:
        return 0
    return 2 if failed == len(wanted) else 1


def update_dat(context: Context, slug: str, dat: str, client: httpx.Client) -> bool:
    try:
        result = dats.update(context.data_dir, {slug: dat}, client)[slug]
    except dats.DatError as error:
        term.say(f"failed {slug}: {error}")
        return False
    term.say(f"{'updated' if result.changed else 'unchanged'} {slug} {result.version}")
    return True


def scan_platforms(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    slugs = scan.ensure_dats(context.config, selected(context, args.platforms), context.data_dir)
    for error in igir.unreadable(context.config.library.inboxes):
        term.warning(igir.skip_message(error))
    scan.scan_platforms(
        context.config,
        slugs,
        context.data_dir,
        progress=lambda name: term.progress(f"scanning {name} ..."),
    )
    print(f"scanned {len(slugs)} platform(s)")
    return 0


def import_games(args: argparse.Namespace) -> int:
    if args.watch and args.dry_run:
        raise config.ConfigError("--watch and --dry-run cannot be combined")
    if args.watch:
        return watch_inbox(args)
    return run_import(load_context(args.config), args.dry_run)


def run_import(context: Context, dry_run: bool) -> int:
    if dry_run:
        result = importer.import_inboxes(context.config, context.data_dir, True)
    else:
        result = importer.import_locked(
            context.config,
            context.data_dir,
            lambda: term.note("waiting for another import to finish ..."),
        )
    return importer.print_result(result, dry_run=dry_run)


def watch_inbox(args: argparse.Namespace) -> int:
    first = load_context(args.config)
    inboxes = ", ".join(str(inbox) for inbox in first.config.library.inboxes)
    term.note(f"watching {inboxes} (Ctrl-C to stop)")
    watcher = watch.Watcher(
        lambda: load_context(args.config),
        lambda context: run_import(context, dry_run=False),
        term.warning,
    )
    try:
        watcher.run()
    except KeyboardInterrupt:
        print(file=sys.stderr)
    return 0


def fetch_games(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    if args.source:
        fetch.check_source(args.source)
    slugs = fetch_targets(context, args.platforms, args.source)
    if not slugs:
        print("nothing to fetch: no platform with games has a source; name a platform to try it")
        return 0
    failed = fetched = waiting = 0
    dropped: set[str] = set()
    with http.client(context.config.network.proxy) as client:
        throttle = http.Throttle()
        for slug in slugs:
            remaining = None if args.limit is None else args.limit - fetched
            if remaining is not None and remaining <= 0:
                break
            term.progress(f"fetching {slug} ...")
            result = fetch.fetch_platform(
                context.config,
                slug,
                context.data_dir,
                remaining,
                args.dry_run,
                functools.partial(fetch.build_sources, client=client, throttle=throttle),
                client,
                throttle,
                args.source,
                dropped=dropped,
            )
            failed += len(result.failed)
            fetched += len(result.fetched)
            waiting += len(result.waiting)
    status = 1 if failed else 0
    if (fetched or waiting) and not args.dry_run and not args.no_import:
        status = max(status, run_import(context, dry_run=False))
    return status


def fetch_targets(context: Context, names: Sequence[str], source: str | None) -> list[str]:
    if names:
        slugs = selected(context, names)
        for slug in slugs:
            if not fetch.default_sources(context.config.platforms[slug]):
                raise config.ConfigError(
                    f"no source can fetch {slug}. Download it by hand into an inbox."
                )
            fetch.select_sources(slug, context.config.platforms[slug], source)
        with state.State(context.data_dir / "state.db") as database:
            for slug in slugs:
                scan.require_scanned(database, slug)
        return slugs
    with state.State(context.data_dir / "state.db") as database:
        counts = database.counts()
    return [
        slug
        for slug, platform in context.config.platforms.items()
        if has_games(counts.get(slug)) and fetch.select_sources_or_none(platform, source)
    ]


def show_status(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    with state.State(context.data_dir / "state.db") as database:
        counts = database.counts()
    everything = list(context.config.platforms)
    slugs = [slug for slug in everything if args.all or has_games(counts.get(slug))]
    if slugs:
        rows = [status_row(slug, counts.get(slug)) for slug in slugs]
        header = ("platform", *STATUS_COLUMNS)
        enabled = term.color_enabled(sys.stdout)
        for line in term.table(
            header, rows, right=range(1, len(header)), enabled=enabled, cell_style=done_style
        ):
            print(line)
    if not counts or any(slug not in counts for slug in slugs):
        print(scan.SCAN_HINT)
    elif not slugs:
        print("no games yet; put ROMs in an inbox and run: romledger import")
    elif len(slugs) < len(everything):
        print(
            f"{len(everything) - len(slugs)} platforms with no games hidden; romledger status --all"
        )
    return 0


def done_style(column: int, text: str) -> str | None:
    if column != len(STATUS_COLUMNS) or not text.endswith("%"):
        return None
    percent = int(text.removesuffix("%"))
    return "green" if percent >= 75 else "yellow" if percent >= 25 else "red"


def has_games(counts: state.Counts | None) -> bool:
    return counts is not None and counts.has_games


def status_row(slug: str, counts: state.Counts | None) -> tuple[str, ...]:
    if counts is None:
        return (slug, *("-" for _ in STATUS_COLUMNS))
    done = f"{counts.have * 100 // counts.wanted}%" if counts.wanted else "-"
    values = (counts.wanted, counts.have, counts.inbox, counts.missing, counts.unmatched)
    return (slug, *(str(value) for value in values), done)


def show_missing(args: argparse.Namespace) -> int:
    context = load_context(args.config)
    (slug,) = selected(context, [args.platform])
    games = scan.missing_games(context.data_dir, slug)
    entry = context.platforms.get(slug)
    for game in games:
        found = links.vimm_search(entry.vimm, game) if args.links and entry and entry.vimm else None
        print(f"{game}\t{found}" if found else game)
    return 0


def extension_install(args: argparse.Namespace) -> int:
    connected = extension.install(config.config_path(args.config), config.data_dir())
    for browser in connected:
        term.say(f"connected {browser.name}  {browser.manifest}")
    print("Reload the extension in your browser, then open its options to check the connection.")
    return 0


def extension_uninstall(args: argparse.Namespace) -> int:
    removed = extension.uninstall(config.data_dir())
    for browser in removed:
        term.say(f"removed {browser.name}  {browser.manifest}")
    if not removed:
        print("nothing to remove")
    return 0


def state_style(column: int, text: str) -> str | None:
    if column != 1:
        return None
    if text == "ready":
        return "green"
    if text.startswith(("broken", "stale")):
        return "red"
    return "yellow" if text == "not installed" else "dim"


def extension_status(args: argparse.Namespace) -> int:
    results = extension.status(config.data_dir())
    rows = [(result.browser.name, result.state) for result in results]
    for line in term.table(
        ("browser", "state"),
        rows,
        enabled=term.color_enabled(sys.stdout),
        cell_style=state_style,
    ):
        print(line)
    return 1 if any(result.state.startswith(("broken", "stale")) for result in results) else 0


def run_canary(args: argparse.Namespace) -> int:
    with http.client() as client:
        report = canary.run(
            client,
            http.Throttle(),
            registry.load(),
            registry.ignored(),
            token=os.environ.get("GITHUB_TOKEN"),
        )
    if args.json:
        payload = {
            "findings": [dataclasses.asdict(finding) for finding in report.findings],
            "inconclusive": report.inconclusive,
        }
        print(json.dumps(payload, indent=2))
    else:
        for finding in report.findings:
            print(f"finding {finding.key}: {finding.title}")
    diagnostics = sys.stderr if args.json else sys.stdout
    for note in report.notes:
        print(f"note: {note}", file=diagnostics)
    if not args.json:
        for prefix in report.inconclusive:
            print(f"unverified {prefix}")
    return 1 if report.findings else 0


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "init": init_config,
    "platforms": show_platforms,
    "config": show_config,
    "dats update": update_dats,
    "scan": scan_platforms,
    "import": import_games,
    "fetch": fetch_games,
    "status": show_status,
    "missing": show_missing,
    "canary": run_canary,
    "extension install": extension_install,
    "extension uninstall": extension_uninstall,
    "extension status": extension_status,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return HANDLERS[args.command](args)
    except (config.ConfigError, dats.DatError, igir.ToolError) as error:
        term.error(str(error))
        return 2
    except KeyboardInterrupt:
        print(file=sys.stderr)
        term.error("cancelled")
        return 130
    except sqlite3.Error as error:
        term.error(state.describe(error))
        return 2
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except OSError as error:
        term.error(str(error))
        return 2

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from romledger import http, igir, scan, term
from romledger.config import Config, ConfigError, Platform
from romledger.sources import SOURCES, consoleroms
from romledger.sources.base import Source, fetch_to
from romledger.sources.errors import (
    FetchError,
    GameRefused,
    ListingFailed,
    SourceBlocked,
    SourceChanged,
    SourceRefused,
)

SourcesFactory = Callable[[Platform, Sequence[str]], list[Source]]
REJECTED_DIRS = (igir.UNMATCHED_DIR, igir.UNWANTED_DIR, igir.DUPLICATES_DIR)
REFUSAL_LIMIT = 3


@dataclass
class FetchResult:
    fetched: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)


# What one command has learned about its sources, kept from one platform to the next.
@dataclass
class SourceHealth:
    dropped: set[str] = field(default_factory=set)
    refusals: Counter[str] = field(default_factory=Counter)


class _SetAside(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        self.path = path


def build_sources(
    platform: Platform, names: Sequence[str], client: httpx.Client, throttle: http.Throttle
) -> list[Source]:
    builders: dict[str, Callable[[], Source]] = {
        consoleroms.NAME: lambda: consoleroms.ConsoleromsSource(
            platform.consoleroms or "", client, throttle
        ),
    }
    return [builders[name]() for name in names]


def default_sources(platform: Platform) -> list[str]:
    codes = {consoleroms.NAME: platform.consoleroms}
    return [name for name, info in SOURCES.items() if info.fetch and codes.get(name)]


def check_source(name: str) -> None:
    info = SOURCES.get(name)
    if info is None:
        raise ConfigError(f"unknown source {name!r}. Sources: {', '.join(SOURCES)}.")
    if not info.fetch:
        raise ConfigError(
            f"{info.label} cannot be fetched from the command line; "
            "download from it with the browser extension."
        )


def select_sources_or_none(platform: Platform, only: str | None) -> list[str]:
    available = default_sources(platform)
    return available if only is None else [name for name in available if name == only]


def select_sources(slug: str, platform: Platform, only: str | None) -> list[str]:
    available = default_sources(platform)
    if only is None:
        return available
    check_source(only)
    if only not in available:
        raise ConfigError(
            f"no source {only!r} carries {slug}. Sources for {slug}: {', '.join(available)}."
        )
    return [only]


def fetch_platform(
    config: Config,
    slug: str,
    data_dir: Path,
    limit: int | None,
    dry_run: bool,
    sources_factory: SourcesFactory,
    client: httpx.Client,
    throttle: http.Throttle,
    only: str | None = None,
    health: SourceHealth | None = None,
) -> FetchResult:
    health = health or SourceHealth()
    games = scan.missing_games(data_dir, slug)
    names = [
        name
        for name in select_sources(slug, config.platforms[slug], only)
        if name not in health.dropped
    ]
    sources = sources_factory(config.platforms[slug], names)
    run = _Run(config.library.inboxes, sources, dry_run, health)
    for game in games:
        if not run.sources or (limit is not None and len(run.result.fetched) >= limit):
            break
        run.fetch(game, client, throttle)
    verb = "would fetch" if dry_run else "fetched"
    result = run.result
    term.say(
        f"{verb} {len(result.fetched)}, not found {len(result.not_found)}, "
        f"failed {len(result.failed)}, skipped {len(result.skipped)}"
    )
    return result


class _Run:
    def __init__(
        self, inboxes: Sequence[Path], sources: list[Source], dry_run: bool, health: SourceHealth
    ) -> None:
        self.result = FetchResult()
        self._health = health
        self._inboxes = inboxes
        self.sources = sources
        self._dry_run = dry_run

    def fetch(self, game: str, client: httpx.Client, throttle: http.Throttle) -> None:
        failure: str | None = None
        set_aside: Path | None = None
        blocked = False
        for source in list(self.sources):
            try:
                if self._attempt(source, game, client, throttle):
                    return
            except SourceBlocked as error:
                self._drop(source, error)
                self.result.blocked.append(str(error))
                blocked = True
            except (SourceChanged, ListingFailed) as error:
                self._drop(source, error)
                failure = str(error)
            except SourceRefused as error:
                self._drop(source, error)
                self._health.dropped.add(source.name)
                failure = str(error)
            except GameRefused as error:
                self._count_refusal(source, error)
                failure = str(error)
            except _SetAside as error:
                set_aside = error.path
            except (FetchError, httpx.HTTPError, OSError) as error:
                failure = str(error) or type(error).__name__
        if failure is not None:
            term.say(f"failed {game}: {failure}")
            self.result.failed.append((game, failure))
        elif set_aside is not None:
            self._skip(game, f"{set_aside} was set aside by an earlier import")
        elif blocked:
            self._skip(game, "blocked by robots.txt")
        else:
            term.say(f"not found {game}")
            self.result.not_found.append(game)

    def _attempt(
        self, source: Source, game: str, client: httpx.Client, throttle: http.Throttle
    ) -> bool:
        candidate = source.find(game)
        if candidate is None:
            return False
        self._reject_set_aside(candidate.filename)
        waiting = self._waiting(candidate.filename)
        if waiting is not None:
            self._skip(game, f"{waiting} is waiting to be imported")
            self.result.waiting.append(game)
            return True
        if self._dry_run:
            term.say(f"would fetch {game} ({source.name})")
        else:
            fetch_to(self._inboxes[0], candidate, client, throttle)
            term.say(f"fetched {game} ({source.name})")
        self._health.refusals.pop(source.name, None)
        self.result.fetched.append(game)
        return True

    def _waiting(self, filename: str) -> Path | None:
        paths = (inbox / filename for inbox in self._inboxes)
        return next((path for path in paths if path.is_file()), None)

    def _skip(self, game: str, reason: str) -> None:
        term.say(f"skipped {game}: {reason}")
        self.result.skipped.append(game)

    def _reject_set_aside(self, filename: str) -> None:
        for inbox in self._inboxes:
            for directory in REJECTED_DIRS:
                if (inbox / directory / filename).exists():
                    raise _SetAside(inbox / directory / filename)

    def _count_refusal(self, source: Source, error: Exception) -> None:
        self._health.refusals[source.name] += 1
        if self._health.refusals[source.name] >= REFUSAL_LIMIT:
            self._drop(source, f"{REFUSAL_LIMIT} requests in a row were refused, last {error}")
            self._health.dropped.add(source.name)

    def _drop(self, source: Source, error: Exception | str) -> None:
        term.warning(f"skipping {source.name}: {error}")
        self.sources.remove(source)

class FetchError(Exception):
    pass


# The site refuses the program, whatever it asks for.
class SourceRefused(FetchError):
    pass


# One platform's game list cannot be read.
class ListingFailed(FetchError):
    pass


# One game's page or file is refused. Several in a row mean the site is refusing them all.
class GameRefused(FetchError):
    pass


class SourceChanged(Exception):
    def __init__(self, url: str, what: str) -> None:
        self.url = url
        self.what = what
        super().__init__(
            f"{url}: {what}. The site layout may have changed; "
            "update romledger or report it, and download this game manually."
        )


class SourceBlocked(Exception):
    def __init__(self, url: str, rule: str) -> None:
        super().__init__(f"{url}: not fetched, {rule}")

"""An httpx transport that serves recorded responses.

Routes are declared in a ``routes.yaml`` beside the fixture files:

    routes:
      - pattern: "^https://boards-api\\\\.greenhouse\\\\.io/v1/boards/anthropic/jobs"
        file: greenhouse/anthropic.json
        content_type: application/json
      - pattern: "^https://boards-api\\\\.greenhouse\\\\.io/v1/boards/.+/jobs"
        status: 404

First matching pattern wins, so a specific board is declared before the catch
all that answers 404 for every other board. That ordering is what lets the
fixtures exercise the real path an adapter takes when a company has no board on
that ATS.

A request that matches nothing raises rather than returning an empty result. A
transport that silently answers 200 with ``[]`` would make every adapter look
healthy while testing nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml


class UnroutedRequestError(AssertionError):
    """A request no fixture route matches."""


@dataclass(slots=True)
class Route:
    pattern: re.Pattern[str]
    file: Path | None = None
    status: int = 200
    content_type: str = "application/json"
    body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    def response(self, request: httpx.Request) -> httpx.Response:
        if self.body is not None:
            content = self.body
        elif self.file is not None:
            content = self.file.read_text(encoding="utf-8")
        else:
            content = ""
        return httpx.Response(
            self.status,
            content=content.encode("utf-8"),
            headers={"content-type": self.content_type, **self.headers},
            request=request,
        )


@dataclass(slots=True)
class RouteTable:
    routes: list[Route]
    root: Path

    def match(self, url: str) -> Route | None:
        for route in self.routes:
            if route.pattern.search(url):
                return route
        return None


def load_routes(root: Path, filename: str = "routes.yaml") -> RouteTable:
    path = root / filename
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    routes: list[Route] = []
    for entry in data.get("routes") or []:
        file_value = entry.get("file")
        routes.append(
            Route(
                pattern=re.compile(str(entry["pattern"])),
                file=(root / str(file_value)) if file_value else None,
                status=int(entry.get("status", 200)),
                content_type=str(entry.get("content_type", "application/json")),
                body=entry.get("body"),
                headers={str(k): str(v) for k, v in (entry.get("headers") or {}).items()},
            )
        )
    return RouteTable(routes=routes, root=root)


class ReplayTransport(httpx.AsyncBaseTransport):
    """Serves fixture bytes at the real URLs the adapters request."""

    def __init__(self, table: RouteTable, *, strict: bool = True) -> None:
        self.table = table
        self.strict = strict
        self.requests: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        route = self.table.match(url)
        if route is None:
            if self.strict:
                msg = (
                    f"no fixture route matches {url}. Add one to routes.yaml, or "
                    "construct the transport with strict=False to answer 404."
                )
                raise UnroutedRequestError(msg)
            return httpx.Response(404, request=request)
        return route.response(request)

    def requests_matching(self, pattern: str) -> list[str]:
        compiled = re.compile(pattern)
        return [u for u in self.requests if compiled.search(u)]

    def assert_no_requests_to(self, hosts: Iterable[str]) -> None:
        """Assert nothing was fetched from these hosts.

        Used by the test that proves the no-scraping rule holds in code: the
        email adapter stores LinkedIn and Indeed URLs and nothing in the system
        ever requests one.
        """
        offenders = [
            url for url in self.requests if any(host in httpx.URL(url).host for host in hosts)
        ]
        if offenders:
            msg = f"requests were made to forbidden hosts: {offenders[:5]}"
            raise AssertionError(msg)

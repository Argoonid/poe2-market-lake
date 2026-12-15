from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

import httpx

from market_lake.collectors.schemas import LeagueEntryRaw

EXCHANGE_TYPES: tuple[str, ...] = (
    "Currency",
    "Fragments",
    "Essences",
    "Ritual",
    "Forgemarks",
    "Abyss",
    "Breach",
    "Delirium",
    "Runes",
    "SoulCores",
    "Idols",
    "Expedition",
    "Verisium",
    "UncutGems",
    "LineageSupportGems",
)

ITEM_TYPES: tuple[str, ...] = (
    "UniqueWeapons",
    "UniqueArmours",
    "UniqueAccessories",
    "UniqueFlasks",
    "UniqueJewels",
    "UniqueCharms",
    "UniqueSanctumRelics",
    "UniqueTablets",
    "PrecursorTablets",
)

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


@dataclass(slots=True)
class FetchResult:
    status_code: int
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None
    payload: dict[str, Any] | list[Any] | None = None
    error: str | None = None


class PoeNinjaClient:
    BASE_URL = "https://poe.ninja"

    def __init__(
        self,
        user_agent: str,
        timeout_sec: float = 20.0,
        max_concurrency: int = 2,
        max_retries: int = 3,
    ) -> None:
        self._headers = {
            "User-Agent": user_agent,
            "Accept": "application/json",
        }
        self._timeout = httpx.Timeout(timeout_sec, connect=10.0)
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._max_retries = max_retries
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> PoeNinjaClient:
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers=self._headers,
            timeout=self._timeout,
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get_json(
        self,
        path: str,
        params: dict[str, str] | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        if self._client is None:
            raise RuntimeError("PoeNinjaClient должен использоваться через async with.")

        req_headers: dict[str, str] = {}
        if etag:
            req_headers["If-None-Match"] = etag
        if last_modified:
            req_headers["If-Modified-Since"] = last_modified

        last_error: str | None = None
        last_status = 0

        for attempt in range(self._max_retries + 1):
            async with self._semaphore:
                await asyncio.sleep(random.uniform(0.30, 0.75))
                try:
                    resp = await self._client.get(path, params=params, headers=req_headers)
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    last_status = 0
                    if attempt < self._max_retries:
                        await asyncio.sleep((2**attempt) + random.uniform(0.2, 0.8))
                        continue
                    return FetchResult(status_code=0, error=last_error)

            last_status = resp.status_code

            if resp.status_code == 304:
                return FetchResult(
                    status_code=304,
                    not_modified=True,
                    etag=resp.headers.get("ETag") or etag,
                    last_modified=resp.headers.get("Last-Modified") or last_modified,
                )

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError as exc:
                    return FetchResult(status_code=200, error=f"Invalid JSON: {exc}")
                return FetchResult(
                    status_code=200,
                    etag=resp.headers.get("ETag"),
                    last_modified=resp.headers.get("Last-Modified"),
                    payload=data,
                )

            if resp.status_code in RETRYABLE_STATUSES and attempt < self._max_retries:
                retry_after = resp.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    delay = min(float(retry_after), 30.0)
                else:
                    delay = (2 ** (attempt + 1)) + random.uniform(0.3, 1.0)
                await asyncio.sleep(delay)
                continue

            snippet = resp.text[:240].strip()
            return FetchResult(
                status_code=resp.status_code,
                error=f"HTTP {resp.status_code}: {snippet}",
            )

        return FetchResult(status_code=last_status, error=last_error or "Unknown fetch error")

    async def fetch_leagues(self) -> list[LeagueEntryRaw]:
        res = await self._get_json("/poe2/api/economy/leagues")
        if res.error or not isinstance(res.payload, list):
            raise RuntimeError(f"Не удалось получить список лиг poe.ninja: {res.error}")
        return [LeagueEntryRaw.model_validate(item) for item in res.payload]

    async def fetch_exchange_overview(
        self,
        league: str,
        category_type: str,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        return await self._get_json(
            "/poe2/api/economy/exchange/current/overview",
            params={"league": league, "type": category_type},
            etag=etag,
            last_modified=last_modified,
        )

    async def fetch_item_overview(
        self,
        league: str,
        category_type: str,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        return await self._get_json(
            "/poe2/api/economy/stash/current/item/overview",
            params={"league": league, "type": category_type},
            etag=etag,
            last_modified=last_modified,
        )
from __future__ import annotations

import re
import sqlite3
import statistics
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from companion.domain.crafting.catalog import normalize_item_class
from companion.domain.crafting.costs import CostResolver
from companion.domain.trade2.query_builder import DEFAULT_TRADE_LEAGUE, build_trade2_presets
from companion.domain.trade2.stats_catalog import DEFAULT_UA, Trade2StatsCatalog
from companion.ingest.item_parser import ParsedItem

TRADE2_API_BASE = "https://www.pathofexile.com/api/trade2"
MAX_FETCH_IDS = 10
CACHE_TTL_SEC = 300  # 5 минут — повторный клик не трогает сеть
CORRUPTED_DISCOUNT_PCT = 15
CORRUPTED_ENDGAME_HELMET_DISCOUNT_PCT = 50  # Raven Touch Shard нельзя вставить в Corrupted-шлем

RE_POE2_MARKUP = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")

TRADE_CURRENCY_MAP: dict[str, str] = {
    "exalted": "exalted",
    "exalt": "exalted",
    "divine": "divine",
    "chaos": "chaos",
    "alch": "alchemy",
    "alchemy": "alchemy",
    "regal": "regal",
    "vaal": "vaal",
    "annul": "annulment",
    "annulment": "annulment",
    "chance": "alchemy",
    "transmute": "transmute",
    "aug": "augment",
    "augment": "augment",
}

COMP_SNAPSHOT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS trade2_comp_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    league TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    item_name TEXT NOT NULL,
    base_type TEXT,
    item_class TEXT NOT NULL,
    rarity TEXT NOT NULL,
    item_level INTEGER NOT NULL DEFAULT 1,
    preset_key TEXT NOT NULL,
    status_option TEXT NOT NULL,
    total_lots INTEGER NOT NULL DEFAULT 0,
    sample_size INTEGER NOT NULL DEFAULT 0,
    min_ex REAL,
    p25_ex REAL,
    median_ex REAL,
    recommended_ex REAL,
    median_age_hours REAL,
    liquidity_tag TEXT
);
CREATE INDEX IF NOT EXISTS ix_t2_snap_lookup
    ON trade2_comp_snapshots(item_class, base_type, item_level, captured_at);
"""


class RateLimitGuardError(RuntimeError):
    def __init__(self, wait_seconds: float, reason: str) -> None:
        super().__init__(reason)
        self.wait_seconds = round(max(0.5, wait_seconds), 1)
        self.reason = reason


@dataclass
class _RuleWindow:
    max_hits: int
    period_sec: int
    penalty_sec: int
    current_hits: int = 0
    active_penalty: int = 0
    observed_at: float = 0.0


class RateLimitTracker:
    """
    Читает X-Rate-Limit-Ip / X-Rate-Limit-Ip-State / Retry-After из ответов GGG
    и держит буфер слотов свободным (без единого ретрая на 429/403).
    """

    def __init__(self, safety_buffer: int = 1) -> None:
        self.safety_buffer = max(1, int(safety_buffer))
        self.windows: dict[str, list[_RuleWindow]] = {}
        self.blocked_until: float = 0.0
        self.last_error: str | None = None

    def update_from_headers(self, headers: httpx.Headers | dict[str, str], now: float | None = None) -> None:
        ts = now if now is not None else time.monotonic()
        low = {k.lower(): v for k, v in headers.items()}

        retry_after = low.get("retry-after")
        if retry_after:
            try:
                sec = float(retry_after)
                self.blocked_until = max(self.blocked_until, ts + sec)
            except ValueError:
                pass

        rules_raw = low.get("x-rate-limit-rules", "")
        for rule in [r.strip().lower() for r in rules_raw.split(",") if r.strip()]:
            limits_str = low.get(f"x-rate-limit-{rule}")
            state_str = low.get(f"x-rate-limit-{rule}-state")
            if not limits_str or not state_str:
                continue
            lim_parts = [p.strip() for p in limits_str.split(",") if p.strip()]
            st_parts = [p.strip() for p in state_str.split(",") if p.strip()]
            parsed: list[_RuleWindow] = []
            for lp, sp in zip(lim_parts, st_parts):
                try:
                    m_hits, period, pen = (int(x) for x in lp.split(":"))
                    c_hits, _st_per, act_pen = (int(x) for x in sp.split(":"))
                    parsed.append(_RuleWindow(m_hits, period, pen, c_hits, act_pen, ts))
                    if act_pen > 0:
                        self.blocked_until = max(self.blocked_until, ts + act_pen)
                except ValueError:
                    continue
            if parsed:
                self.windows[rule] = parsed

    def check_headroom(self, required_slots: int = 1, now: float | None = None) -> tuple[bool, float, str]:
        ts = now if now is not None else time.monotonic()
        if ts < self.blocked_until:
            rem = self.blocked_until - ts
            return False, rem, f"Активен кулдаун GGG ({rem:.1f}с) — открой ссылку в браузере."

        for rule, wins in self.windows.items():
            for w in wins:
                elapsed = ts - w.observed_at
                if elapsed >= w.period_sec:
                    continue
                allowed = max(1, w.max_hits - self.safety_buffer)
                if w.current_hits + required_slots > allowed:
                    rem = max(1.0, w.period_sec - elapsed)
                    return (
                        False,
                        rem,
                        f"Буфер лимита {rule} ({w.current_hits}/{w.max_hits} за {w.period_sec}с) — подожди {rem:.0f}с или открой ссылку.",
                    )
        return True, 0.0, "OK"

    def ensure_can_request(self, required_slots: int = 1) -> None:
        ok, wait_sec, reason = self.check_headroom(required_slots=required_slots)
        if not ok:
            raise RateLimitGuardError(wait_sec, reason)

    def snapshot(self) -> dict[str, Any]:
        ok, wait_sec, reason = self.check_headroom(required_slots=1)
        return {
            "ready": ok,
            "wait_seconds": round(wait_sec, 1),
            "note": reason,
            "windows": {
                r: [
                    {"current": w.current_hits, "max": w.max_hits, "period_sec": w.period_sec}
                    for w in ws
                ]
                for r, ws in self.windows.items()
            },
        }


def format_trade_mod(entry: Any, is_fractured: bool = False) -> str:
    """Извлекает читаемый текст мода из dict-формата PoE 2 1.0 или обычной строки и убирает разметку [Key|Label]."""
    if isinstance(entry, dict):
        raw = str(entry.get("description") or entry.get("text") or "").strip()
    elif isinstance(entry, str):
        raw = entry.strip()
    else:
        raw = ""
    if not raw:
        return ""
    clean = RE_POE2_MARKUP.sub(r"\1", raw)
    return f"[F] {clean}" if is_fractured else clean


def _listing_age_hours(indexed: str | None, now_utc: datetime) -> float | None:
    if not indexed:
        return None
    try:
        raw = indexed.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (now_utc - dt).total_seconds() / 3600.0)
    except ValueError:
        return None


def compute_price_summary(
    listings: list[dict[str, Any]],
    corrupted: bool,
    preset_key: str,
    item_class: str = "",
    ilvl: int = 1,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    prices = sorted(float(x["price_ex"]) for x in listings if x.get("price_ex") is not None and float(x["price_ex"]) > 0)
    if not prices:
        return None

    trimmed = prices[1:] if len(prices) >= 5 else prices
    if len(prices) >= 8:
        trimmed = prices[2:]

    med = float(statistics.median(trimmed))
    p25_idx = max(0, int(len(trimmed) * 0.25))
    p25 = float(trimmed[p25_idx])

    is_endgame_helmet = normalize_item_class(item_class) == "helmets" and int(ilvl or 1) >= 65
    if corrupted and preset_key != "as_base":
        disc_pct = CORRUPTED_ENDGAME_HELMET_DISCOUNT_PCT if is_endgame_helmet else CORRUPTED_DISCOUNT_PCT
    else:
        disc_pct = 0
    factor = 1.0 - (disc_pct / 100.0)
    raw_rec = round(med * factor, 1)
    raw_fast = round(p25 * factor, 1)

    floor_clamped = med >= 1.0 and raw_rec < 1.0
    recommended = max(1.0, raw_rec) if med >= 1.0 else raw_rec
    fast_sell = max(1.0, raw_fast) if p25 >= 1.0 else raw_fast

    ref_now = now_utc or datetime.now(timezone.utc)
    ages = [a for a in (_listing_age_hours(x.get("indexed"), ref_now) for x in listings) if a is not None]
    median_age_hours = round(float(statistics.median(ages)), 1) if ages else None
    if median_age_hours is None:
        liquidity_tag = None
    elif median_age_hours <= 2.0:
        liquidity_tag = "LIVE"
    elif median_age_hours <= 24.0:
        liquidity_tag = "ACTIVE"
    elif median_age_hours <= 72.0:
        liquidity_tag = "SLOW"
    else:
        liquidity_tag = "STALE"

    return {
        "sample_size": len(prices),
        "min_ex": round(prices[0], 2),
        "p25_ex": round(p25, 2),
        "median_ex": round(med, 2),
        "max_ex": round(prices[-1], 2),
        "corrupted_discount_applied": disc_pct > 0,
        "corrupted_discount_pct": disc_pct,
        "floor_clamped": floor_clamped,
        "recommended_ex": recommended,
        "fast_sell_ex": fast_sell,
        "median_age_hours": median_age_hours,
        "liquidity_tag": liquidity_tag,
    }


class Trade2Client:
    """Анонимный ручной прайсчекер trade2 (без POESESSID, TTL-кэш 5 мин, буфер лимитов)."""

    def __init__(
        self,
        stats_catalog: Trade2StatsCatalog,
        cost_resolver: CostResolver,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.stats_catalog = stats_catalog
        self.cost_resolver = cost_resolver
        self.limiter = RateLimitTracker(safety_buffer=1)
        self._cache: dict[tuple[str, str, str, str], tuple[float, dict[str, Any]]] = {}
        self._http_override = http_client
        self._init_snapshot_schema()

    def _init_snapshot_schema(self) -> None:
        try:
            with sqlite3.connect(self.stats_catalog.db_path, timeout=10.0) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(COMP_SNAPSHOT_SCHEMA_SQL)
        except Exception:
            pass

    def _save_comp_snapshot(
        self,
        item: ParsedItem,
        league: str,
        preset_key: str,
        status_option: str,
        total: int,
        summary: dict[str, Any] | None,
    ) -> None:
        try:
            now = datetime.now(timezone.utc).isoformat()
            with sqlite3.connect(self.stats_catalog.db_path, timeout=10.0) as conn:
                conn.execute(
                    """
                    INSERT INTO trade2_comp_snapshots (
                        captured_at, league, content_hash, item_name, base_type, item_class,
                        rarity, item_level, preset_key, status_option, total_lots, sample_size,
                        min_ex, p25_ex, median_ex, recommended_ex, median_age_hours, liquidity_tag
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now,
                        league,
                        item.content_hash,
                        item.name,
                        item.base_type,
                        item.item_class,
                        item.rarity,
                        int(item.item_level or 1),
                        preset_key,
                        status_option,
                        int(total),
                        int(summary["sample_size"]) if summary else 0,
                        summary["min_ex"] if summary else None,
                        summary["p25_ex"] if summary else None,
                        summary["median_ex"] if summary else None,
                        summary["recommended_ex"] if summary else None,
                        summary["median_age_hours"] if summary else None,
                        summary["liquidity_tag"] if summary else None,
                    ),
                )
        except Exception:
            pass

    def _get_client(self) -> tuple[httpx.Client, bool]:
        if self._http_override is not None:
            return self._http_override, False
        client = httpx.Client(
            timeout=12.0,
            headers={
                "User-Agent": DEFAULT_UA,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            follow_redirects=True,
        )
        return client, True

    def _currency_to_ex(self, amount: float, currency_slug: str) -> float | None:
        slug = currency_slug.strip().lower()
        if slug in {"exalted", "exalt"}:
            return round(amount, 2)
        rates = self.cost_resolver.get_effective_rates()
        if slug == "divine":
            return round(amount * float(rates["live_div_ex"]), 2)
        if slug == "chaos":
            return round(amount * float(rates["live_chaos_ex"]), 2)
        m_key = TRADE_CURRENCY_MAP.get(slug)
        if m_key:
            info = self.cost_resolver.resolve_key(m_key)
            if info.get("price_ex") is not None:
                return round(amount * float(info["price_ex"]), 2)
        return None

    def _execute_search_and_fetch(
        self,
        payload: dict[str, Any],
        league: str,
    ) -> tuple[int, list[dict[str, Any]], str | None]:
        """Делает 1 POST /search + 1 GET /fetch (<=10 ID). Никаких ретраев на 403/429."""
        self.limiter.ensure_can_request(required_slots=1)
        client, should_close = self._get_client()
        try:
            search_url = f"{TRADE2_API_BASE}/search/poe2/{quote(league, safe='')}"
            resp = client.post(search_url, json=payload)
            self.limiter.update_from_headers(resp.headers)

            if resp.status_code == 429:
                raise RateLimitGuardError(15.0, "GGG вернул 429 (Rate Limit) — ретраи отключены, открой ссылку в браузере.")
            if resp.status_code == 403:
                raise RuntimeError("Cloudflare/403 отклонил анонимный API-запрос (часто из-за IP VPN) — открой ссылку в браузере.")
            resp.raise_for_status()

            s_data = resp.json()
            search_id = str(s_data.get("id") or "")
            total = int(s_data.get("total") or 0)
            ids = list(s_data.get("result") or [])[:MAX_FETCH_IDS]
            if not ids or not search_id:
                return total, [], search_id or None

            self.limiter.ensure_can_request(required_slots=1)
            fetch_url = f"{TRADE2_API_BASE}/fetch/{','.join(ids)}?query={quote(search_id, safe='')}"
            f_resp = client.get(fetch_url)
            self.limiter.update_from_headers(f_resp.headers)

            if f_resp.status_code == 429:
                raise RateLimitGuardError(15.0, "GGG вернул 429 на fetch — открой ссылку в браузере.")
            if f_resp.status_code == 403:
                raise RuntimeError("Cloudflare/403 на fetch — открой ссылку в браузере.")
            f_resp.raise_for_status()

            listings: list[dict[str, Any]] = []
            for row in f_resp.json().get("result", []):
                listing = row.get("listing") or {}
                item_obj = row.get("item") or {}
                price_obj = listing.get("price") or {}
                amount = price_obj.get("amount")
                currency = str(price_obj.get("currency") or "")
                price_ex = self._currency_to_ex(float(amount), currency) if amount is not None else None
                listings.append(
                    {
                        "name": (f"{item_obj.get('name', '')} {item_obj.get('typeLine', '')}").strip() or "Item",
                        "ilvl": item_obj.get("ilvl"),
                        "corrupted": bool(item_obj.get("corrupted")),
                        "amount": amount,
                        "currency": currency,
                        "price_ex": price_ex,
                        "indexed": listing.get("indexed"),
                        "mods": [
                            txt
                            for txt in (
                                [format_trade_mod(m, is_fractured=True) for m in (item_obj.get("fracturedMods") or [])]
                                + [format_trade_mod(m, is_fractured=False) for m in (item_obj.get("explicitMods") or [])[:4]]
                            )
                            if txt
                        ],
                    }
                )
            return total, listings, search_id
        finally:
            if should_close:
                client.close()

    def build_presets_only(
        self,
        item: ParsedItem,
        raw_text: str | None = None,
        league: str = DEFAULT_TRADE_LEAGUE,
        status_option: str = "securable",
    ) -> dict[str, Any]:
        return build_trade2_presets(
            item=item,
            catalog=self.stats_catalog,
            raw_text=raw_text,
            league=league,
            status_option=status_option,
        )

    def pricecheck_item(
        self,
        item: ParsedItem,
        raw_text: str | None = None,
        preset_key: str = "core_85",
        league: str = DEFAULT_TRADE_LEAGUE,
        status_option: str = "securable",
        allow_relax: bool = True,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if self._http_override is None:
            self.stats_catalog.ensure_fresh_if_needed()

        bundle = self.build_presets_only(
            item=item,
            raw_text=raw_text,
            league=league,
            status_option=status_option,
        )
        presets = bundle["presets"]
        active_key = preset_key if preset_key in presets else bundle["recommended_preset"]

        cache_k = (item.content_hash, active_key, league, status_option)
        now = time.monotonic()
        if not force_refresh and cache_k in self._cache:
            cached_ts, cached_val = self._cache[cache_k]
            if now - cached_ts < CACHE_TTL_SEC:
                return {**cached_val, "from_cache": True, "rate_limit": self.limiter.snapshot()}

        auto_relaxed = False
        error_msg: str | None = None
        total = 0
        listings: list[dict[str, Any]] = []
        search_id: str | None = None

        try:
            total, listings, search_id = self._execute_search_and_fetch(presets[active_key]["payload"], league=league)
            if (
                allow_relax
                and active_key == "core_85"
                and "broad_count" in presets
                and total < 3
                and self.limiter.check_headroom(required_slots=2)[0]
            ):
                b_total, b_listings, b_sid = self._execute_search_and_fetch(presets["broad_count"]["payload"], league=league)
                if b_total > total:
                    active_key = "broad_count"
                    total, listings, search_id = b_total, b_listings, b_sid
                    auto_relaxed = True
        except RateLimitGuardError as exc:
            error_msg = exc.reason
        except httpx.HTTPError as exc:
            error_msg = f"Сетевая ошибка trade2 ({exc}) — используй 1-клик ссылку в браузер."
        except Exception as exc:
            error_msg = str(exc)

        summary = compute_price_summary(
            listings,
            corrupted=item.corrupted,
            preset_key=active_key,
            item_class=item.item_class,
            ilvl=int(item.item_level or 1),
        )
        direct_url = (
            f"https://www.pathofexile.com/trade2/search/poe2/{quote(league, safe='')}/{search_id}"
            if search_id
            else presets[active_key]["url"]
        )

        result: dict[str, Any] = {
            "league": league,
            "status_option": status_option,
            "active_preset": active_key,
            "auto_relaxed": auto_relaxed,
            "total": total,
            "listings": listings,
            "summary": summary,
            "direct_url": direct_url,
            "presets": presets,
            "error": error_msg,
            "from_cache": False,
            "catalog": self.stats_catalog.get_status(),
            "rate_limit": self.limiter.snapshot(),
        }
        if error_msg is None:
            self._cache[cache_k] = (now, result)
            self._save_comp_snapshot(item, league, active_key, status_option, total, summary)
        return result
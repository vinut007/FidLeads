"""Global stock quotes from Yahoo Finance's public endpoints (no API key).

Input can be a ticker on any exchange (``AAPL``, ``RELIANCE.NS``,
``7203.T``, ``0700.HK``, ``SHEL.L``, ``SAP.DE``, ``005930.KS``, ``BTC-USD``,
``^NSEI``) or a company name (``Reliance Industries``), which is resolved to
its best listing symbol through Yahoo's search endpoint.

Two Yahoo endpoints are used:

* ``/v7/finance/quote`` — batched, richest payload (market cap, P/E, EPS,
  dividend yield, 52-week range, day range, volume, averages). It needs the
  rotating cookie + crumb pair; both are cached and refreshed on 401.
* ``/v8/finance/chart/<symbol>`` — keyless per-symbol fallback used when the
  batch endpoint omits a symbol (some international listings) or the crumb
  cannot be obtained.

Nothing is fabricated: a symbol that Yahoo does not return is ``NOT FOUND``,
a throttled request is ``RATE LIMITED``, and every row says which endpoint
answered it. Public quote data can be delayed depending on the exchange and
is not licensed for commercial redistribution; use a licensed market-data
provider if you need redistribution rights.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote as urlquote

import requests

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"
_CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"

_BATCH_SIZE = 50
_WORKERS = 6
_CACHE_TTL = 30.0
_COOLDOWN = 60.0

OK = "OK"
NOT_FOUND = "NOT FOUND"
NO_SYMBOL = "NO SYMBOL"
RATE_LIMITED = "RATE LIMITED"
ERROR = "ERROR"

# Yahoo exchange suffixes. A user may type "NSE:RELIANCE" instead of
# "RELIANCE.NS"; the prefix is translated to the suffix Yahoo expects.
_EXCHANGE_SUFFIX = {
    "NSE": ".NS", "NSEI": ".NS", "BSE": ".BO",
    "NASDAQ": "", "NYSE": "", "AMEX": "", "US": "",
    "LSE": ".L", "LON": ".L", "TSE": ".T", "TYO": ".T", "JPX": ".T",
    "HKEX": ".HK", "HKG": ".HK", "XETRA": ".DE", "ETR": ".DE", "FRA": ".F",
    "KRX": ".KS", "KOSDAQ": ".KQ", "ASX": ".AX", "TSX": ".TO", "TSXV": ".V",
    "SGX": ".SI", "EPA": ".PA", "AMS": ".AS", "BIT": ".MI", "BME": ".MC",
    "OMX": ".ST", "OSL": ".OL", "CPH": ".CO", "HEL": ".HE", "WSE": ".WA",
    "IST": ".IS", "SAO": ".SA", "JSE": ".JO", "TAE": ".TA", "KLSE": ".KL",
    "SET": ".BK", "IDX": ".JK", "PSE": ".PS", "NZX": ".NZ",
    "SHZ": ".SZ", "SHA": ".SS", "SSE": ".SS",
}

_SYMBOL_RE = re.compile(r"^[A-Z0-9^=.\-]{1,24}$")
_CLASS_SHARE_RE = re.compile(r"^[A-Z]{1,6}\.[A-Z]$")

_ALLOWED_SEARCH_TYPES = {
    "EQUITY", "ETF", "MUTUALFUND", "INDEX", "CRYPTOCURRENCY",
    "CURRENCY", "FUTURE",
}

# (crumb, A3 cookie, fetched_at)
_crumb_state: tuple[str, str, float] | None = None
_state_lock = threading.Lock()
_cooldown_until = 0.0

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


class RateLimited(Exception):
    """Yahoo returned 429; every caller should back off for a minute."""


# --------------------------------------------------------------------------
# symbol normalisation
# --------------------------------------------------------------------------

def norm_symbol(raw: Any) -> str | None:
    """Turn user input into the symbol Yahoo expects, or None if empty.

    ``nse:reliance`` -> ``RELIANCE.NS``; ``nasdaq:aapl`` -> ``AAPL``;
    ``aapl.us`` -> ``AAPL``; ``brk.b`` -> ``BRK-B``. Names with spaces are
    returned unchanged (they are handled by the search endpoint).
    """
    value = str(raw or "").strip()
    if not value or value.lower() in {"none", "nan", "null", "-"}:
        return None
    if any(ch.isspace() for ch in value):
        return value  # company name, not a ticker

    value = value.upper()
    if ":" in value:
        prefix, _, tail = value.partition(":")
        if prefix.strip() in _EXCHANGE_SUFFIX and tail.strip():
            value = tail.strip() + _EXCHANGE_SUFFIX[prefix.strip()]

    if value.endswith(".US"):
        value = value[:-3]
    elif _CLASS_SHARE_RE.match(value):
        value = value.replace(".", "-")

    if not _SYMBOL_RE.match(value):
        return None
    return value


def is_symbol_like(value: str) -> bool:
    return bool(_SYMBOL_RE.match(value)) and not any(c.isspace() for c in value)


# --------------------------------------------------------------------------
# HTTP plumbing: crumb + cookie cache
# --------------------------------------------------------------------------

def _new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_HEADERS)
    return s


def _refresh_crumb() -> tuple[str, str]:
    """Fetch a fresh (crumb, A3 cookie) pair from Yahoo."""
    global _crumb_state
    s = _new_session()
    # fc.yahoo.com answers 404 but sets the A3 consent cookie.
    try:
        s.get("https://fc.yahoo.com", timeout=12)
    except requests.RequestException:
        pass
    r = s.get(_CRUMB_URL, timeout=12)
    r.raise_for_status()
    crumb = (r.text or "").strip()
    cookie = s.cookies.get("A3") or ""
    if not crumb or crumb == "null" or crumb.startswith("{"):
        raise RuntimeError("Yahoo did not return a usable crumb")
    _crumb_state = (crumb, cookie, time.time())
    return crumb, cookie


def _crumb() -> tuple[str, str]:
    with _state_lock:
        state = _crumb_state
        if state is None or time.time() - state[2] > 1800:
            return _refresh_crumb()
        return state[0], state[1]


def _session_with_cookie(cookie: str) -> requests.Session:
    s = _new_session()
    if cookie:
        s.cookies.set("A3", cookie, domain=".yahoo.com")
    return s


def _enter_cooldown() -> None:
    global _cooldown_until
    _cooldown_until = time.time() + _COOLDOWN


def _in_cooldown() -> bool:
    return time.time() < _cooldown_until


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------

def _cache_get(key: str) -> dict[str, Any] | None:
    with _cache_lock:
        item = _cache.get(key)
        if not item:
            return None
        saved_at, value = item
        if time.time() - saved_at > _CACHE_TTL:
            _cache.pop(key, None)
            return None
        return value


def _cache_set(key: str, value: dict[str, Any]) -> None:
    with _cache_lock:
        if len(_cache) > 20_000:
            # Cheap bound: drop the oldest half instead of growing forever
            # on a 1M-row job with unique symbols.
            for stale in sorted(_cache, key=lambda k: _cache[k][0])[:10_000]:
                _cache.pop(stale, None)
        _cache[key] = (time.time(), value)


# --------------------------------------------------------------------------
# Yahoo quote endpoints
# --------------------------------------------------------------------------

def _quote_batch(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """One /v7 quote call. Returns {symbol: raw quote}. Raises RateLimited."""
    if not symbols or _in_cooldown():
        if _in_cooldown():
            raise RateLimited
        return {}
    crumb, cookie = _crumb()
    session = _session_with_cookie(cookie)
    params = {"symbols": ",".join(symbols), "crumb": crumb}
    try:
        r = session.get(_QUOTE_URL, params=params, timeout=25)
    except requests.RequestException as exc:
        raise RuntimeError(f"quote request failed: {exc}") from exc

    if r.status_code in (401, 406):
        # Crumb expired: refresh once and retry.
        crumb, cookie = _refresh_crumb()
        session = _session_with_cookie(cookie)
        r = session.get(
            _QUOTE_URL,
            params={"symbols": ",".join(symbols), "crumb": crumb},
            timeout=25,
        )
    if r.status_code == 429:
        _enter_cooldown()
        raise RateLimited
    if r.status_code >= 400:
        raise RuntimeError(f"quote HTTP {r.status_code}")

    try:
        data = r.json()
    except ValueError as exc:
        raise RuntimeError("quote returned non-JSON") from exc

    out: dict[str, dict[str, Any]] = {}
    for item in (data.get("quoteResponse") or {}).get("result") or []:
        symbol = str(item.get("symbol") or "").upper()
        if symbol:
            out[symbol] = item
    return out


def _chart_quote(symbol: str) -> dict[str, Any] | None:
    """Keyless per-symbol fallback; returns the raw chart ``meta`` dict."""
    if _in_cooldown():
        raise RateLimited
    url = _CHART_URL.format(symbol=urlquote(symbol, safe=""))
    try:
        r = requests.get(
            url,
            params={"range": "1d", "interval": "1d"},
            headers=_HEADERS,
            timeout=20,
        )
    except requests.RequestException:
        return None
    if r.status_code == 429:
        _enter_cooldown()
        raise RateLimited
    if r.status_code >= 400:
        return None
    try:
        payload = r.json()
    except ValueError:
        return None
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return None
    meta = results[0].get("meta") or {}
    return meta if meta.get("regularMarketPrice") is not None else None


def _search_symbol(query: str, *, strict_prefix: bool = False) -> dict[str, Any] | None:
    """Resolve a company name (or a suffix-less ticker) to a Yahoo listing."""
    if _in_cooldown():
        raise RateLimited
    try:
        r = requests.get(
            _SEARCH_URL,
            params={
                "q": query,
                "quotesCount": 12,
                "newsCount": 0,
                "listsCount": 0,
                "enableFuzzyQuery": "false",
            },
            headers=_HEADERS,
            timeout=20,
        )
    except requests.RequestException:
        return None
    if r.status_code == 429:
        _enter_cooldown()
        raise RateLimited
    if r.status_code >= 400:
        return None
    try:
        quotes = r.json().get("quotes") or []
    except ValueError:
        return None

    allowed = [
        q for q in quotes
        if str(q.get("quoteType") or "").upper() in _ALLOWED_SEARCH_TYPES
    ]
    if not allowed:
        return None

    if strict_prefix:
        # An uppercase ticker that Yahoo did not recognise must not silently
        # become an unrelated company. Accept the same base symbol on another
        # exchange, or a listing whose name actually contains the query.
        query_up = query.upper().strip()
        def matches(q: dict[str, Any]) -> bool:
            symbol = str(q.get("symbol") or "").upper()
            name = str(
                q.get("longname") or q.get("shortname") or ""
            ).upper()
            return (
                symbol == query_up
                or symbol.startswith(query_up + ".")
                or query_up in name
            )

        allowed = [q for q in allowed if matches(q)]
        if not allowed:
            return None

    def rank(q: dict[str, Any]) -> tuple[int, float]:
        qtype = str(q.get("quoteType") or "").upper()
        return (0 if qtype in {"EQUITY", "ETF"} else 1, -float(q.get("score") or 0))

    best = sorted(allowed, key=rank)[0]
    return {
        "symbol": str(best.get("symbol") or "").upper(),
        "name": best.get("longname") or best.get("shortname") or "",
        "exchange": best.get("exchDisp") or best.get("exchange") or "",
        "score": best.get("score"),
        "quote_type": best.get("quoteType"),
    }


# --------------------------------------------------------------------------
# mapping to output columns
# --------------------------------------------------------------------------

def _first(quote: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = quote.get(key)
        if value not in (None, ""):
            return value
    return ""


def _iso_time(value: Any) -> str:
    try:
        ts = int(value)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _from_v7(quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "company_name": _first(quote, "longName", "shortName", "displayName"),
        "exchange": _first(quote, "fullExchangeName", "exchange"),
        "currency": _first(quote, "currency"),
        "price": _first(quote, "regularMarketPrice"),
        "change": _first(quote, "regularMarketChange"),
        "change_percent": _first(quote, "regularMarketChangePercent"),
        "previous_close": _first(quote, "regularMarketPreviousClose"),
        "open": _first(quote, "regularMarketOpen"),
        "day_high": _first(quote, "regularMarketDayHigh"),
        "day_low": _first(quote, "regularMarketDayLow"),
        "fifty_two_week_high": _first(quote, "fiftyTwoWeekHigh"),
        "fifty_two_week_low": _first(quote, "fiftyTwoWeekLow"),
        "fifty_two_week_change_percent": _first(quote, "fiftyTwoWeekChangePercent"),
        "fifty_day_average": _first(quote, "fiftyDayAverage"),
        "two_hundred_day_average": _first(quote, "twoHundredDayAverage"),
        "volume": _first(quote, "regularMarketVolume"),
        "avg_volume": _first(quote, "averageDailyVolume3Month", "averageDailyVolume10Day"),
        "market_cap": _first(quote, "marketCap"),
        "shares_outstanding": _first(quote, "sharesOutstanding"),
        "pe_ratio": _first(quote, "trailingPE"),
        "forward_pe": _first(quote, "forwardPE"),
        "eps": _first(quote, "epsTrailingTwelveMonths"),
        "dividend_yield_percent": _first(quote, "dividendYield"),
        "price_to_book": _first(quote, "priceToBook"),
        "bid": _first(quote, "bid"),
        "ask": _first(quote, "ask"),
        "quote_type": _first(quote, "quoteType"),
        "market_state": _first(quote, "marketState"),
        "delay_minutes": _first(quote, "exchangeDataDelayedBy"),
        "quote_source": _first(quote, "quoteSourceName"),
        "quote_time": _iso_time(quote.get("regularMarketTime")),
        "source": "Yahoo Finance",
    }


def _from_chart(meta: dict[str, Any]) -> dict[str, Any]:
    price = meta.get("regularMarketPrice")
    previous = _first(meta, "previousClose", "chartPreviousClose")
    change = ""
    change_pct = ""
    try:
        if price is not None and previous not in ("", None) and float(previous) != 0:
            change = float(price) - float(previous)
            change_pct = change / float(previous) * 100.0
    except (TypeError, ValueError):
        pass
    return {
        "company_name": _first(meta, "longName", "shortName"),
        "exchange": _first(meta, "fullExchangeName", "exchangeName"),
        "currency": _first(meta, "currency"),
        "price": price if price is not None else "",
        "change": change,
        "change_percent": change_pct,
        "previous_close": previous,
        "open": "",
        "day_high": _first(meta, "regularMarketDayHigh"),
        "day_low": _first(meta, "regularMarketDayLow"),
        "fifty_two_week_high": _first(meta, "fiftyTwoWeekHigh"),
        "fifty_two_week_low": _first(meta, "fiftyTwoWeekLow"),
        "fifty_two_week_change_percent": "",
        "fifty_day_average": "",
        "two_hundred_day_average": "",
        "volume": _first(meta, "regularMarketVolume"),
        "avg_volume": "",
        "market_cap": "",
        "shares_outstanding": "",
        "pe_ratio": "",
        "forward_pe": "",
        "eps": "",
        "dividend_yield_percent": "",
        "price_to_book": "",
        "bid": "",
        "ask": "",
        "quote_type": _first(meta, "instrumentType"),
        "market_state": "",
        "delay_minutes": _first(meta, "exchangeDataDelayedBy"),
        "quote_source": "Yahoo Finance chart",
        "quote_time": _iso_time(meta.get("regularMarketTime")),
        "source": "Yahoo Finance (chart)",
    }


def _blank_columns(status: str) -> dict[str, Any]:
    return {
        **{key: "" for key in _from_v7({})},
        "status": status,
        "resolved_symbol": "",
        "match_score": "",
        "match_type": "",
    }


def _result(
    query: str,
    status: str,
    *,
    quote: dict[str, Any] | None = None,
    resolved_symbol: str = "",
    match_score: Any = "",
    match_type: str = "",
    source: str = "",
) -> dict[str, Any]:
    if quote:
        columns = _from_v7(quote) if source == "Yahoo Finance" else _from_chart(quote)
    else:
        columns = _blank_columns(status)
    columns.update(
        {
            "status": status,
            "resolved_symbol": resolved_symbol,
            "match_score": match_score,
            "match_type": match_type,
        }
    )
    if quote and not columns.get("source"):
        columns["source"] = source
    return columns


# --------------------------------------------------------------------------
# public lookup
# --------------------------------------------------------------------------

def lookup_many(queries: list[Any], *, resolve_names: bool = True) -> list[dict[str, Any]]:
    """Quote every input in order. One bad/throttled row never raises."""
    normalised: list[str | None] = []
    for raw in queries:
        text = str(raw or "").strip()
        normalised.append(norm_symbol(text) if text else None)

    results: list[dict[str, Any] | None] = [None] * len(queries)
    unresolved: dict[str, list[int]] = {}
    originals: dict[str, str] = {}

    for idx, norm in enumerate(normalised):
        if norm is None:
            results[idx] = _result(str(queries[idx] or ""), NO_SYMBOL)
            continue
        cached = _cache_get(norm)
        if cached is not None:
            results[idx] = cached
            continue
        unresolved.setdefault(norm, []).append(idx)
        originals.setdefault(norm, str(queries[idx] or "").strip())

    if not unresolved:
        return [r for r in results if r is not None]  # type: ignore[return-value]

    # --- symbol-like inputs: one batched v7 call per 50 symbols ---------
    symbol_inputs = [q for q in unresolved if is_symbol_like(q)]
    raw_quotes: dict[str, dict[str, Any]] = {}
    if symbol_inputs:
        if _in_cooldown():
            for q in symbol_inputs:
                results = _finish_group(results, unresolved, q, _result(q, RATE_LIMITED))
            symbol_inputs = []
        else:
            for start in range(0, len(symbol_inputs), _BATCH_SIZE):
                chunk = symbol_inputs[start:start + _BATCH_SIZE]
                try:
                    raw_quotes.update(_quote_batch(chunk))
                except RateLimited:
                    for q in symbol_inputs[start:]:
                        results = _finish_group(
                            results, unresolved, q, _result(q, RATE_LIMITED)
                        )
                    symbol_inputs = symbol_inputs[:start]
                    break
                except Exception:  # noqa: BLE001 - fall back to chart per symbol
                    pass

            for q in symbol_inputs:
                quote = raw_quotes.get(q)
                if quote:
                    columns = _result(
                        q, OK, quote=quote, resolved_symbol=q, match_type="exact",
                        source="Yahoo Finance",
                    )
                    _cache_set(q, columns)
                    _cache_set(str(quote.get("symbol") or q), columns)
                    results = _finish_group(results, unresolved, q, columns)

    # --- still missing + name inputs: chart/search concurrently ---------
    remaining = [q for q in unresolved if results[unresolved[q][0]] is None]
    if remaining:
        def work(query: str) -> dict[str, Any]:
            if _in_cooldown():
                return _result(query, RATE_LIMITED)
            if is_symbol_like(query):
                try:
                    meta = _chart_quote(query)
                except RateLimited:
                    return _result(query, RATE_LIMITED)
                except Exception:  # noqa: BLE001
                    meta = None
                if meta:
                    return _result(
                        query, OK, quote=meta, resolved_symbol=query,
                        match_type="exact", source="Yahoo Finance (chart)",
                    )
                if resolve_names:
                    original = originals.get(query, query)
                    strict = (
                        is_symbol_like(original)
                        and original == original.upper()
                        and original != original.lower()
                    )
                    found = _search_symbol(original, strict_prefix=strict)
                    if found:
                        return _quote_resolved(query, found)
                return _result(query, NOT_FOUND)

            # company name -> best listing
            found = _search_symbol(originals.get(query, query))
            if not found:
                return _result(query, NOT_FOUND)
            return _quote_resolved(query, found)

        with ThreadPoolExecutor(max_workers=min(_WORKERS, len(remaining))) as pool:
            for query, columns in zip(remaining, pool.map(work, remaining)):
                if columns.get("status") == OK:
                    _cache_set(query, columns)
                results = _finish_group(results, unresolved, query, columns)

    for idx, columns in enumerate(results):
        if columns is None:
            columns = _result(str(queries[idx] or ""), NOT_FOUND)
            results[idx] = columns
    return results  # type: ignore[return-value]


def _quote_resolved(query: str, found: dict[str, Any]) -> dict[str, Any]:
    """Quote a symbol discovered through search, with chart fallback."""
    symbol = found["symbol"]
    try:
        quotes = _quote_batch([symbol])
        quote = quotes.get(symbol)
        if quote:
            return _result(
                query, OK, quote=quote, resolved_symbol=symbol,
                match_score=found.get("score", ""), match_type="search",
                source="Yahoo Finance",
            )
    except RateLimited:
        return _result(query, RATE_LIMITED)
    except Exception:  # noqa: BLE001
        pass
    try:
        meta = _chart_quote(symbol)
    except RateLimited:
        return _result(query, RATE_LIMITED)
    except Exception:  # noqa: BLE001
        meta = None
    if meta:
        return _result(
            query, OK, quote=meta, resolved_symbol=symbol,
            match_score=found.get("score", ""), match_type="search",
            source="Yahoo Finance (chart)",
        )
    return _result(query, NOT_FOUND)


def _finish_group(
    results: list[dict[str, Any] | None],
    groups: dict[str, list[int]],
    query: str,
    columns: dict[str, Any],
) -> list[dict[str, Any] | None]:
    for idx in groups.get(query, []):
        results[idx] = dict(columns)
    return results


def lookup_one(raw: Any, *, resolve_names: bool = True) -> dict[str, Any]:
    return lookup_many([raw], resolve_names=resolve_names)[0]

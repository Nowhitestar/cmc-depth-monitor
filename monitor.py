#!/usr/bin/env python3
"""Monitor CoinMarketCap Binance market-pair 2% depth and send Telegram alerts."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CMC_CRYPTO_MARKET_PAIRS_ENDPOINT = "https://api.coinmarketcap.com/data-api/v3/cryptocurrency/market-pairs/latest"
TELEGRAM_ENDPOINT = "https://api.telegram.org/bot{token}/{method}"
DEFAULT_PAIRS = "C/USDT,C/USDC"
DEFAULT_THRESHOLD_USD = 30000.0
DEFAULT_INTERVAL_SECONDS = 1800
DEFAULT_EXCHANGE_SLUG = "binance"
DEFAULT_CRYPTO_SLUG = "chainbase"
DEFAULT_CONFIRM_ALERT_SECONDS = 20


@dataclass(frozen=True)
class PairDepth:
    market_pair: str
    base_symbol: str
    quote_symbol: str
    price: float | None
    depth_negative_two: float | None
    depth_positive_two: float | None
    volume_usd: float | None
    last_updated: str | None
    market_url: str | None

    @property
    def min_depth(self) -> float | None:
        vals = [v for v in (self.depth_negative_two, self.depth_positive_two) if v is not None]
        return min(vals) if vals else None

    def is_below(self, threshold: float) -> bool:
        return self.min_depth is None or self.min_depth < threshold


def env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def http_json(url: str, *, timeout: int = 30, headers: dict[str, str] | None = None, data: bytes | None = None) -> dict[str, Any]:
    req = Request(url, data=data, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} for {url}: {body[:500]}") from e
    except URLError as e:
        raise RuntimeError(f"Network error for {url}: {e}") from e


def fetch_market_pairs(crypto_slug: str, category: str = "spot", page_size: int = 100) -> list[dict[str, Any]]:
    all_pairs: list[dict[str, Any]] = []
    start = 1
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; cmc-depth-monitor/1.0)",
        "Accept": "application/json,text/plain,*/*",
    }
    while True:
        query = urlencode({"slug": crypto_slug, "start": start, "limit": page_size, "category": category})
        payload = http_json(f"{CMC_CRYPTO_MARKET_PAIRS_ENDPOINT}?{query}", headers=headers)
        if "data" not in payload:
            raise RuntimeError(f"Unexpected CMC response: {payload}")
        rows = payload["data"].get("marketPairs", [])
        all_pairs.extend(rows)
        if len(rows) < page_size:
            break
        start += page_size
    return all_pairs


def parse_pair(row: dict[str, Any]) -> PairDepth:
    return PairDepth(
        market_pair=str(row.get("marketPair") or ""),
        base_symbol=str(row.get("baseSymbol") or ""),
        quote_symbol=str(row.get("quoteSymbol") or ""),
        price=_float(row.get("price")),
        depth_negative_two=_float(row.get("depthUsdNegativeTwo")),
        depth_positive_two=_float(row.get("depthUsdPositiveTwo")),
        volume_usd=_float(row.get("volumeUsd")),
        last_updated=row.get("lastUpdated"),
        market_url=row.get("marketUrl"),
    )


def _float(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def select_pairs(rows: Iterable[dict[str, Any]], wanted_pairs: Iterable[str]) -> dict[str, PairDepth]:
    wanted = {p.strip().upper().replace("_", "/") for p in wanted_pairs if p.strip()}
    found: dict[str, PairDepth] = {}
    for row in rows:
        pair = str(row.get("marketPair") or "").upper()
        compact = pair.replace("/", "")
        for target in wanted:
            if pair == target or compact == target.replace("/", ""):
                found[target] = parse_pair(row)
    return found


def fmt_usd(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"${value:,.0f}"


def filter_exchange(rows: Iterable[dict[str, Any]], exchange_slug: str) -> list[dict[str, Any]]:
    target = exchange_slug.strip().lower()
    return [row for row in rows if str(row.get("exchangeSlug") or "").lower() == target]


def build_message(
    depths: dict[str, PairDepth],
    wanted_pairs: list[str],
    threshold: float,
    *,
    alert_only: bool,
    exchange_slug: str,
    crypto_slug: str,
) -> str | None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines: list[str] = []
    triggered = False

    for raw_pair in wanted_pairs:
        key = raw_pair.strip().upper().replace("_", "/")
        item = depths.get(key)
        if item is None:
            triggered = True
            lines.extend([f"⚠️ {key}", f"状态：CMC 未找到 {exchange_slug} 交易对", ""])
            continue

        below = item.is_below(threshold)
        triggered = triggered or below
        mark = "⚠️" if below else "✅"
        lines.extend(
            [
                f"{mark} {item.market_pair}",
                f"价格：${item.price:,.6f}" if item.price is not None else "价格：N/A",
                f"+2% 深度：{fmt_usd(item.depth_positive_two)}",
                f"-2% 深度：{fmt_usd(item.depth_negative_two)}",
                f"最小侧：{fmt_usd(item.min_depth)}（阈值 {fmt_usd(threshold)}）",
                f"24h 成交额：{fmt_usd(item.volume_usd)}",
                f"CMC 时间：{item.last_updated or 'N/A'}",
                "",
            ]
        )

    if alert_only and not triggered:
        return None

    title = "⚠️ CMC 深度告警" if triggered else "✅ CMC 深度正常"
    subtitle = f"标的：{crypto_slug} / 交易所：{exchange_slug}"
    rule = f"规则：+2% 或 -2% 任一侧 < {fmt_usd(threshold)}"
    footer = f"检查时间：{now}"
    return "\n".join([title, subtitle, rule, "", *lines, footer]).strip()


def telegram_send(
    token: str,
    chat_id: str,
    text: str,
    *,
    message_thread_id: str | None = None,
    disable_notification: bool = False,
) -> dict[str, Any]:
    url = TELEGRAM_ENDPOINT.format(token=token, method="sendMessage")
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
        "disable_notification": "true" if disable_notification else "false",
    }
    if message_thread_id:
        payload["message_thread_id"] = message_thread_id
    data = urlencode(payload).encode("utf-8")
    return http_json(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})


def telegram_get_me(token: str) -> dict[str, Any]:
    return http_json(TELEGRAM_ENDPOINT.format(token=token, method="getMe"))


def parse_chat_ids(value: str | None) -> list[str]:
    return list(dict.fromkeys(chat_id.strip() for chat_id in (value or "").split(",") if chat_id.strip()))


def telegram_send_many(
    token: str,
    chat_ids: Iterable[str],
    text: str,
    *,
    message_thread_id: str | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    for chat_id in chat_ids:
        try:
            results.append(telegram_send(token, chat_id, text, message_thread_id=message_thread_id))
        except Exception as exc:
            errors.append(f"{chat_id}: {exc}")
    if errors:
        raise RuntimeError(f"Telegram delivery failed: {'; '.join(errors)}")
    return results


def run_once(args: argparse.Namespace) -> tuple[bool, str | None]:
    wanted_pairs = [p.strip().upper().replace("_", "/") for p in args.pairs.split(",") if p.strip()]

    def snapshot() -> str | None:
        rows = fetch_market_pairs(args.crypto_slug, args.category)
        rows = filter_exchange(rows, args.exchange_slug)
        depths = select_pairs(rows, wanted_pairs)
        return build_message(
            depths,
            wanted_pairs,
            args.threshold_usd,
            alert_only=args.alert_only,
            exchange_slug=args.exchange_slug,
            crypto_slug=args.crypto_slug,
        )

    message = snapshot()
    if message and args.alert_only and args.confirm_alert_seconds > 0:
        time.sleep(args.confirm_alert_seconds)
        message = snapshot()

    if message and args.chat_ids and args.bot_token and not args.dry_run:
        telegram_send_many(args.bot_token, args.chat_ids, message, message_thread_id=args.message_thread_id)
    return message is not None, message


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CMC Binance 2% depth monitor with Telegram alerts")
    parser.add_argument("--bot-token", default=env("TELEGRAM_BOT_TOKEN"), help="Telegram bot token; env TELEGRAM_BOT_TOKEN")
    parser.add_argument(
        "--chat-ids",
        "--chat-id",
        dest="chat_ids",
        default=env("TELEGRAM_CHAT_IDS", env("TELEGRAM_CHAT_ID")),
        help="Comma-separated Telegram target chat IDs; env TELEGRAM_CHAT_IDS (or legacy TELEGRAM_CHAT_ID)",
    )
    parser.add_argument("--message-thread-id", default=env("TELEGRAM_MESSAGE_THREAD_ID"), help="Optional Telegram forum topic thread ID")
    parser.add_argument("--pairs", default=env("PAIRS", DEFAULT_PAIRS), help="Comma-separated market pairs, e.g. C/USDT,C/USDC")
    parser.add_argument("--threshold-usd", type=float, default=float(env("THRESHOLD_USD", str(DEFAULT_THRESHOLD_USD))))
    parser.add_argument("--interval-seconds", type=int, default=int(env("INTERVAL_SECONDS", str(DEFAULT_INTERVAL_SECONDS))))
    parser.add_argument("--crypto-slug", default=env("CRYPTO_SLUG", DEFAULT_CRYPTO_SLUG), help="CoinMarketCap cryptocurrency slug, e.g. chainbase")
    parser.add_argument("--exchange-slug", default=env("EXCHANGE_SLUG", DEFAULT_EXCHANGE_SLUG))
    parser.add_argument("--confirm-alert-seconds", type=int, default=int(env("CONFIRM_ALERT_SECONDS", str(DEFAULT_CONFIRM_ALERT_SECONDS))), help="Wait and refetch before sending alerts to avoid transient CMC/orderbook blips")
    parser.add_argument("--category", default=env("CATEGORY", "spot"))
    parser.add_argument("--once", action="store_true", help="Run one check and exit")
    parser.add_argument("--alert-only", action=argparse.BooleanOptionalAction, default=env("ALERT_ONLY", "true").lower() not in {"0", "false", "no"})
    parser.add_argument("--dry-run", action="store_true", help="Print message instead of sending Telegram")
    parser.add_argument("--get-me", action="store_true", help="Validate bot token and print bot info")
    args = parser.parse_args(argv)
    args.chat_ids = parse_chat_ids(args.chat_ids)
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.get_me:
        if not args.bot_token:
            raise SystemExit("Missing TELEGRAM_BOT_TOKEN")
        print(json.dumps(telegram_get_me(args.bot_token), ensure_ascii=False, indent=2))
        return 0

    if not args.dry_run and not args.bot_token:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN; set env or pass --bot-token")
    if not args.dry_run and not args.chat_ids:
        raise SystemExit("Missing TELEGRAM_CHAT_IDS; set env or pass --chat-ids")

    while True:
        try:
            sent_or_printed, message = run_once(args)
            if message:
                print(message, flush=True)
            elif args.dry_run:
                print("No alert: all watched depths are above threshold.", flush=True)
        except Exception as exc:
            err = f"⚠️ CMC Binance 深度监控异常：{exc}"
            print(err, file=sys.stderr, flush=True)
            if args.bot_token and args.chat_ids and not args.dry_run:
                try:
                    telegram_send_many(args.bot_token, args.chat_ids, err, message_thread_id=args.message_thread_id)
                except Exception as send_exc:
                    print(f"Failed to send Telegram error alert: {send_exc}", file=sys.stderr, flush=True)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

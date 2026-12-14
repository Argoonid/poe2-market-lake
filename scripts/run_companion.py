from __future__ import annotations

import argparse
import webbrowser

import uvicorn

from poe2_lake.companion.server import store


def main() -> None:
    parser = argparse.ArgumentParser(description="Запуск локального компаньона PoE 2 и веб-терминала.")
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-sync", action="store_true", help="Не синхронизировать кэш из Neon при старте.")
    parser.add_argument("--no-browser", action="store_true", help="Не открывать вкладку браузера автоматически.")
    args = parser.parse_args()

    if not args.no_sync:
        print("Синхронизирую локальный SQLite-кэш с Neon PostgreSQL...")
        stats = store.sync_from_neon()
        print(
            f"Готово: {stats['exchange_synced']} exchange + {stats['items_synced']} items "
            f"(лига: {stats['league_slug']}). Neon больше не используется во время игры."
        )

    url = f"http://{args.host}:{args.port}"
    print(f"Веб-терминал доступен по адресу: {url}")
    print("В PoE 2 (на английском языке) наводи мышь на предмет и жми Ctrl+Alt+C или Ctrl+C.")

    if not args.no_browser:
        webbrowser.open(url)

    uvicorn.run("poe2_lake.companion.server:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
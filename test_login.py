from __future__ import annotations

import asyncio
import json

from config import Config
from cronometer_client import CronometerClient


async def main() -> None:
    client = CronometerClient(Config.from_env())
    try:
        hits = await client.search_food("rice cakes", limit=3)
        print("SEARCH rice cakes:")
        print(json.dumps(hits, indent=2))
        summary = await client.get_daily_summary()
        print("\nDAILY CONSUMED:", json.dumps(summary["consumed"]))
        print("DAILY TARGETS: ", json.dumps(summary["targets"]))
        print("ENTRY COUNT:   ", summary["entry_count"])
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())

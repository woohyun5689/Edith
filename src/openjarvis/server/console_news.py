"""Recent public headlines for the main desktop console."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from enum import Enum

from fastapi import APIRouter

from openjarvis.tools.public_web import KST, headline_items

router = APIRouter()


class NewsCategory(str, Enum):
    ALL = "all"
    POLITICS = "politics"
    ECONOMY = "economy"
    SOCIETY = "society"
    WORLD = "world"
    TECHNOLOGY = "technology"
    SPORTS = "sports"
    CULTURE = "culture"
    ENTERTAINMENT = "entertainment"


_SECTION_FEEDS = {
    NewsCategory.POLITICS: ("https://www.yna.co.kr/rss/politics.xml", "연합뉴스"),
    NewsCategory.ECONOMY: ("https://www.yna.co.kr/rss/economy.xml", "연합뉴스"),
    NewsCategory.SOCIETY: ("https://www.yna.co.kr/rss/society.xml", "연합뉴스"),
    NewsCategory.WORLD: ("https://www.yna.co.kr/rss/international.xml", "연합뉴스"),
    NewsCategory.TECHNOLOGY: ("https://www.newsis.com/RSS/health.xml", "뉴시스"),
    NewsCategory.SPORTS: ("https://www.yna.co.kr/rss/sports.xml", "연합뉴스"),
    NewsCategory.CULTURE: ("https://www.yna.co.kr/rss/culture.xml", "연합뉴스"),
    NewsCategory.ENTERTAINMENT: (
        "https://www.yna.co.kr/rss/entertainment.xml",
        "연합뉴스",
    ),
}


@router.get("/v1/console/headlines")
def headline_preview(category: NewsCategory = NewsCategory.ALL) -> dict:
    today = datetime.now(KST).date()
    headlines = headline_items(
        "",
        today - timedelta(days=1),
        today,
        5,
        section_feed=_SECTION_FEEDS.get(category),
    )
    return {
        "category": category.value,
        "state": "unavailable" if headlines is None else "ready",
        "items": [
            {
                "id": item.url,
                "title": item.title,
                "detail": item.publisher,
                "when": item.published.isoformat(),
                "url": item.url,
            }
            for item in headlines or []
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--category",
        choices=[category.value for category in NewsCategory],
        default=NewsCategory.ALL.value,
    )
    args = parser.parse_args()
    print(json.dumps(headline_preview(NewsCategory(args.category)), ensure_ascii=True))

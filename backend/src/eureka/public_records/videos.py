"""Latest videos of official YouTube channels, read from their public feeds at most once an hour."""

import logging
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

CHANNELS = {"DGIPR Maharashtra": "UCByjAIVmAfQmZFcqhIHQ65w", "DD Sahyadri": "UC-bdz-5EeUPT7lp7oSg4D5w"}
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
REFRESH_SECONDS = 3600
RETRY_SECONDS = 300
MAX_BYTES = 1_000_000
_NS = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}

_lock = threading.Lock()
_latest: Dict[str, Dict[str, Any]] = {}
_next_check = float("-inf")


def parse_feed(xml: str, channel: str) -> List[Dict[str, str]]:
    videos = []
    for entry in ET.fromstring(xml).findall("atom:entry", _NS):
        video_id = entry.findtext("yt:videoId", "", _NS)
        if video_id:
            videos.append({
                "channel": channel, "video_id": video_id, "title": entry.findtext("atom:title", "", _NS),
                "published": entry.findtext("atom:published", "", _NS),
            })
    return videos


def _read_channel(channel: str, channel_id: str) -> Optional[Dict[str, Any]]:
    try:
        response = httpx.get(FEED.format(channel_id), timeout=8.0)
        response.raise_for_status()
        if len(response.content) > MAX_BYTES:
            raise ValueError("feed is too large")
        videos = parse_feed(response.text, channel)
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        logger.warning("The %s video feed could not be read: %s", channel, type(exc).__name__)
        return None
    return {"channel": channel, "checked_at": datetime.now(timezone.utc).isoformat(), "videos": videos} if videos else None


def latest_videos() -> List[Dict[str, Any]]:
    """Videos per channel. A channel that cannot be read keeps its last list and the time it was read."""
    global _next_check
    with _lock:
        if time.monotonic() >= _next_check:
            found = {channel: _read_channel(channel, channel_id) for channel, channel_id in CHANNELS.items()}
            _latest.update({channel: result for channel, result in found.items() if result})
            _next_check = time.monotonic() + (REFRESH_SECONDS if all(found.values()) else RETRY_SECONDS)
        return [_latest[channel] for channel in CHANNELS if channel in _latest]

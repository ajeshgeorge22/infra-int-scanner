"""Live video app: an origin that ffmpeg feeds with an HLS stream, a caching edge, and players that really play it.

Nothing is made up here: the players download playlists and segments, keep a buffer in real time, and report start-up
delay, delivery time and waiting time as they happen.
"""

from __future__ import annotations

import os
import random
import re
import threading
import time
from itertools import pairwise
from pathlib import Path
from typing import Any

from common import BUCKETS, SERVICE, Counter, Gauge, Histogram, Reply, call, heavy, log, serve, stopping, text

MEDIA = Path(os.environ.get("MEDIA_DIR", "/media/live"))
ORIGIN_URL = os.environ.get("ORIGIN_URL", "http://video-origin:8080")
EDGE_URL = os.environ.get("EDGE_URL", "http://video-edge:8080")
NAME = re.compile(r"/live/((?:low|high)(?:\.m3u8|_\d{1,12}\.ts))")
KINDS = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t"}
PLAYERS, HEAVY_PLAYERS = 12, 90
CACHED_SEGMENTS = 24


def origin(path: str, _query: dict[str, str], _body: Any) -> Reply | None:
    found = NAME.fullmatch(path)
    if not found:
        return None
    file = MEDIA / found[1]
    try:
        return 200, file.read_bytes(), KINDS[file.suffix]
    except FileNotFoundError:
        return text(404, "This part of the stream is not available.")


if SERVICE == "video-edge":
    DELIVERED = Counter("cdn_bytes_total", "Bytes delivered to viewers")
    CACHE = Counter("edge_cache_requests_total", "Requests by cache result", ["result"])
    cache: dict[str, tuple[float, Reply]] = {}
    cache_lock = threading.Lock()


def edge(path: str, _query: dict[str, str], _body: Any) -> Reply | None:
    """Segments never change, so they are kept. Playlists are kept for one second."""
    if not NAME.fullmatch(path):
        return None
    now = time.monotonic()
    with cache_lock:
        kept = cache.get(path)
    if kept and (path.endswith(".ts") or now - kept[0] < 1):
        CACHE.labels("hit").inc()
        DELIVERED.inc(len(kept[1][1]))
        return kept[1]
    CACHE.labels("miss").inc()
    status, body = call("video-origin", ORIGIN_URL + path)
    if status != 200 or not body:
        return text(status if status != 200 else 502, "The origin did not deliver this part.")
    answer = (200, body, KINDS[Path(path).suffix])
    with cache_lock:
        cache[path] = (now, answer)
        for old in sorted(cache, key=lambda p: cache[p][0])[:-CACHED_SEGMENTS]:
            del cache[old]
    DELIVERED.inc(len(body))
    return answer


if SERVICE == "video-players":
    STARTUP = Histogram("stream_startup_delay_seconds", "Time until playback starts", buckets=BUCKETS)
    SEGMENT = Histogram("stream_segment_delivery_seconds", "Time to download a segment", buckets=BUCKETS)
    REBUFFER = Counter("stream_rebuffer_seconds_total", "Time that playback stood still")
    WATCH = Counter("stream_watch_seconds_total", "Time that video played")
    STARTS = Counter("stream_playback_starts_total", "Playbacks started")
    ERRORS = Counter("stream_playback_errors_total", "Playbacks that failed")
    SESSIONS = Gauge("stream_active_sessions", "Active players")


def number_of(name: str) -> int:
    return int(name.rsplit("_", 1)[-1].removesuffix(".ts"))


def playlist(quality: str) -> list[tuple[str, float]]:
    status, body = call("video-edge", f"{EDGE_URL}/live/{quality}.m3u8")
    if status != 200 or not body:
        raise ConnectionError("no playlist")
    lines = body.decode().splitlines()
    return [
        (name, float(info.removeprefix("#EXTINF:").rstrip(",")))
        for info, name in pairwise(lines)
        if info.startswith("#EXTINF:")
    ]


def play(seconds: float) -> None:
    """One viewing session. The buffer drains in real time; when it is empty, the viewer waits."""
    opened = time.monotonic()
    quality, last, buffered, playing_since = "high", 0, 0.0, 0.0
    clock = opened
    while time.monotonic() - opened < seconds and not stopping.is_set():
        segments = playlist(quality)
        fresh = [s for s in segments if number_of(s[0]) > last] if last else segments[-3:]
        if not fresh:
            stopping.wait(0.5)
        for name, length in fresh:
            begun = time.monotonic()
            status, body = call("video-edge", f"{EDGE_URL}/live/{name}")
            if status != 200 or not body:
                raise ConnectionError("no segment")
            took = time.monotonic() - begun
            SEGMENT.observe(took)
            quality = "low" if took > length / 2 else "high"  # Adapts the bitrate as real players do.
            last, buffered = number_of(name), buffered + length
            if not playing_since:
                playing_since = clock = time.monotonic()
                STARTS.inc()
                STARTUP.observe(playing_since - opened)
        if playing_since:
            now = time.monotonic()
            passed, clock = now - clock, now
            watched = min(passed, buffered)
            buffered -= watched
            WATCH.inc(watched)
            REBUFFER.inc(max(0.0, passed - watched))
            if buffered > 3:
                stopping.wait(0.5)


def viewer(number: int) -> None:
    while not stopping.is_set():
        if number >= (HEAVY_PLAYERS if heavy() else PLAYERS):
            stopping.wait(2)
            continue
        with SESSIONS.track_inprogress():
            try:
                play(random.uniform(20, 60))  # noqa: S311
            except (OSError, ValueError) as exc:
                STARTS.inc()
                ERRORS.inc()
                log("error", f"Playback failed: {exc}")
        stopping.wait(random.uniform(0.2, 2))  # noqa: S311


if SERVICE == "video-players":
    for index in range(HEAVY_PLAYERS):
        threading.Thread(target=viewer, args=(index,), daemon=True).start()
    serve()
else:
    serve({"video-origin": origin, "video-edge": edge}[SERVICE])

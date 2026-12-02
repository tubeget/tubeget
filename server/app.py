#!/usr/bin/env python3
"""TubeGet backend: FastAPI + yt-dlp.

Endpoints:
  GET /api/info?url=<youtube url>
      -> {title, uploader, duration, thumbnail, webpage_url,
          formats: [{id, label, kind, filesize}]}
  GET /api/download?url=<youtube url>&format=<format id>
      -> file download (Content-Disposition: attachment)

Also serves the static frontend (../) at /.

Run:  uvicorn app:app --host 127.0.0.1 --port 8000
Requires: ffmpeg on PATH for MP3 extraction and MP4 merging.
"""
import os
import re
import shutil
import tempfile
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

SITE_ROOT = Path(__file__).resolve().parent.parent

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com",
    "music.youtube.com", "youtu.be",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
}

ALLOWED_HOSTS = YOUTUBE_HOSTS | {
    "instagram.com", "www.instagram.com",
    "tiktok.com", "www.tiktok.com", "m.tiktok.com",
    "vm.tiktok.com", "vt.tiktok.com",
    "twitter.com", "www.twitter.com", "x.com", "www.x.com",
    "facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch",
    "vimeo.com", "www.vimeo.com",
    "dailymotion.com", "www.dailymotion.com", "dai.ly",
    "reddit.com", "www.reddit.com", "old.reddit.com",
    "twitch.tv", "www.twitch.tv", "clips.twitch.tv",
    "soundcloud.com", "www.soundcloud.com",
}

# ---------------------------------------------------------------- rate limit
# Very small in-memory limiter (per process). For multi-worker or serious
# deployments, replace with a shared store (e.g. Redis) or nginx limit_req.
RATE_LIMITS = {
    "info": (30, 60),        # 30 requests / 60 s per IP
    "download": (10, 600),   # 10 requests / 600 s per IP
}
_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def rate_limited(ip: str, kind: str) -> bool:
    limit, window = RATE_LIMITS[kind]
    now = time.time()
    with _hits_lock:
        q = _hits[(kind, ip)]
        while q and q[0] < now - window:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


# ---------------------------------------------------------------- validation
def validate_url(url: str) -> str | None:
    """Return an error message, or None if the URL looks acceptable."""
    if not url or len(url) > 500:
        return "The URL is invalid."
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "The URL is invalid."
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        return ("This site is not supported. Supported sites: YouTube, "
                "Instagram, TikTok, X, Facebook, Vimeo, Dailymotion, "
                "Reddit, Twitch, and SoundCloud.")
    if host in YOUTUBE_HOSTS:
        if host == "youtu.be":
            if len(parsed.path.strip("/")) < 5:
                return "This URL could not be recognized as a video URL."
        elif "/watch" not in parsed.path and "/shorts/" not in parsed.path \
                and "/live/" not in parsed.path and "/embed/" not in parsed.path:
            return "Please enter the URL of a video page."
    return None


# ---------------------------------------------------------------- formats
MP4_HEIGHTS = [360, 480, 720, 1080]
MP3_BITRATES = [128, 320]

FORMAT_SELECTORS = {
    **{f"mp4-{h}": (
        f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]"
        f"/bestvideo[height<={h}]+bestaudio"
        f"/best[height<={h}]/best") for h in MP4_HEIGHTS},
    **{f"mp3-{b}": "bestaudio/best" for b in MP3_BITRATES},
}


def build_format_list(info: dict) -> list[dict]:
    """Build the user-facing format choices from yt-dlp metadata."""
    out: list[dict] = []
    formats = info.get("formats") or []

    heights = sorted({
        f["height"] for f in formats
        if f.get("height") and (f.get("vcodec") not in (None, "none"))
    })
    max_height = max(heights) if heights else None

    # approximate sizes of merged mp4s: best video <= h plus best audio
    audios = [f for f in formats if f.get("vcodec") == "none" and f.get("filesize")]
    best_audio_size = max((f["filesize"] for f in audios), default=0)

    has_video = any(f.get("vcodec") not in (None, "none") for f in formats)

    for h in MP4_HEIGHTS:
        if not has_video:
            break
        if max_height is None or h <= max_height or h == MP4_HEIGHTS[0]:
            size = None
            cand = [f["filesize"] for f in formats
                    if f.get("height") and f["height"] <= h and f.get("filesize")]
            if cand:
                size = max(cand) + best_audio_size
            out.append({"id": f"mp4-{h}", "label": f"MP4 {h}p",
                        "kind": "video", "filesize": size})
        if max_height is not None and h >= max_height:
            break

    duration = info.get("duration") or 0
    for b in MP3_BITRATES:
        size = int(duration * b * 1000 / 8) if duration else None
        out.append({"id": f"mp3-{b}", "label": f"MP3 {b}kbps",
                    "kind": "audio", "filesize": size})
    return out


def friendly_error(e: Exception, fallback: str) -> str:
    """Map yt-dlp errors to user-facing messages."""
    msg = str(e)
    if "Sign in to confirm" in msg or "not a bot" in msg:
        return ("YouTube is asking for a bot check, so the video could not "
                "be fetched. Please try again later.")
    if "Private video" in msg or "Video unavailable" in msg:
        return "This video cannot be fetched (it may be private or deleted)."
    if "login" in msg.lower() or "Login required" in msg or "cookies" in msg.lower():
        return ("This post requires a login to view, so it cannot be "
                "fetched. Try a public post instead.")
    if "Unsupported URL" in msg:
        return "This URL is not supported."
    if "age" in msg.lower() and "confirm" in msg.lower():
        return "Age-restricted videos cannot be fetched."
    return fallback


def sanitize_filename(name: str, ext: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    name = re.sub(r"\s+", " ", name)[:80] or "download"
    return f"{name}.{ext}"


# ------------------------------------------------------------ yt-dlp access
# YouTube answers data-center IPs with a "Sign in to confirm you're not
# a bot" challenge. The bgutil PO Token provider runs locally (started
# by start.sh on 127.0.0.1:4416) and the bgutil yt-dlp plugin fetches
# tokens from it automatically, which makes the web clients usable
# again. Try the web clients first (full format lists), then the app
# clients as a fallback.
PLAYER_CLIENT_SETS = [["web"], ["web_safari"], ["android"], ["ios"], ["tv"]]


def _with_proxy(opts: dict) -> dict:
    # Optional outbound proxy (e.g. a residential ISP proxy) set via the
    # PROXY_URL environment variable, e.g. http://user:pass@host:port or
    # socks5://user:pass@host:port. Unset = direct connection.
    proxy = os.environ.get("PROXY_URL", "").strip()
    if proxy:
        opts["proxy"] = proxy
    return opts


def _client_opts(base: dict, clients: list) -> dict:
    opts = dict(base)
    opts["extractor_args"] = {"youtube": {"player_client": clients}}
    return _with_proxy(opts)


def _is_youtube(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in YOUTUBE_HOSTS


def fetch_info(url: str) -> dict:
    base = {"quiet": True, "no_warnings": True, "noplaylist": True}
    if not _is_youtube(url):
        with yt_dlp.YoutubeDL(_with_proxy(dict(base))) as ydl:
            return ydl.extract_info(url, download=False)
    last_error = None
    for clients in PLAYER_CLIENT_SETS:
        try:
            with yt_dlp.YoutubeDL(_client_opts(base, clients)) as ydl:
                return ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as e:
            last_error = e
    raise last_error


def download_with_clients(url: str, base_opts: dict, kind: str):
    """Download trying each player client; return (info, file path)."""
    if not _is_youtube(url):
        with yt_dlp.YoutubeDL(_with_proxy(dict(base_opts))) as ydl:
            info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
            if kind == "mp3":
                path = str(Path(path).with_suffix(".mp3"))
            return info, path
    last_error = None
    for clients in PLAYER_CLIENT_SETS:
        try:
            with yt_dlp.YoutubeDL(_client_opts(base_opts, clients)) as ydl:
                info = ydl.extract_info(url, download=True)
                path = ydl.prepare_filename(info)
                if kind == "mp3":
                    path = str(Path(path).with_suffix(".mp3"))
                return info, path
        except yt_dlp.utils.DownloadError as e:
            last_error = e
    raise last_error


# ---------------------------------------------------------------- app
app = FastAPI(title="TubeGet API", docs_url=None, redoc_url=None)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/api/info")
def api_info(request: Request, url: str = Query(...)):
    if rate_limited(client_ip(request), "info"):
        return JSONResponse({"error": "Too many requests. Please wait a moment and try again."},
                            status_code=429)
    err = validate_url(url)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    try:
        info = fetch_info(url)
    except yt_dlp.utils.DownloadError as e:
        return JSONResponse(
            {"error": friendly_error(
                e, "Could not fetch the video information. Private, age-restricted, and region-restricted videos cannot be fetched.")},
            status_code=422)
    except Exception:
        return JSONResponse({"error": "A server error occurred."}, status_code=500)

    thumbs = info.get("thumbnails") or []
    thumbnail = info.get("thumbnail") or (thumbs[-1]["url"] if thumbs else "")
    return {
        "title": info.get("title"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration"),
        "thumbnail": thumbnail,
        "webpage_url": info.get("webpage_url") or url,
        "formats": build_format_list(info),
    }


@app.get("/api/download")
def api_download(request: Request, url: str = Query(...),
                 format: str = Query(..., alias="format")):
    if rate_limited(client_ip(request), "download"):
        return JSONResponse({"error": "You have reached the download limit. Please wait a moment and try again."},
                            status_code=429)
    err = validate_url(url)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    if format not in FORMAT_SELECTORS:
        return JSONResponse({"error": "Invalid format."}, status_code=400)

    kind, _, value = format.partition("-")
    tmpdir = tempfile.mkdtemp(prefix="tubeget-")
    cleanup = BackgroundTask(shutil.rmtree, tmpdir, ignore_errors=True)

    ydl_opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": FORMAT_SELECTORS[format],
        "outtmpl": os.path.join(tmpdir, "%(title)s.%(ext)s"),
        "max_filesize": 3 * 1024 * 1024 * 1024,  # 3 GiB safety cap
    }
    if kind == "mp4":
        ydl_opts["merge_output_format"] = "mp4"
    else:  # mp3
        ydl_opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": value,
        }]

    try:
        info, path = download_with_clients(url, ydl_opts, kind)
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return JSONResponse(
            {"error": friendly_error(
                e, "The download failed. This video may not be supported.")},
            status_code=422)
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return JSONResponse({"error": "A server error occurred."}, status_code=500)

    if not os.path.isfile(path):
        # merged/converted output may have a different suffix; take the
        # single produced file as a fallback.
        produced = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not produced:
            shutil.rmtree(tmpdir, ignore_errors=True)
            return JSONResponse({"error": "Failed to generate the file."},
                                status_code=500)
        path = str(produced[0])

    ext = "mp3" if kind == "mp3" else "mp4"
    filename = sanitize_filename(info.get("title") or "download", ext)
    media = "audio/mpeg" if kind == "mp3" else "video/mp4"
    return FileResponse(path, media_type=media, filename=filename,
                        background=cleanup)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/egress")
def egress():
    """Diagnostic: report the exit IP with and without the proxy."""
    import urllib.request

    def fetch(proxy_url: str | None) -> str:
        try:
            if proxy_url:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler(
                    {"http": proxy_url, "https": proxy_url}))
            else:
                opener = urllib.request.build_opener()
            with opener.open("https://api.ipify.org?format=json",
                             timeout=10) as r:
                return r.read().decode("utf-8", "replace")[:200]
        except Exception as e:  # diagnostic endpoint: report the failure
            return f"ERROR: {type(e).__name__}: {e}"[:200]

    proxy = os.environ.get("PROXY_URL", "").strip()
    return {"direct": fetch(None),
            "via_proxy": fetch(proxy) if proxy else "PROXY_URL not set"}


# Static frontend (must be mounted last so /api/* wins)
app.mount("/", StaticFiles(directory=SITE_ROOT, html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)

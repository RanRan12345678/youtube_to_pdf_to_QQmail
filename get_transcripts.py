"""
Part 2: Extract Transcripts from YouTube Videos
This script uses the Supadata API to fetch transcripts reliably.
Unlike the youtube-transcript-api library, Supadata doesn't get blocked by YouTube.
"""

import json
import os
import time
import requests
from dotenv import load_dotenv
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api.formatters import TextFormatter
from youtube_transcript_api._errors import (
    TranscriptsDisabled, NoTranscriptFound, AgeRestricted,
    VideoUnavailable, InvalidVideoId,
)

# Load the API key from .env file
load_dotenv()
SUPADATA_API_KEY = os.getenv("SUPADATA_API_KEY")

# Supadata API endpoint for transcripts (works for YouTube, TikTok, Instagram, etc.)
SUPADATA_TRANSCRIPT_URL = "https://api.supadata.ai/v1/transcript"

# Local cache so re-runs don't burn Supadata API quota
CACHE_FILE = os.path.join(os.path.dirname(__file__), "transcripts_cache.json")

# These exceptions mean the video definitively has NO transcript and never will
# (captions disabled / no captions in any language / age-restricted / deleted / bad id).
# When the YouTube fallback raises one of these, the caller marks the video terminal
# so Supadata is never called for it again. Transient errors (network, IP ban) are
# NOT in this tuple — those stay retryable.
NO_TRANSCRIPT_ERRORS = (TranscriptsDisabled, NoTranscriptFound, AgeRestricted,
                        VideoUnavailable, InvalidVideoId)


def _load_cache():
    if os.path.exists(CACHE_FILE) and os.path.getsize(CACHE_FILE) > 0:
        try:
            with open(CACHE_FILE, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            print(f"  ⚠ {CACHE_FILE} is empty/corrupt, starting fresh")
    return {}


def _save_to_cache(video_id, text):
    cache = _load_cache()
    cache[video_id] = text
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def _get_transcript_youtube_api(video_id):
    """
    Fallback: fetch transcript directly from YouTube via youtube-transcript-api.
    Used when Supadata is rate-limited or unavailable. Works on overseas runners
    (GitHub Actions) without proxy; locally relies on HTTP(S)_PROXY env vars.
    """
    try:
        fetched = YouTubeTranscriptApi().fetch(
            video_id,
            languages=["en", "zh", "zh-Hans", "zh-CN", "en-US"],
            preserve_formatting=True,
        )
        text = TextFormatter().format_transcript(fetched).strip()
        if text:
            return text, False
    except NO_TRANSCRIPT_ERRORS as e:
        # Definitive: this video has no captions and never will.
        print(f"  ⚠ youtube-transcript-api: {type(e).__name__} — no transcript (definitive)")
        return None, True
    except Exception as e:
        print(f"  ⚠ youtube-transcript-api fallback failed: {type(e).__name__} (transient)")
    return None, False


def get_transcript(video_id):
    """
    Get the transcript for a YouTube video.
    Priority: local cache → Supadata API (with 429 backoff) → youtube-transcript-api fallback.
    Returns the full text, or None if all sources fail.
    """
    # Check local cache first - no API call needed on cache hit
    cache = _load_cache()
    if video_id in cache and cache[video_id]:
        print("  ✓ Loaded transcript from local cache")
        return cache[video_id], False

    # --- Supadata primary path (retry once on 429) ---
    supadata_ok = bool(SUPADATA_API_KEY and SUPADATA_API_KEY != "your_supadata_api_key_here")
    if supadata_ok:
        for attempt in range(2):
            try:
                youtube_url = f"https://www.youtube.com/watch?v={video_id}"
                response = requests.get(
                    SUPADATA_TRANSCRIPT_URL,
                    params={"url": youtube_url, "text": "true"},
                    headers={"x-api-key": SUPADATA_API_KEY},
                    timeout=20,
                )
                if response.status_code == 200:
                    data = response.json()
                    text = ""
                    if data.get("content"):
                        text = data["content"].strip()
                    elif data.get("transcript"):
                        text = " ".join(seg.get("text", "") for seg in data["transcript"]).strip()
                    if text:
                        _save_to_cache(video_id, text)
                        return text, False
                    print(f"  ⚠ No transcript content in Supadata response")
                    break  # empty response, don't retry — go to fallback
                elif response.status_code == 429:
                    if attempt == 0:
                        print(f"  ⚠ Supadata rate-limited, backing off 5s and retrying...")
                        time.sleep(5)
                        continue
                    print(f"  ⚠ Supadata still rate-limited after retry, falling back")
                    break
                elif response.status_code in (401, 404):
                    print(f"  ⚠ Supadata {response.status_code}, falling back to YouTube API")
                    break
                else:
                    print(f"  ⚠ Supadata error {response.status_code}, falling back")
                    break
            except requests.exceptions.Timeout:
                print(f"  ⚠ Supadata timed out, falling back")
                break
            except Exception as e:
                print(f"  ⚠ Supadata error: {e}, falling back")
                break
    else:
        print("  ⚠ SUPADATA_API_KEY not set, using YouTube API directly")

    # --- Fallback: youtube-transcript-api ---
    print(f"  ↻ Trying youtube-transcript-api fallback...")
    text, no_transcript = _get_transcript_youtube_api(video_id)
    if text:
        _save_to_cache(video_id, text)
        print("  ✓ Got transcript via youtube-transcript-api fallback")
        return text, False

    print(f"  ⚠ No transcript available from any source")
    return None, no_transcript


def get_transcripts_for_videos(videos):
    """
    Get transcripts for a list of videos.
    Takes the video list from get_videos.py and adds transcripts.
    """
    print("\nExtracting transcripts via Supadata API...\n")
    print("=" * 60)

    for i, video in enumerate(videos):
        print(f"Getting transcript: {video['title'][:50]}...")

        transcript, _ = get_transcript(video["video_id"])

        if transcript:
            video["transcript"] = transcript
            word_count = len(transcript.split())
            print(f"  ✓ Got {word_count} words\n")
        else:
            video["transcript"] = None
            print(f"  ✗ No transcript available\n")

        # Small delay between requests to be nice to the API
        if i < len(videos) - 1:
            time.sleep(1)

    # Filter out videos without transcripts
    videos_with_transcripts = [v for v in videos if v.get("transcript")]

    print("=" * 60)
    print(f"Got transcripts for {len(videos_with_transcripts)} of {len(videos)} videos")

    return videos_with_transcripts


# Test it standalone
if __name__ == "__main__":
    # Test with a sample video
    test_video_id = "dQw4w9WgXcQ"  # Rick Astley - Never Gonna Give You Up
    print("Testing Supadata transcript extraction...")
    print(f"API Key configured: {'Yes' if SUPADATA_API_KEY and SUPADATA_API_KEY != 'your_supadata_api_key_here' else 'No'}")
    transcript, _ = get_transcript(test_video_id)
    if transcript:
        print(f"Got transcript! First 200 chars:\n{transcript[:200]}...")
    else:
        print("Failed to get transcript")

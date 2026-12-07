"""
Video Tracker: per-video state machine with resumable pipeline.
States: discovered → transcripted → article_written → sent.
A run picks up every non-sent video and resumes it from its current step,
relying on cached transcripts and cached articles (articles/<id>.json)
instead of re-calling paid APIs.
"""

import json
import os
from datetime import datetime, timedelta, timezone

STATE_FILE = os.path.join(os.path.dirname(__file__), "videos_state.json")
ARTICLES_DIR = os.path.join(os.path.dirname(__file__), "articles")

STATUS_DISCOVERED = "discovered"
STATUS_TRANSCRIPTED = "transcripted"
STATUS_ARTICLE_WRITTEN = "article_written"
STATUS_SENT = "sent"
STATUS_NO_TRANSCRIPT = "no_transcript"  # terminal: video has no captions, never retry


def load_state():
    if os.path.exists(STATE_FILE) and os.path.getsize(STATE_FILE) > 0:
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            print(f"  ⚠ {STATE_FILE} is empty/corrupt, starting fresh")
    return {"videos": {}}


def save_state(data):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _update(video_id, **fields):
    data = load_state()
    info = data["videos"].setdefault(video_id, {})
    info.update(fields)
    info["updated_at"] = datetime.now().isoformat()
    save_state(data)
    return info


def get_status(video_id):
    info = load_state()["videos"].get(video_id)
    return info.get("status") if info else None


def set_status(video_id, status, title="", channel="", url=""):
    return _update(video_id, status=status, title=title, channel=channel, url=url)


def sync_videos(videos):
    """
    Register unseen videos as 'discovered'.
    Returns every video that is not 'sent' yet — the resumable workset.
    """
    data = load_state()
    pending = []
    for video in videos:
        vid = video["video_id"]
        info = data["videos"].get(vid)
        if info is None:
            data["videos"][vid] = {
                "title": video["title"],
                "channel": video["channel"],
                "url": video["url"],
                "status": STATUS_DISCOVERED,
                "updated_at": datetime.now().isoformat(),
            }
            pending.append(video)
            print(f"  🆕 New video discovered: {video['title'][:50]}...")
        elif info.get("status") == STATUS_NO_TRANSCRIPT:
            print(f"  ⏭ Skipping (no transcript): {video['title'][:50]}...")
        elif info.get("status") != STATUS_SENT:
            pending.append(video)
        else:
            print(f"  ⏭ Skipping (sent): {video['title'][:50]}...")
    save_state(data)
    return pending


def article_path(video_id):
    return os.path.join(ARTICLES_DIR, f"{video_id}.json")


def load_article(video_id):
    if os.path.exists(article_path(video_id)):
        with open(article_path(video_id), "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def save_article(video_id, data):
    os.makedirs(ARTICLES_DIR, exist_ok=True)
    with open(article_path(video_id), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _beijing_today():
    """Runner 是 UTC，配额按北京时间算自然日。"""
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def mark_sent(video_ids):
    today = _beijing_today()
    for vid in video_ids:
        _update(vid, status=STATUS_SENT, sent_date=today)


def sent_today_count():
    """今日（北京时间）已发送的视频数，用于每日配额控制。"""
    today = _beijing_today()
    return sum(1 for info in load_state()["videos"].values()
               if info.get("status") == STATUS_SENT
               and info.get("sent_date") == today)


def mark_no_transcript(video_id, reason=""):
    """Mark a video as permanently having no transcript — it is skipped forever."""
    _update(video_id, status=STATUS_NO_TRANSCRIPT, no_transcript_reason=reason)


def summary():
    counts = {}
    for info in load_state()["videos"].values():
        s = info.get("status", "unknown")
        counts[s] = counts.get(s, 0) + 1
    return counts


# Utility to view current state
if __name__ == "__main__":
    data = load_state()
    print(f"Total tracked videos: {len(data['videos'])}\n")
    for video_id, info in data["videos"].items():
        print(f"• [{info.get('status')}] {info.get('channel')}: {info.get('title', '')[:50]}")

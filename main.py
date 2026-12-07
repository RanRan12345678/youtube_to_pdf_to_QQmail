"""
YouTube Newsletter Generator - Main Script
Fetch videos → transcripts → articles → email, with per-video state machine.
Each video advances: discovered → transcripted → article_written → sent.
A failed step resumes from that step on the next run, relying on cached data.
"""

import sys
import time
from datetime import datetime

from get_videos import main as fetch_videos
from get_transcripts import get_transcript
from write_articles import write_article, summarize_article
from send_email import send_newsletter
import video_tracker as tracker

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

_RUN_START = time.time()


def log(msg):
    elapsed = time.time() - _RUN_START
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts} +{elapsed:6.1f}s] {msg}", flush=True)


def _timed(label, fn, *args, **kwargs):
    log(f"▶ {label} ...")
    t0 = time.time()
    try:
        result = fn(*args, **kwargs)
    except Exception as e:
        log(f"✗ {label} 失败，耗时 {time.time() - t0:.1f}s — {type(e).__name__}: {e}")
        raise
    log(f"✓ {label} — {time.time() - t0:.1f}s")
    return result


def run():
    log("=" * 60)
    log("YOUTUBE NEWSLETTER GENERATOR")
    log("=" * 60)
    log(f"State: {tracker.summary()}")

    videos = _timed("STEP 1 拉取频道最新视频（YouTube Data API）", fetch_videos)

    if not videos:
        log("未获取到视频，请检查频道列表配置")
        return

    pending = _timed("STEP 2 同步状态机 / 收集待处理视频", tracker.sync_videos, videos)

    if not pending:
        log("没有待处理视频，全部已发送")
        return

    log(f"待处理视频 {len(pending)} 个")

    # 每天最多处理 3 个（按北京时间算自然日），配额用完则当天跳过，
    # 剩余视频留到明天由后续调度继续。配额按当日已发送数统计，
    # 存在状态文件里，重启/换机器都不会丢。
    DAILY_LIMIT = 3
    sent_today = tracker.sent_today_count()
    remaining = DAILY_LIMIT - sent_today
    if sent_today >= DAILY_LIMIT:
        log(f"今日配额已用完（今日已发送 {sent_today}/{DAILY_LIMIT} 个），"
            f"剩余 {len(pending)} 个明天继续")
        return
    if len(pending) > remaining:
        log(f"今日剩余配额 {remaining} 个，本轮处理 {remaining}/{len(pending)} 个，其余明天继续")
        pending = pending[:remaining]

    ready = []
    total = len(pending)
    for idx, video in enumerate(pending, 1):
        vid = video["video_id"]
        log(f"[{idx}/{total}] 开始处理：{video['title'][:60]} (state={tracker.get_status(vid)})")

        transcript, no_transcript = _timed(
            f"STEP 3 取字幕 video_id={vid}（Supadata≤45s + YouTube 兜底）",
            get_transcript, vid)
        if no_transcript:
            tracker.mark_no_transcript(vid)
            log("⊘ 该视频确定无字幕，标记终止态，后续不再请求 Supadata")
            continue
        if not transcript:
            log("⚠ 取字幕暂时失败（网络/限流），下次运行重试")
            continue
        tracker.set_status(vid, tracker.STATUS_TRANSCRIPTED,
                           title=video["title"], channel=video["channel"], url=video["url"])
        video["transcript"] = transcript

        # Step 4/4b: Write article + summary (cached on disk; AI only called when missing)
        cached = tracker.load_article(vid)
        article = cached.get("article") if cached else None
        summary = cached.get("summary") if cached else None

        if article:
            log("✓ 文章命中本地缓存，跳过 AI 写作")
        else:
            article = _timed(
                f"STEP 4 AI 写文章 video_id={vid}（单次≤120s，最多续写 3 次）",
                write_article, video)
            if not article:
                log("✗ 文章生成失败，下次运行重试")
                continue
            log("✓ 文章生成完成")

        if not summary:
            summary = _timed(
                f"STEP 4b AI 生成简介 video_id={vid}", summarize_article, article) or ""
            log("✓ 简介生成完成" if summary else "⚠ 简介生成失败，将用正文摘要兜底")
        else:
            log("✓ 简介命中本地缓存")

        tracker.save_article(vid, {"title": video["title"], "channel": video["channel"],
                                   "url": video["url"], "article": article, "summary": summary})
        tracker.set_status(vid, tracker.STATUS_ARTICLE_WRITTEN,
                           title=video["title"], channel=video["channel"], url=video["url"])
        ready.append({"video_id": vid, "title": video["title"], "channel": video["channel"],
                      "url": video["url"], "article": article, "summary": summary})

        # Pace requests to avoid tripping Supadata's per-minute rate limit on GitHub
        time.sleep(2)

    if not ready:
        log("没有可发送的文章")
        return

    success = _timed("STEP 5 发送邮件（渲染 PDF + SMTP 投递）", send_newsletter, ready)

    if success:
        tracker.mark_sent([v["video_id"] for v in ready])
        log(f"✓ 邮件已发送，{len(ready)} 个视频标记为 sent")
    else:
        log("⚠ 邮件发送失败，文章保持 article_written，下次重试投递")

    log("=" * 60)
    log(f"完成，总耗时 {time.time() - _RUN_START:.1f}s")
    log("=" * 60)


if __name__ == "__main__":
    run()

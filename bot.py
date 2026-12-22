#!/usr/bin/env python3
"""보건복지부·인구전략위원회 보도자료 텔레그램 알림 봇

새 보도자료가 올라오면 제목·담당부서·날짜·링크를 텔레그램으로 보냅니다.
파이썬 기본 기능만 사용하므로 별도 설치가 필요 없습니다.

환경변수
  TELEGRAM_BOT_TOKEN  BotFather에서 받은 봇 토큰
  TELEGRAM_CHAT_ID    알림을 받을 채팅 ID
  DRY_RUN=1           텔레그램으로 보내지 않고 화면에만 출력 (시험용)
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

STATE_FILE = "state.json"
KEEP = 300  # 기관별로 기억해 둘 글 번호 개수
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def clean(fragment):
    """HTML 조각에서 태그를 지우고 공백을 정리한다."""
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def fetch(url):
    """페이지를 받아온다. 일시적 오류에 대비해 세 번까지 시도한다."""
    last_error = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8", errors="replace")
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"접속 실패: {last_error}")


# ── 보건복지부 누리집 보도자료 게시판 ──────────────────────────────
MOHW_LIST = "https://www.mohw.go.kr/board.es?mid=a10503010100&bid=0027"
MOHW_VIEW = "https://www.mohw.go.kr/board.es?mid=a10503010100&bid=0027&act=view&list_no={}"


def parse_mohw(page):
    items = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        link = re.search(r'<a href="[^"]*list_no=(\d+)[^"]*"[^>]*>(.*?)</a>', row, re.S)
        if not link:
            continue
        title = re.sub(r'<span class="sr_only">.*?</span>', "", link.group(2), flags=re.S)
        dept = re.search(r'data-label="담당부서">(.*?)</td>', row, re.S)
        date = re.search(r'data-label="등록일">(.*?)</td>', row, re.S)
        items.append({
            "id": link.group(1),
            "title": clean(title),
            "dept": clean(dept.group(1)) if dept else "",
            "date": clean(date.group(1)) if date else "",
            "url": MOHW_VIEW.format(link.group(1)),
        })
    return items


# ── 정책브리핑(korea.kr) 인구전략위원회 보도자료 ────────────────────
KOREA_LIST = (
    "https://www.korea.kr/briefing/pressReleaseList.do?repCodeType="
    + urllib.parse.quote("정부부처")
    + "&repCode=E00030"
)
KOREA_VIEW = "https://www.korea.kr/briefing/pressReleaseView.do?newsId={}"


def parse_korea(page):
    items = []
    pattern = r'<li>\s*<a href="/briefing/pressReleaseView\.do\?newsId=(\d+)[^"]*">(.*?)</a>'
    for news_id, body in re.findall(pattern, page, re.S):
        title = re.search(r"<strong>(.*?)</strong>", body, re.S)
        if not title:
            continue
        source = re.search(r'<span class="source">(.*?)</span>\s*</span>', body, re.S)
        spans = re.findall(r"<span>(.*?)</span>", source.group(1), re.S) if source else []
        items.append({
            "id": news_id,
            "title": clean(title.group(1)),
            "dept": "",
            "date": clean(spans[0]) if spans else "",
            "url": KOREA_VIEW.format(news_id),
        })
    return items


# 다른 기관을 추가하려면 여기에 한 줄을 더하면 됩니다.
SOURCES = [
    {"key": "mohw", "name": "보건복지부", "url": MOHW_LIST, "parse": parse_mohw},
    {"key": "population", "name": "인구전략위원회", "url": KOREA_LIST, "parse": parse_korea},
]


def send(text):
    """텔레그램으로 메시지 한 건을 보낸다."""
    if DRY_RUN:
        print("─" * 40)
        print(text)
        return
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    data = urllib.parse.urlencode({
        "chat_id": os.environ["TELEGRAM_CHAT_ID"],
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    for attempt in range(3):
        try:
            request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
            with urllib.request.urlopen(request, timeout=30):
                time.sleep(1)  # 연속 발송 제한 예방
                return
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            if error.code == 429 and attempt < 2:
                time.sleep(10)
                continue
            # 주소에 토큰이 들어 있으므로 오류 내용만 출력한다.
            raise RuntimeError(f"텔레그램 발송 실패 ({error.code}): {detail}") from None
        except urllib.error.URLError as error:
            if attempt < 2:
                time.sleep(5)
                continue
            raise RuntimeError(f"텔레그램 접속 실패: {error.reason}") from None


def format_item(source_name, item):
    head = f"📢 <b>[{source_name}]</b>"
    if item["dept"]:
        head += f" {html.escape(item['dept'])}"
    lines = [head, f"<b>{html.escape(item['title'])}</b>"]
    if item["date"]:
        lines.append(item["date"])
    lines.append(item["url"])
    return "\n".join(lines)


def main():
    if not DRY_RUN:
        missing = [k for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") if not os.environ.get(k)]
        if missing:
            sys.exit("설정이 빠졌습니다: " + ", ".join(missing))

    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}

    failed = []
    first_run = []

    for source in SOURCES:
        try:
            items = source["parse"](fetch(source["url"]))
            if not items:
                raise RuntimeError("목록에서 글을 찾지 못했습니다 (누리집 구조 변경 가능성)")
        except Exception as error:  # noqa: BLE001
            print(f"[{source['name']}] 확인 실패: {error}")
            failed.append(source["name"])
            continue

        seen = state.get(source["key"])
        if seen is None:
            # 첫 실행: 지금 올라와 있는 글은 기억만 하고 보내지 않는다.
            state[source["key"]] = [item["id"] for item in reversed(items)]
            first_run.append((source["name"], items[0]))
            print(f"[{source['name']}] 첫 실행 - 기존 글 {len(items)}건 기록")
            continue

        new_items = [item for item in reversed(items) if item["id"] not in seen]
        print(f"[{source['name']}] 새 글 {len(new_items)}건")
        try:
            for item in new_items:  # 오래된 글부터 순서대로
                send(format_item(source["name"], item))
                seen.append(item["id"])
        except Exception as error:  # noqa: BLE001
            print(f"[{source['name']}] {error}")
            failed.append(source["name"])
        state[source["key"]] = seen[-KEEP:]

    if first_run:
        lines = ["✅ <b>보도자료 알림 봇 연결 완료</b>", "지금부터 새 보도자료가 올라오면 알려드립니다.", ""]
        for name, item in first_run:
            lines.append(f"· {name} 최신 글: {html.escape(item['title'])} ({item['date']})")
        try:
            send("\n".join(lines))
        except Exception as error:  # noqa: BLE001
            print(error)
            failed.append("연결 확인 메시지")

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)

    if failed:
        sys.exit("실패: " + ", ".join(failed))


if __name__ == "__main__":
    main()

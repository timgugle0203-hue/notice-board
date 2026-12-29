"""세 사이트의 새 글을 모아 docs/data.js 로 저장합니다.  실행: python collect.py"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from keywords import (FOOD_IGNORE, FOOD_KEYWORDS, KIND_WORDS, NOT_FOR_US, OPEN_TARGETS,
                      OPEN_TITLE, OTHER_FOCUS, PNU_CATEGORIES, PNU_IGNORE)

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
TODAY = NOW.date()
OUT = Path(__file__).parent / "docs" / "data.js"
CACHE = Path(__file__).parent / "cache.json"  # 이미 열어 본 글을 기억해 다시 열지 않습니다.
PREFIX = "window.NOTICES = "

PNU_PAGES = 8        # 부산대: 한 쪽에 20건 안팎
WEVITY_PAGES = 60      # 넉넉한 상한. 끝에 닿으면 알아서 멈춤
LINKAREER_PAGES = 100
PNU_KEEP_DAYS = 60

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; notice-board/1.0)"}


def fetch(url):
    """페이지를 하나 받아옵니다. 상대 서버에 부담을 주지 않게 매번 1초 쉽니다."""
    time.sleep(1)
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def pnu_category(title):
    text = title.lower()
    for w in PNU_IGNORE:
        text = text.replace(w.lower(), "")
    for name, words in PNU_CATEGORIES.items():
        if any(w.lower() in text for w in words):
            return name
    return "기타"


def food_hits(*texts):
    """어떤 식품 단어가 몇 번 나오는지 셉니다."""
    text = " ".join(t or "" for t in texts).lower()
    for w in FOOD_IGNORE:
        text = text.replace(w.lower(), "")
    hits = {}
    for w in FOOD_KEYWORDS:
        # ^로 시작하는 단어는 낱말의 맨 앞에 올 때만 셉니다. ("라면"은 되고 "혼자라면"은 안 됨)
        pattern = r"(?<![가-힣])" + re.escape(w[1:].lower()) if w[0] == "^" else re.escape(w.lower())
        if n := len(re.findall(pattern, text)):
            hits[w] = n
    return hits


def is_food(*texts):
    return bool(food_hits(*texts))


def food_first(text):
    """식품 단어가 있고, 관광·여행 같은 다른 초점보다 종류가 많은지 봅니다."""
    return len(food_hits(text)) > sum(w in text for w in OTHER_FOCUS)


def digest(body):
    """본문에서 판단에 쓸 부분만 남깁니다: 공모 주제 칸, 지원 자격 칸, 앞부분."""
    body = clean(body)
    def section(pattern, size):
        m = re.search(pattern + r"\s*[:\-]?\s*([^■●□▶○◆✅📌]{1,%d})" % size, body)
        return m[1].strip() if m else ""
    return {
        "theme": section(r"(?:공모|활동|참여|응모)?\s*주제", 150),
        "who": section(r"(?:(?:지원|참가|응모|참여|신청)\s*(?:자격|대상)|모집\s*대상)", 150),
        "body": body[:1500],
    }


def about_food(title, org, post):
    """식품이 주제인 글인지 판단합니다. post는 글을 열어 읽은 내용(없으면 None)입니다."""
    if is_food(title):
        return food_first(title)
    if any(w in title for w in OTHER_FOCUS):
        return False
    if is_food(org):
        return True
    if not post:
        return False
    if post["theme"]:
        return food_first(post["theme"])
    hits = food_hits(post["body"])
    enough = len(hits) >= 2 and sum(hits.values()) >= 4 or "요리/식품" in post.get("interests", [])
    return enough and food_first(post["body"][:400])


def for_students(title, post):
    """20대 대학생이 지원할 수 있는 글인지 판단합니다."""
    targets = " ".join(post["targets"]) if post else ""
    if targets and not any(w in targets for w in OPEN_TARGETS):
        return False
    if any(w in title for w in NOT_FOR_US) and not any(w in title for w in OPEN_TITLE):
        return False
    who = post["who"] if post else ""
    if any(w in who for w in OPEN_TITLE) or re.search("동의|제외|불가|우대", who):
        return True
    if re.search("초등학생|중학생|고등학생|중[1-3]|고[1-3]", who) and "대학" not in who + targets:
        return False
    low = re.search(r"(\d{2})\s*(?:세|대)\s*(?:이상|부터)", who)
    high = re.search(r"(\d{2})\s*세\s*(?:이하|미만|까지)", who)
    return not (low and int(low[1]) >= 30 or high and int(high[1]) <= 19)


def kind_of(text, default):
    """글의 종류(서포터즈, 봉사활동 ...)를 정합니다."""
    for name, words in KIND_WORDS.items():
        if any(w in text for w in words):
            return name
    return default


def open_new(items, cached, read):
    """처음 보는 글만 3개씩 열어 read 결과를 기억합니다. 못 연 글은 다음번에 다시 엽니다."""
    def one(it):
        try:
            return it["url"], read(fetch(it["url"]))
        except Exception as e:
            print(f"  글을 못 열었습니다: {it['url']} ({e})")
            return it["url"], None
    with ThreadPoolExecutor(3) as pool:
        found = dict(pool.map(one, [i for i in items if i["url"] not in cached]))
    known = {**cached, **{u: v for u, v in found.items() if v is not None}}
    return {i["url"]: known[i["url"]] for i in items if i["url"] in known}


# ── 부산대 ────────────────────────────────────────────────
PNU = "https://www.pusan.ac.kr/kor/CMS/Board/Board.do"


def parse_pnu(html):
    items = []
    for tr in BeautifulSoup(html, "html.parser").select("tr"):
        a = tr.select_one("td.subject a[href*=board_seq]")
        if not a:
            continue
        title = clean(a.get_text())
        # 목록의 긴 제목은 '...'으로 잘립니다. 첨부파일 아이콘 설명에는 전체 제목이 있습니다.
        icon = tr.select_one("img.isFileIcon")
        full = re.match(r"'(.*)'의 첨부파일$", clean(icon.get("alt")) if icon else "")
        if title.endswith("...") and full:
            title = full[1]
        seq = parse_qs(urlparse(a["href"]).query)["board_seq"][0]
        items.append({
            "source": "부산대",
            "title": title,
            "org": clean(tr.select_one("td.writer").get_text()),
            "date": clean(tr.select_one("td.date").get_text()),
            "url": f"{PNU}?mCode=MN095&mode=view&mgr_seq=3&board_seq={seq}",
            "pinned": "isnotice" in tr.get("class", []),
        })
    return items


def pnu_full_title(item):
    """그래도 잘려 있으면 글을 직접 열어 제목을 찾습니다."""
    stem = item["title"].removesuffix("...").strip()
    soup = BeautifulSoup(fetch(item["url"]), "html.parser")
    found = [clean(s) for s in soup.find_all(string=True) if clean(s).startswith(stem)]
    found = [s for s in found if not s.endswith("...") and len(s) < 200]
    return min(found, key=len) if found else item["title"]


def collect_pnu(old, cache):
    items = {}
    for page in range(1, PNU_PAGES + 1):
        rows = parse_pnu(fetch(f"{PNU}?mCode=MN095&mgr_seq=3&page={page}"))
        if not rows:
            break
        for it in rows:
            items.setdefault(it["url"], it)
    limit = str(TODAY - timedelta(days=PNU_KEEP_DAYS))
    kept = [i for i in items.values() if i["pinned"] or i["date"] >= limit]
    for it in kept:
        if it["title"].endswith("..."):
            before = old.get(it["url"], {}).get("title", "...")
            it["title"] = before if not before.endswith("...") else pnu_full_title(it)
        it["category"] = pnu_category(it["title"])
    return len(kept), kept


# ── 위비티 ────────────────────────────────────────────────
WEVITY = "https://www.wevity.com/"


def parse_wevity(html):
    items = []
    for li in BeautifulSoup(html, "html.parser").select("li"):
        a, organ, day = (li.select_one(s) for s in (".tit a[href*=ix]", ".organ", ".day"))
        if not (a and organ and day):
            continue
        for badge in a.select("span"):
            badge.decompose()
        ix = parse_qs(urlparse(urljoin(WEVITY, a["href"])).query)["ix"][0]
        d = re.search(r"D-(\d+)", day.get_text())
        if not d and not re.search(r"D-?day|오늘", day.get_text(), re.I):
            continue  # D+3 처럼 이미 마감된 글
        items.append({
            "source": "위비티",
            "title": clean(a.get_text()),
            "org": clean(organ.get_text()),
            "deadline": str(TODAY + timedelta(days=int(d[1]) if d else 0)),
            "url": f"{WEVITY}?c=find&s=1&gub=1&gbn=view&ix={ix}",
        })
    return items


def read_wevity(html):
    text = clean(BeautifulSoup(html, "html.parser").select_one(".contest-detail").get_text(" "))
    who = re.search(r"응모대상 (.*?) 주최/주관", text)
    body = text.split("상세내용", 1)[-1].split("본 정보의 사실", 1)[0]
    body = body.split("상세 내용을 확인하세요.", 1)[-1]
    return {"targets": who[1].split(", ") if who else [], **digest(body)}


def collect_wevity(old, cache):
    items = {}
    for page in range(1, WEVITY_PAGES + 1):
        rows = parse_wevity(fetch(f"{WEVITY}?c=find&s=1&gub=1&gp={page}"))
        if not rows:
            break
        for it in rows:
            items.setdefault(it["url"], it)
    posts = cache["위비티"] = open_new(items.values(), cache.get("위비티", {}), read_wevity)
    food = []
    for it in items.values():
        post = posts.get(it["url"])
        if about_food(it["title"], it["org"], post) and for_students(it["title"], post):
            food.append({**it, "category": kind_of(it["title"], "공모전")})
    return len(items), food


# ── 링커리어 ──────────────────────────────────────────────
def parse_linkareer(html):
    tag = BeautifulSoup(html, "html.parser").select_one("script#__NEXT_DATA__")
    state = json.loads(tag.string)["props"]["pageProps"]["__APOLLO_STATE__"]
    items = []
    for key, v in state.items():
        if not key.startswith("Activity:") or not v.get("title"):
            continue
        close = v.get("recruitCloseAt")
        items.append({
            "source": "링커리어",
            "title": clean(v["title"]),
            "org": clean(v.get("organizationName")),
            "deadline": str(datetime.fromtimestamp(close / 1000, KST).date()) if close else "",
            "url": f"https://linkareer.com/activity/{v['id']}",
            "type": v.get("activityTypeID"),
        })
    return items


def linkareer_list(address):
    items = {}
    for page in range(1, LINKAREER_PAGES + 1):
        before = len(items)
        for it in parse_linkareer(fetch(f"https://linkareer.com/list/{address}page={page}")):
            items.setdefault(it["url"], it)
        if len(items) == before:
            break
    return items


def read_linkareer(html):
    """글에 붙은 관심 분야, 종류, 대상과 본문을 읽습니다."""
    tag = BeautifulSoup(html, "html.parser").select_one("script#__NEXT_DATA__")
    state = json.loads(tag.string)["props"]["pageProps"]["__APOLLO_STATE__"]
    post = next(v for k, v in state.items() if k.startswith("Activity:") and v.get("interests") is not None)
    names = lambda key: [state[x["__ref"]]["name"] for x in post.get(key) or []]
    body = state.get((post.get("detailText") or {}).get("__ref"), {}).get("text") or ""
    return {"targets": names("targets"), "interests": names("interests"), "categories": names("categories"),
            "education": post.get("education"), **digest(BeautifulSoup(body, "html.parser").get_text(" "))}


# 링커리어 글 번호표: 1 대외활동, 3 공모전, 5 인턴·채용, 6 교육
LINKAREER_TYPES = {3: "공모전", 5: "인턴십", 6: "교육과정"}
EDUCATION = {"COLLEGE_GRADUATE_4_YEARS": "4년제 졸업 조건", "COLLEGE_GRADUATE_2_3_YEARS": "전문대 졸업 이상"}
OVERSEAS = "해외 인턴십·프로그램"
FOOD_ONLY = "?filterBy_interestIDs=14&filterType=INTEREST&orderBy_direction=DESC&orderBy_field=CREATED_AT&"


def collect_linkareer(old, cache):
    with ThreadPoolExecutor(3) as pool:
        tagged_c, tagged_a, contest, activity, intern = pool.map(linkareer_list, (
            "contest" + FOOD_ONLY, "activity" + FOOD_ONLY, "contest?", "activity?", "intern?"))
    everything = {**intern, **activity, **contest, **tagged_a, **tagged_c}
    tagged = {**tagged_a, **tagged_c}
    maybe = [i for u, i in everything.items() if u in tagged or is_food(i["title"], i["org"])]
    posts = cache["링커리어"] = open_new(maybe, cache.get("링커리어", {}), read_linkareer)
    food = []
    for it in maybe:
        post = posts.get(it["url"])
        if not (about_food(it["title"], it["org"], post) and for_students(it["title"], post)):
            continue
        kind = LINKAREER_TYPES.get(it.pop("type")) or kind_of(" ".join(post["categories"]) if post else "", "기타 활동")
        if kind == "인턴십" and any(w in it["title"] for w in KIND_WORDS[OVERSEAS]):
            kind = OVERSEAS
        need = EDUCATION.get(post["education"]) if post else None
        food.append({**it, "category": kind, **({"need": need} if need else {})})
    return len(everything), food


# ── 합치기 ────────────────────────────────────────────────
def load_old():
    if not OUT.exists():
        return {"items": [], "sources": {}}
    return json.loads(OUT.read_text("utf-8").removeprefix(PREFIX).rstrip().rstrip(";"))


def main():
    old = load_old()
    cache = json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {}
    result, sources = [], {}
    jobs = {"부산대": collect_pnu, "위비티": collect_wevity, "링커리어": collect_linkareer}
    prevs = {n: {i["url"]: i for i in old["items"] if i["source"] == n} for n in jobs}
    with ThreadPoolExecutor() as pool:  # 세 사이트를 동시에 읽습니다.
        running = {name: pool.submit(job, prevs[name], cache) for name, job in jobs.items()}
    for name in jobs:
        prev = prevs[name]
        last = old["sources"].get(name, {})
        try:
            read, got = running[name].result()
            if not read:
                raise ValueError("글을 하나도 못 찾았습니다. 사이트 구조가 바뀌었을 수 있습니다.")
            for it in got:
                # 첫 수집 때는 전부 새 글이 되어 버리므로 비워 둡니다.
                first = prev[it["url"]].get("firstSeen", "") if it["url"] in prev else str(TODAY)
                it["firstSeen"] = first if last.get("updated") else ""
            sources[name] = {"ok": True, "updated": NOW.isoformat(timespec="minutes"), "read": read}
            print(f"{name}: {read}건 확인, {len(got)}건 저장")
        except Exception as e:  # 한 사이트가 고장 나도 나머지는 계속합니다.
            got = list(prev.values())
            sources[name] = {**last, "ok": False}
            print(f"{name}: 실패 ({e}). 지난번 글 {len(got)}건을 유지합니다.")
        result += [i for i in got if not i.get("deadline") or i["deadline"] >= str(TODAY)]

    data = {"updated": NOW.isoformat(timespec="minutes"), "sources": sources, "items": result}
    OUT.write_text(PREFIX + json.dumps(data, ensure_ascii=False, indent=1) + ";\n", "utf-8")
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), "utf-8")
    if not any(s["ok"] for s in sources.values()):
        raise SystemExit("세 사이트 모두 수집에 실패했습니다.")


if __name__ == "__main__":
    main()

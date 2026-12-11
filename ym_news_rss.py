# -*- coding: utf-8 -*-
"""ym_news_rss - BookOasis 신문·RSS 플러그인 (YMPlayer의 신문 소스를 옮긴 것).

고른 언론사의 RSS와 직접 넣은 RSS·Atom 피드를 분류(종합·경제·방송·통신·인터넷·IT·과학·해외·영문)별로 모아 보여 준다.
  - [최신 뉴스]: 고른 언론사·직접 넣은 RSS를 모두 섞어 최신순
  - 분류 화면 위쪽 단추: [전체] · 언론사 · "언론사 · 분야"(분야 피드) · 직접 넣은 RSS
  - 작성 시간대: 최신순(전체) · 최근 1·3·6·24시간
  - 기사를 누르면 피드에 든 본문(HTML은 글자로)을 읽고, [원문]으로 기사 페이지를 연다
설정(언론사·분야·직접 넣는 RSS)은 관리자가 화면의 [설정]에서 고르고, 이 폴더의 ym_news_rss_settings.json에 저장한다.
직접 넣는 RSS는 한 줄에 "주소 | 분류 | 이름" - 분류가 정해진 분류면 그 안에, 없던 이름이면 그 이름의 분류를 새로 만든다.

화면(script.js)은 코어의 /api/media/context-menu/book/plugins/action 을 이 플러그인의 RPC로 쓴다
(run_context_menu_action: init · items · item · save_settings).
피드는 서버가 받아 메모리에 FEED_TTL 동안 둔다 (받기 실패하면 예전 것을 그대로, 오래된 것은 먼저 주고 뒤에서 새로 받기).
날짜가 없거나 잘못된(받은 시각보다 10분 넘게 미래) 기사는 받은 시각으로.
"""
import email.utils
import gzip
import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

try:
    from plugins.metadata.base import BaseMetadataProvider
except ImportError:  # (BookOasis 밖에서 테스트할 때)
    class BaseMetadataProvider(object):
        id = "base"

        def run_context_menu_action(self, db_type, action_id, context):
            return {"success": False}

try:
    from flask import session as _flask_session
except ImportError:  # pragma: no cover
    _flask_session = None

# ---------------------------------------------------------------------------
# 언론사·분류 (YMPlayer news.py와 같은 표)
# ---------------------------------------------------------------------------
FEED_TTL = 10 * 60
MAX_FEEDS = 200
MAX_ITEMS = 300            # 피드 하나에서 기억할 기사 수 (최신 것부터)
SUMMARY_MAX = 6000
LIST_SUMMARY = 220         # 목록에 보일 요약 글자 수

# 분야 피드 (분류 화면 단추에서 "언론사 · 분야"로 따로). 설정에서 고른 분야만 보인다 - "all"은 언론사의 기본 피드
CATEGORIES = [("all", "전체"), ("politics", "정치"), ("economy", "경제"), ("society", "사회"), ("world", "국제"),
              ("culture", "문화"), ("sports", "스포츠"), ("opinion", "오피니언")]
CAT_NAMES = dict(CATEGORIES)

# 언론사 분류 (라이브러리 하나씩, 이 순서로)
GROUPS = [("general", "종합"), ("econ", "경제"), ("broadcast", "방송"), ("online", "통신·인터넷"), ("it", "IT·과학"), ("intl", "해외·영문")]
GROUP_NAMES = dict(GROUPS)
# 예전 분류 이름 (직접 넣는 RSS에 적어 둔 것도 새 분류로)
GROUP_ALIASES = {"통신사": "online", "종합일간지": "general", "경제지": "econ", "방송사": "broadcast", "인터넷시사": "online",
                 "인터넷": "online", "통신": "online", "it": "it", "과학": "it", "해외": "intl", "영문": "intl"}


def _o(group, name, site, all_url, **cats):
    return {"group": group, "name": name, "site": site, "feeds": {"all": all_url, **cats}}


_CHOSUN = "https://www.chosun.com/arc/outboundfeeds/rss/category/{}/?outputType=xml"
_HANI = "https://www.hani.co.kr/rss/{}/"
_KHAN = "https://www.khan.co.kr/rss/rssdata/{}.xml"
_KMIB = "https://www.kmib.co.kr/rss/data/{}.xml"
_SEGYE = "https://www.segye.com/Articles/RSSList/{}.xml"
_DONGA = "https://rss.donga.com/{}.xml"

# 언론사가 공개한 RSS 주소. feeds["all"]이 기본 피드 (그 밖의 분야는 있는 곳만)
OUTLETS = {
    # 종합
    "yna": _o("general", "연합뉴스", "https://www.yna.co.kr/", "https://www.yna.co.kr/rss/news.xml"),
    "chosun": _o("general", "조선일보", "https://www.chosun.com/", "https://www.chosun.com/arc/outboundfeeds/rss/?outputType=xml",
                 politics=_CHOSUN.format("politics"), economy=_CHOSUN.format("economy"), society=_CHOSUN.format("national"),
                 world=_CHOSUN.format("international"), culture=_CHOSUN.format("culture-life"), sports=_CHOSUN.format("sports"),
                 opinion=_CHOSUN.format("opinion")),
    "donga": _o("general", "동아일보", "https://www.donga.com/", _DONGA.format("total"),
                politics=_DONGA.format("politics"), economy=_DONGA.format("economy"), society=_DONGA.format("national"),
                world=_DONGA.format("international"), culture=_DONGA.format("culture"), sports=_DONGA.format("sports"),
                opinion=_DONGA.format("editorials")),
    "hani": _o("general", "한겨레", "https://www.hani.co.kr/", "https://www.hani.co.kr/rss/",
               politics=_HANI.format("politics"), economy=_HANI.format("economy"), society=_HANI.format("society"),
               world=_HANI.format("international"), culture=_HANI.format("culture"), sports=_HANI.format("sports"),
               opinion=_HANI.format("opinion")),
    "khan": _o("general", "경향신문", "https://www.khan.co.kr/", _KHAN.format("total_news"),
               politics=_KHAN.format("politic_news"), economy=_KHAN.format("economy_news"), society=_KHAN.format("society_news"),
               world=_KHAN.format("kh_world"), culture=_KHAN.format("culture_news"), sports=_KHAN.format("kh_sports"),
               opinion=_KHAN.format("opinion_news")),
    "kmib": _o("general", "국민일보", "https://www.kmib.co.kr/", _KMIB.format("kmibRssAll"),
               politics=_KMIB.format("kmibPolRss"), economy=_KMIB.format("kmibEcoRss"), society=_KMIB.format("kmibSocRss"),
               world=_KMIB.format("kmibIntRss"), sports=_KMIB.format("kmibSpoRss")),
    "segye": _o("general", "세계일보", "https://www.segye.com/", _SEGYE.format("segye_recent"),
                politics=_SEGYE.format("segye_politic"), economy=_SEGYE.format("segye_economy"), society=_SEGYE.format("segye_society"),
                world=_SEGYE.format("segye_international"), culture=_SEGYE.format("segye_culture"), sports=_SEGYE.format("segye_sports")),
    # 경제
    "mk": _o("econ", "매일경제", "https://www.mk.co.kr/", "https://www.mk.co.kr/rss/40300001/"),
    "sedaily": _o("econ", "서울경제", "https://www.sedaily.com/", "https://www.sedaily.com/rss/newsall"),
    "mt": _o("econ", "머니투데이", "https://www.mt.co.kr/", "http://rss.mt.co.kr/mt_news.xml"),
    "edaily": _o("econ", "이데일리", "https://www.edaily.co.kr/", "http://rss.edaily.co.kr/edaily_news.xml"),
    "fnnews": _o("econ", "파이낸셜뉴스", "https://www.fnnews.com/", "https://www.fnnews.com/rss/r20/fn_realnews_all.xml"),
    "asiae": _o("econ", "아시아경제", "https://www.asiae.co.kr/", "https://view.asiae.co.kr/rss/all.htm"),
    "herald": _o("econ", "헤럴드경제", "https://biz.heraldcorp.com/", "https://biz.heraldcorp.com/rss/google/newsAll"),
    "chosunbiz": _o("econ", "조선비즈", "https://biz.chosun.com/", "https://biz.chosun.com/arc/outboundfeeds/rss/?outputType=xml"),
    # 방송
    "sbs": _o("broadcast", "SBS 뉴스 (속보)", "https://news.sbs.co.kr/", "https://news.sbs.co.kr/news/newsflashRssFeed.do?plink=RSSREADER"),
    "jtbc": _o("broadcast", "JTBC 뉴스 (속보)", "https://news.jtbc.co.kr/", "https://fs.jtbc.co.kr/RSS/newsflash.xml"),
    "tvchosun": _o("broadcast", "TV조선", "https://news.tvchosun.com/", "https://news.tvchosun.com/site/data/rss/rss.xml"),
    "yonhaptv": _o("broadcast", "연합뉴스TV", "https://www.yonhapnewstv.co.kr/", "https://www.yonhapnewstv.co.kr/browse/feed/"),
    # 통신·인터넷
    "newsis": _o("online", "뉴시스 (속보)", "https://www.newsis.com/", "https://www.newsis.com/RSS/sokbo.xml"),
    "nocut": _o("online", "노컷뉴스", "https://www.nocutnews.co.kr/", "https://rss.nocutnews.co.kr/news/news.xml"),
    "ohmynews": _o("online", "오마이뉴스", "https://www.ohmynews.com/", "http://rss.ohmynews.com/rss/ohmynews.xml"),
    "pressian": _o("online", "프레시안", "https://www.pressian.com/", "https://www.pressian.com/api/v3/site/rss/news"),
    "sisain": _o("online", "시사IN", "https://www.sisain.co.kr/", "https://www.sisain.co.kr/rss/allArticle.xml"),
    "sisajournal": _o("online", "시사저널", "https://www.sisajournal.com/", "https://www.sisajournal.com/rss/allArticle.xml"),
    "mediatoday": _o("online", "미디어오늘", "https://www.mediatoday.co.kr/", "http://www.mediatoday.co.kr/rss/allArticle.xml"),
    # IT·과학
    "etnews": _o("it", "전자신문 (주요 기사)", "https://www.etnews.com/", "https://rss.etnews.com/Section901.xml"),
    "zdnet": _o("it", "지디넷코리아", "https://zdnet.co.kr/", "https://feeds.feedburner.com/zdkorea"),
    "bloter": _o("it", "블로터", "https://www.bloter.net/", "https://cdn.bloter.net/rss/gns_allArticle.xml"),
    "inews24": _o("it", "아이뉴스24", "https://www.inews24.com/", "https://www.inews24.com/rss/news_all.xml"),
    "itdonga": _o("it", "IT동아", "https://it.donga.com/", "https://it.donga.com/feeds/rss/"),
    "byline": _o("it", "바이라인네트워크", "https://byline.network/", "https://byline.network/feed/"),
    "boannews": _o("it", "보안뉴스", "https://www.boannews.com/", "https://www.boannews.com/media/news_rss.xml"),
    "techm": _o("it", "테크M", "https://www.techm.kr/", "https://www.techm.kr/rss/allArticle.xml"),
    # 해외·영문
    "bbc_ko": _o("intl", "BBC 코리아", "https://www.bbc.com/korean", "https://feeds.bbci.co.uk/korean/rss.xml"),
    "bbc_world": _o("intl", "BBC News World", "https://www.bbc.com/news/world", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    "nyt_world": _o("intl", "New York Times World", "https://www.nytimes.com/section/world", "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"),
    "guardian": _o("intl", "The Guardian World", "https://www.theguardian.com/world", "https://www.theguardian.com/world/rss"),
    "aljazeera": _o("intl", "Al Jazeera", "https://www.aljazeera.com/", "https://www.aljazeera.com/xml/rss/all.xml"),
    "npr": _o("intl", "NPR News", "https://www.npr.org/", "https://feeds.npr.org/1001/rss.xml"),
    "koreaherald": _o("intl", "The Korea Herald", "https://www.koreaherald.com/", "https://www.koreaherald.com/rss/newsAll"),
    "koreatimes": _o("intl", "The Korea Times", "https://www.koreatimes.co.kr/", "https://feed.koreatimes.co.kr/k/allnews.xml"),
    "yna_en": _o("intl", "Yonhap News (English)", "https://en.yna.co.kr/", "https://en.yna.co.kr/RSS/news.xml"),
}
# 처음 넣을 때 고른 언론사 (나머지는 설정에서 켠다 - 한꺼번에 40곳을 받지 않게)
DEFAULT_OUTLETS = ["yna", "chosun", "donga", "hani", "khan", "kmib", "segye", "mk", "sbs"]


def feed_id(url):
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:10]


def _split_line(line):
    """"주소 | 분류 | 이름" (분류·이름은 선택). 칸이 둘이면 "주소 | 이름" (분류 없음 -> 기타)"""
    parts = [x.strip() for x in line.split("|")]
    if len(parts) >= 3:
        return {"url": parts[0], "group": parts[1], "title": " | ".join(parts[2:])}
    return {"url": parts[0], "title": parts[1] if len(parts) > 1 else ""}


def clean_feeds(value):
    """직접 넣는 RSS 목록. [{"url", "group", "title"}] 또는 "주소 | 분류 | 이름" 줄들. http(s)만, 같은 주소는 하나만"""
    if isinstance(value, str):
        value = [_split_line(line) for line in value.splitlines() if line.strip()]
    out, seen = [], set()
    for f in value if isinstance(value, list) else []:
        if isinstance(f, str):
            f = {"url": f}
        if not isinstance(f, dict):
            continue
        url = str(f.get("url") or "").strip()
        if not re.match(r"^https?://\S+$", url) or len(url) > 1000:
            continue
        fid = feed_id(url)
        if fid in seen:
            continue
        seen.add(fid)
        item = {"id": fid, "url": url, "title": " ".join(str(f.get("title") or "").split())[:100]}
        group = " ".join(str(f.get("group") or "").split())[:40]
        if group:
            item["group"] = group
        out.append(item)
    return out[:MAX_FEEDS]


def _norm(name):
    return re.sub(r"[\s·・.,/_-]+", "", str(name or "")).lower()


def resolve_group(name):
    """직접 넣은 RSS의 분류 이름 -> (분류 id, 이름). 정해진 분류와 같으면(띄어쓰기·가운뎃점·오타 한 글자 정도는 봐줌) 그 분류,
    아니면 그 이름으로 새 분류 ("c-..." id). 비어 있으면 "기타" """
    import difflib
    name = " ".join(str(name or "").split()) or "기타"
    key = _norm(name)
    for gid, gname in GROUPS:
        if key in (_norm(gname), gid):
            return gid, gname
    if key in GROUP_ALIASES:
        return GROUP_ALIASES[key], GROUP_NAMES[GROUP_ALIASES[key]]
    names = {_norm(gname): (gid, gname) for gid, gname in GROUPS}
    names.update({k: (v, GROUP_NAMES[v]) for k, v in GROUP_ALIASES.items() if len(k) >= 3})
    close = difflib.get_close_matches(key, list(names), n=1, cutoff=0.8)
    if close:
        return names[close[0]]
    return "c-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], name


def group_libs(src):
    """신문 소스의 분류 라이브러리: [{"id": "g-분류"|"c-새 분류", "title", "cats": [[단추 값, 이름]...], "feeds": {단추 값: (이름, 주소)}, "mix"}]
    단추: "@all"(그 분류를 섞어), 언론사 id, "언론사 id:분야"(설정에서 고른 분야 피드만), "f-피드 id"(직접 넣은 RSS).
    직접 넣은 RSS는 적은 분류에 들어가고, 정해진 분류가 아니면 그 이름의 분류를 뒤에 새로 만든다."""
    chosen = [o for o in src.get("outlets") or [] if o in OUTLETS]
    cats = set(src.get("cats") or [c for c, _ in CATEGORIES])
    groups = {gid: {"title": gname, "buttons": [], "feeds": {}, "mix": []} for gid, gname in GROUPS}
    order = [gid for gid, _ in GROUPS]
    for oid in chosen:
        o, g = OUTLETS[oid], groups[OUTLETS[oid]["group"]]
        g["buttons"].append([oid, o["name"]])
        g["feeds"][oid] = (o["name"], o["feeds"]["all"])
        g["mix"].append(oid)
        for c, cname in CATEGORIES[1:]:
            if c in o["feeds"] and c in cats:
                g["buttons"].append([f"{oid}:{c}", f"{o['name']} · {cname}"])
                g["feeds"][f"{oid}:{c}"] = (o["name"], o["feeds"][c])
    for f in src.get("feeds") or []:
        gid, gname = resolve_group(f.get("group"))
        if gid not in groups:
            groups[gid] = {"title": gname, "buttons": [], "feeds": {}, "mix": []}
            order.append(gid)
        g, key, name = groups[gid], f"f-{f['id']}", f.get("title") or re.sub(r"^https?://(www\.)?", "", f["url"]).split("/")[0]
        g["buttons"].append([key, name])
        g["feeds"][key] = (name, f["url"])
        g["mix"].append(key)
    out = []
    for gid in order:
        g = groups[gid]
        if not g["mix"]:
            continue
        buttons = [["@all", "전체"]] + g["buttons"]
        out.append({"id": gid if gid.startswith("c-") else f"g-{gid}", "title": g["title"],
                    "cats": buttons if len(buttons) > 2 else [], "feeds": g["feeds"], "mix": g["mix"]})
    return out


# ---------------------------------------------------------------------------
# 피드 읽기 (RSS 2.0 · RSS 1.0(RDF) · Atom)
# ---------------------------------------------------------------------------
NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "media": "http://search.yahoo.com/mrss/",
    "atom": "http://www.w3.org/2005/Atom",
    "googleplay": "http://www.google.com/schemas/play-podcasts/1.0",
}
# 피드마다 네임스페이스 주소를 조금씩 다르게 적는다 (대소문자·https·끝의 /) -> 읽기 전에 위 주소로 맞춘다
_NS_FIX = [(re.compile(rb"""(["'])\s*https?://www\.itunes\.com/dtds/podcast-1\.0\.dtd/?\s*(["'])""", re.I), NS["itunes"]),
           (re.compile(rb"""(["'])\s*https?://purl\.org/rss/1\.0/modules/content/?\s*(["'])""", re.I), NS["content"]),
           (re.compile(rb"""(["'])\s*https?://search\.yahoo\.com/mrss/?\s*(["'])""", re.I), NS["media"]),
           (re.compile(rb"""(["'])\s*https?://www\.google\.com/schemas/play-podcasts/1\.0/?\s*(["'])""", re.I), NS["googleplay"])]


def parse_date(value):
    """pubDate (RFC 822) -> 유닉스 시각 (모르면 0)"""
    value = str(value or "").strip()
    if not value:
        return 0
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return 0
    if d is None:
        return 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def _parse_xml(data):
    """네임스페이스 주소를 맞추고, 선언 없이 쓴 접두어(itunes: 등)는 선언을 넣어서 읽는다"""
    for rx, uri in _NS_FIX:
        data = rx.sub(lambda m: m.group(1) + uri.encode() + m.group(2), data)
    for _ in range(len(NS) + 1):
        try:
            return ET.fromstring(data)
        except ET.ParseError as e:
            m = re.search(r"unbound prefix", str(e))
            missing = [p for p in NS if (f"<{p}:".encode() in data or f"</{p}:".encode() in data)
                       and f"xmlns:{p}=".encode() not in data]
            if not m or not missing:
                raise ValueError(f"RSS 형식이 아닙니다 ({e})") from None
            decl = f' xmlns:{missing[0]}="{NS[missing[0]]}"'.encode()
            data = re.sub(rb"<(rss|feed)\b", lambda x: x.group(0) + decl, data, count=1)
    raise ValueError("RSS 형식이 아닙니다")


_IMG_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.I)


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el, name):
    """네임스페이스와 상관없이 이름이 name인 첫 자식"""
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _ctext(el, name):
    c = _child(el, name)
    return "".join(c.itertext()).strip() if c is not None else ""


def to_text(value, limit=SUMMARY_MAX):
    """HTML -> 문단 글자 (문단 사이 빈 줄)"""
    value = str(value or "")
    for _ in range(2):   # 태그를 &lt;img ..&gt; 처럼 한 번 더 감싸 보내는 피드 (국민일보 등) -> 먼저 풀고 태그로 지운다
        if re.search(r"&(amp;)?lt;\s*/?[a-zA-Z]", value):
            value = html.unescape(value)
    value = re.sub(r"(?is)<(script|style|figcaption)\b.*?</\1>", " ", value)
    value = re.sub(r"(?i)<br\s*/?>", "\n", value)
    value = re.sub(r"(?i)</p>|</div>|</li>|</h\d>|</blockquote>", "\n\n", value)
    value = re.sub(r"(?s)<[^>]+>", "", value)
    value = html.unescape(html.unescape(value)).replace("\xa0", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    lines = [line.strip() for line in value.split("\n")]
    value = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return value[:limit]


def parse_iso(value):
    """Atom 날짜 (2026-12-11T08:08:00+09:00) -> 유닉스 시각 (모르면 0)"""
    value = str(value or "").strip()
    if not value:
        return 0
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone(timedelta(hours=9)))   # 시간대 없으면 한국 시각
    return int(d.timestamp())


def _date(value):
    return parse_date(value) or parse_iso(value)


def _abs_http(url):
    url = html.unescape(str(url or "").strip())
    if url.startswith("//"):
        url = "https:" + url
    return url[:1000] if re.match(r"^https?://\S+$", url) else ""


def _item_image(el, body):
    for c in el.iter():
        name = _local(c.tag)
        if name in ("content", "thumbnail") and c.tag.startswith("{" + NS["media"]):
            if name == "thumbnail" or (c.get("medium") or "image") == "image" or re.match(r"image/", c.get("type") or ""):
                url = _abs_http(c.get("url"))
                if url:
                    return url
        if name == "enclosure" and re.match(r"image/", c.get("type") or "") and _abs_http(c.get("url")):
            return _abs_http(c.get("url"))
        if name == "link" and c.get("rel") == "enclosure" and re.match(r"image/", c.get("type") or ""):
            url = _abs_http(c.get("href"))
            if url:
                return url
    m = _IMG_RE.search(html.unescape(body or ""))
    return _abs_http(m.group(1)) if m else ""


FUTURE_SLACK = 10 * 60     # 받은 시각보다 이만큼 넘게 미래인 날짜는 잘못된 것으로 본다


def parse_feed(data, now=None, known=None):
    """피드 bytes -> {"title", "link", "items": [{"id", "title", "link", "date", "author", "image", "summary", "guessed"}]} (최신 것부터)
    날짜가 없거나 읽을 수 없거나 받은 시각(now)보다 미래면 받은 시각으로 (guessed). known: 예전에 받은 피드의 {기사 id: 날짜} -
    이미 본 기사는 그때 정한 시각을 그대로 (다시 받을 때마다 맨 위로 올라오지 않게)"""
    now = int(now or time.time())
    known = known or {}
    root = _parse_xml(data)
    kind = _local(root.tag)
    if kind == "feed":                       # Atom
        ch, entries = root, [e for e in root if _local(e.tag) == "entry"]
    else:
        ch = _child(root, "channel")
        if ch is None:
            if kind == "html" or b"<html" in data[:2000].lower():
                raise ValueError("RSS 대신 웹 페이지(HTML)가 왔습니다. RSS·Atom 주소를 넣어 주세요.")
            raise ValueError("RSS 형식이 아닙니다 (<channel> 없음)")
        entries = [e for e in (ch if kind == "rss" else root) if _local(e.tag) == "item"]   # (RSS 1.0은 item이 channel 밖에)

    def link_of(el):
        if kind == "feed":
            alt = [c for c in el if _local(c.tag) == "link" and (c.get("rel") or "alternate") == "alternate"]
            return _abs_http(alt[0].get("href")) if alt else ""
        return _abs_http(_ctext(el, "link"))

    feed = {"title": to_text(_ctext(ch, "title"), 200), "link": link_of(ch), "items": []}
    seen = set()
    for it in entries:
        title = to_text(_ctext(it, "title"), 300)
        link = link_of(it)
        guid = _ctext(it, "guid") or _ctext(it, "id") or link or title
        if not guid or not (title or link):
            continue
        iid = hashlib.sha1(guid.encode("utf-8")).hexdigest()[:12]
        if iid in seen:
            continue
        seen.add(iid)
        encoded = it.find("content:encoded", NS)
        body = (encoded.text if encoded is not None else "") or _ctext(it, "content") or _ctext(it, "description") or _ctext(it, "summary")
        date = _date(_ctext(it, "pubDate") or _ctext(it, "published") or _ctext(it, "updated") or _ctext(it, "date"))
        guessed = not date or date > now + FUTURE_SLACK
        if guessed:
            date = known.get(iid) or now
        author = _ctext(it, "creator") or _ctext(it, "author")
        if kind == "feed":
            a = _child(it, "author")
            author = _ctext(a, "name") if a is not None else author
        feed["items"].append({
            "id": iid, "title": title or "제목 없음", "link": link, "date": date,
            "author": to_text(author, 100), "image": _item_image(it, body), "summary": to_text(body), "guessed": guessed,
        })
    feed["items"].sort(key=lambda x: x["date"], reverse=True)
    feed["items"] = feed["items"][:MAX_ITEMS]
    return feed


def public_item(it, origin="", full=False, src=""):
    out = {"id": it["id"], "title": it["title"], "link": it["link"], "date": it["date"], "author": it["author"],
           "image": it["image"], "origin": origin, "src": src}
    s = it.get("summary") or ""
    out["summary"] = s if full else (s if len(s) <= LIST_SUMMARY else s[:LIST_SUMMARY].rstrip() + "..")
    return out


def clean_settings(raw):
    """설정 저장 때: 언론사·분야·직접 넣는 RSS"""
    raw = raw if isinstance(raw, dict) else {}
    feeds = clean_feeds(raw.get("feeds"))
    outlets = raw.get("outlets")
    outlets = list(DEFAULT_OUTLETS) if outlets is None else [o for o in OUTLETS if o in {str(x) for x in outlets if isinstance(x, str)}]
    cats = raw.get("cats")
    cats = [c for c, _ in CATEGORIES] if cats is None else ["all"] + [c for c, _ in CATEGORIES[1:] if c in {str(x) for x in cats if isinstance(x, str)}]
    if not outlets and not feeds:
        raise ValueError("언론사를 하나 이상 고르거나 RSS 주소를 넣어 주세요.")
    return {"outlets": outlets, "cats": cats, "feeds": feeds, "logos": clean_logos(raw.get("logos"))}


LOGO_KEY = re.compile(r"^(?:[a-z0-9_]{1,40}|f-[0-9a-f]{10})$")
LOGO_DATA = re.compile(r"^data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")
LOGO_DATA_MAX = 400 * 1024        # 사용자가 올린 그림 하나 (data: 주소 글자 수)
LOGO_TOTAL_MAX = 8 * 1024 * 1024


def clean_logo_value(value):
    """사용자가 넣은 로고 자리 그림: http(s) 주소 또는 data:image/(png|jpeg|gif|webp) - 아니면 """""
    value = str(value or "").strip()
    if re.match(r"^https?://\S+$", value) and len(value) <= 1000:
        return value
    if len(value) <= LOGO_DATA_MAX and LOGO_DATA.match(value):
        return value
    return ""


def clean_logos(value):
    """{"언론사 id" | "f-피드 id": 그림} - 빈 것·이상한 것은 뺀다"""
    out, total = {}, 0
    for k, v in (value.items() if isinstance(value, dict) else []):
        k, v = str(k), clean_logo_value(v)
        if not v or not LOGO_KEY.match(k):
            continue
        total += len(v)
        if total > LOGO_TOTAL_MAX:
            break
        out[k] = v
    return out


def feeds_text(feeds):
    """[{"url", "group", "title"}] -> "주소 | 분류 | 이름" 줄들 (설정 화면의 글상자)"""
    lines = []
    for f in feeds or []:
        if f.get("group"):
            lines.append(" | ".join([f["url"], f["group"], f.get("title") or ""]).rstrip(" |"))
        elif f.get("title"):
            lines.append(f"{f['url']} | {f['title']}")
        else:
            lines.append(f["url"])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 피드 받기 + 메모리 캐시
# ---------------------------------------------------------------------------
FEED_MAX_BYTES = 15 * 1024 * 1024
FETCH_TIMEOUT = 25
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")
FEED_UA = "ym_news_rss/1.0 (BookOasis RSS plugin)"
_TRY_AGAIN = {401, 403, 404, 406, 410, 429, 451, 500, 502, 503}

_HTTP_MSG = {401: "로그인이 필요한 피드입니다", 403: "피드 서버가 거절했습니다 (403)", 404: "피드 주소가 없습니다 (404)",
             410: "없어진 피드입니다 (410)", 429: "너무 자주 물어서 피드 서버가 막았습니다 (429)"}


class FeedHTTPError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(_HTTP_MSG.get(status) or (f"피드 서버 오류 (HTTP {status})" if status else "피드를 받을 수 없습니다"))


def _decode_body(data, encoding):
    encoding = (encoding or "").lower()
    if encoding == "gzip" or data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    if encoding == "deflate":
        try:
            return zlib.decompress(data)
        except zlib.error:
            return zlib.decompress(data, -zlib.MAX_WBITS)
    return data


class _Redirect(urllib.request.HTTPRedirectHandler):
    """308(영구 이동)도 따라간다 (파이썬 3.11 전의 urllib는 308을 오류로 본다 - 한겨레 등)"""

    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_302(req, fp, code, msg, headers)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code == 308:
            code = 307
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_Redirect)


def http_get(url):
    """피드 bytes. 브라우저 UA로 물어 거절(403·404 등)되면 피드 UA로, http 주소면 https로도 한 번 더."""
    tries = [(url, {"User-Agent": DEFAULT_UA, "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.5"}),
             (url, {"User-Agent": FEED_UA, "Accept": "*/*"})]
    if url.startswith("http://"):
        tries.append(("https://" + url[7:], {"User-Agent": FEED_UA, "Accept": "*/*"}))
    first = None
    for i, (target, headers) in enumerate(tries):
        req = urllib.request.Request(target, headers={**headers, "Accept-Encoding": "gzip, deflate"})
        try:
            with _opener.open(req, timeout=FETCH_TIMEOUT) as resp:
                buf = bytearray()
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > FEED_MAX_BYTES:
                        raise ValueError("피드가 너무 큽니다 (15MB 넘음)")
                return _decode_body(bytes(buf), resp.headers.get("Content-Encoding"))
        except urllib.error.HTTPError as e:
            first = first or e.code
            if e.code in _TRY_AGAIN and i + 1 < len(tries):
                continue
            raise FeedHTTPError(first) from None
        except (urllib.error.URLError, OSError) as e:
            if i + 1 < len(tries) and first:
                continue
            if first:
                raise FeedHTTPError(first) from None
            reason = getattr(e, "reason", e)
            raise ValueError(f"피드 서버에 닿지 않습니다 ({reason})") from None
    raise FeedHTTPError(first or 0)


def fetch_raw(url, timeout=10, max_bytes=2 * 1024 * 1024, accept="*/*"):
    """(bytes, 마지막 주소, Content-Type) - 로고·홈페이지용 (한 번만 묻는다)"""
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA, "Accept": accept, "Accept-Encoding": "gzip, deflate"})
    with _opener.open(req, timeout=timeout) as resp:
        buf = bytearray()
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError("너무 큽니다")
        return (_decode_body(bytes(buf), resp.headers.get("Content-Encoding")), resp.geturl() or url,
                (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower())


def sniff_image(data):
    """그림 bytes -> MIME (모르는 형식이면 "")"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00"):
        return "image/x-icon"
    head = data[:600].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return ""


_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_META_RE = re.compile(r"<meta\b[^>]*>", re.I)


def _attr(tag, name):
    m = re.search(r"\b" + name + r"""\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", tag, re.I)
    return html.unescape(next(g for g in m.groups() if g is not None)).strip() if m else ""


def icon_candidates(page, base):
    """홈페이지 HTML -> 로고로 쓸 그림 주소들 (좋은 것부터): apple-touch-icon · 큰 icon · /favicon.ico · og:image"""
    found = []
    for tag in _LINK_RE.findall(page):
        rel = _attr(tag, "rel").lower().split()
        href = _attr(tag, "href")
        if not href or "mask-icon" in rel or not ({"icon", "apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel)):
            continue
        sizes = [int(x) for x in re.findall(r"(\d+)x\d+", _attr(tag, "sizes"))]
        size = max(sizes) if sizes else (180 if any(r.startswith("apple-touch-icon") for r in rel) else 16)
        if href.lower().endswith(".svg") or _attr(tag, "type").lower() == "image/svg+xml":
            size = max(size, 150)
        found.append((min(size, 512), urllib.parse.urljoin(base, href)))
    found.sort(key=lambda x: -x[0])
    out = [u for _, u in found]
    out.append(urllib.parse.urljoin(base, "/favicon.ico"))
    for tag in _META_RE.findall(page):
        if _attr(tag, "property").lower() in ("og:image", "og:logo") or _attr(tag, "itemprop").lower() == "logo":
            if _attr(tag, "content"):
                out.append(urllib.parse.urljoin(base, _attr(tag, "content")))
    seen, res = set(), []
    for u in out:
        if re.match(r"^https?://", u) and u not in seen:
            seen.add(u)
            res.append(u)
    return res[:6]


def find_logo(site, fetch=None):
    """홈페이지 주소 -> 로고 data: 주소 (못 찾으면 "")"""
    import base64
    fetch = fetch or fetch_raw
    try:
        page, final, _ctype = fetch(site, accept="text/html,application/xhtml+xml,*/*;q=0.8")
        cands = icon_candidates(page[:600000].decode("utf-8", "replace"), final)
    except Exception:  # 홈페이지가 안 열려도 /favicon.ico는 해 본다
        cands = [urllib.parse.urljoin(site, "/favicon.ico")]
    for url in cands:
        try:
            data, _final, ctype = fetch(url, max_bytes=300 * 1024)
        except Exception:
            continue
        mime = sniff_image(data) or (ctype if ctype.startswith("image/") and ctype != "image/svg+xml" else "")
        if mime and len(data) >= 64:
            return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    return ""


class LogoStore(object):
    """로고 key -> 받아 둔 로고 (플러그인 폴더의 JSON 파일에 둔다). 못 찾은 것은 하루 뒤에, 찾은 것은 30일 뒤에 다시."""
    OK_TTL = 30 * 86400
    FAIL_TTL = 86400

    def __init__(self, finder=None):
        self.finder = finder or find_logo
        self.lock = threading.Lock()
        self.data = None
        self.path = None

    def _load(self, path):
        if self.data is None or self.path != path:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.data = json.load(f)
            except (OSError, ValueError):
                self.data = {}
            self.path = path

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)

    def get_many(self, path, sites, pool):
        """{key: 홈페이지} -> {key: data 주소 또는 ""}"""
        now = time.time()
        with self.lock:
            self._load(path)
            out, todo = {}, {}
            for k, site in sites.items():
                hit = self.data.get(k)
                fresh = hit and hit.get("site") == site and now - hit.get("at", 0) < (self.OK_TTL if hit.get("data") else self.FAIL_TTL)
                if fresh:
                    out[k] = hit["data"]
                else:
                    todo[k] = site
        if todo:
            futures = {k: pool.submit(self.finder, site) for k, site in todo.items()}
            got = {}
            for k, fut in futures.items():
                try:
                    got[k] = fut.result(timeout=40) or ""
                except Exception:  # (시간이 넘거나 오류)
                    got[k] = ""
            with self.lock:
                self._load(path)
                for k, v in got.items():
                    self.data[k] = {"data": v, "site": todo[k], "at": now}
                    out[k] = v
                try:
                    self._save()
                except OSError:
                    pass
        return out


class FeedCache(object):
    """주소 -> {"at", "feed", "error"}. FEED_TTL 동안 그대로, 오래된 것은 먼저 주고 뒤에서 새로 받는다.
    받기 실패하면 예전 것을 그대로 두고 2분 뒤에 다시."""

    def __init__(self, getter=None, workers=8):
        self.getter = getter or http_get
        self.data = {}
        self.locks = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ym_news_rss")
        self.refreshing = set()

    def _lock_of(self, url):
        with self.lock:
            return self.locks.setdefault(url, threading.Lock())

    def fetch(self, url):
        with self._lock_of(url):
            hit = self.data.get(url)
            if hit and time.time() - hit["at"] < FEED_TTL:   # (기다리는 동안 누가 받았다)
                return hit
            old = (hit or {}).get("feed")
            try:
                data = self.getter(url)
                seen = {it["id"]: it["date"] for it in (old or {}).get("items") or [] if it.get("guessed")}
                hit = {"at": time.time(), "feed": parse_feed(data, None, seen), "error": ""}
            except Exception as e:  # 네트워크·형식 오류 종류가 많아서 넓게
                msg = str(e) if isinstance(e, (ValueError, FeedHTTPError)) else f"받기 실패 ({type(e).__name__})"
                hit = {"at": time.time() - FEED_TTL + 120, "feed": old, "error": msg}
            with self.lock:
                if len(self.data) > 400:
                    for k in sorted(self.data, key=lambda k: self.data[k]["at"])[:100]:
                        self.data.pop(k, None)
                self.data[url] = hit
            return hit

    def _refresh(self, url):
        try:
            self.fetch(url)
        finally:
            with self.lock:
                self.refreshing.discard(url)

    def get(self, url):
        hit = self.data.get(url)
        if hit and time.time() - hit["at"] < FEED_TTL:
            return hit
        if hit and hit.get("feed"):   # 오래된 것은 바로 주고 뒤에서 새로
            with self.lock:
                busy = url in self.refreshing
                self.refreshing.add(url)
            if not busy:
                self.pool.submit(self._refresh, url)
            return hit
        return self.fetch(url)

    def get_many(self, urls):
        urls = list(urls)
        if len(urls) <= 1:
            return [self.get(u) for u in urls]
        return [f.result() for f in [self.pool.submit(self.get, u) for u in urls]]


# ---------------------------------------------------------------------------
# 라이브러리 (최신 뉴스 + 분류)
# ---------------------------------------------------------------------------
def logo_key(button):
    """단추 값 -> 로고 key ("언론사 id:분야" -> 언론사 id, "f-피드 id"는 그대로)"""
    return button.split(":", 1)[0]


def build_libs(settings):
    """[{"id", "title", "cats", "targets": {단추: [(이름, 주소, 로고 key)...]}}] - 맨 앞은 "@latest"(모든 분류를 섞어)"""
    out = []
    for g in group_libs(settings):
        targets = {k: [(v[0], v[1], logo_key(k))] for k, v in g["feeds"].items()}
        targets["@all"] = [targets[oid][0] for oid in g["mix"]]
        out.append({"id": g["id"], "title": g["title"], "cats": g["cats"], "targets": targets})
    latest = {"id": "@latest", "title": "최신 뉴스", "cats": [], "targets": {"@all": [t for x in out for t in x["targets"]["@all"]]}}
    return [latest] + out


# ---------------------------------------------------------------------------
# BookOasis 플러그인
# ---------------------------------------------------------------------------
_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = "ym_news_rss_settings.json"
LOGO_FILE = "ym_news_rss_logos.json"


class YmNewsRssProvider(BaseMetadataProvider):
    """신문·RSS 리더 (카테고리 탭 풀페이지). 화면은 run_context_menu_action을 RPC로 쓴다."""

    id = "ym_news_rss"
    name = "신문 · RSS"
    is_searchable = False
    config_schema = []
    category_tab = {
        "title": "신문 · RSS",
        "icon": "fa-solid fa-newspaper",
        "order": 70,
        "sessions": "all",
    }
    update_manifest = {
        "enabled": True,
        "provider": "github-raw",
        "raw_base_url": "https://raw.githubusercontent.com/yume-script/ym_news_rss/main",
        "files": ["ym_news_rss.py", "__init__.py", "VERSION", "index.html", "style.css", "script.js"],
        "version_file": "VERSION",
        "version_key": "plugin version",
    }

    cache = FeedCache()
    logos = LogoStore()
    _settings_lock = threading.Lock()
    settings_dir = _PLUGIN_DIR

    # BaseMetadataProvider 필수 계약 - 검색형 메타데이터 제공자가 아니다
    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "신문 · RSS 플러그인은 메타데이터 적용을 지원하지 않습니다."

    # ── 설정 (플러그인 폴더의 JSON 파일) ─────────────────────────────
    def _settings_path(self):
        return os.path.join(self.settings_dir, SETTINGS_FILE)

    def load_settings(self):
        try:
            with open(self._settings_path(), "r", encoding="utf-8") as f:
                raw = json.load(f)
            return clean_settings(raw)
        except (OSError, ValueError):
            return clean_settings({})

    def save_settings(self, raw):
        settings = clean_settings(raw)
        path = self._settings_path()
        with self._settings_lock:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(settings, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        return settings

    @staticmethod
    def is_admin():
        try:
            return bool(_flask_session is not None and _flask_session.get("role") == "admin")
        except RuntimeError:   # (요청 밖)
            return False

    # ── 기사 ─────────────────────────────────────────────────────────
    def _rows(self, settings, lib_id, cat):
        libs = build_libs(settings)
        lib = next((x for x in libs if x["id"] == lib_id), None)
        if lib is None:
            raise ValueError("이 분류를 찾을 수 없습니다 (설정에서 뺐을 수 있습니다).")
        targets = lib["targets"].get(cat) or lib["targets"]["@all"]
        got = self.cache.get_many(t[1] for t in targets)
        rows, errors, seen = [], [], set()
        for (name, _url, lkey), e in zip(targets, got):
            if e.get("error"):
                errors.append(f"{name}: {e['error']}")
            for it in (e.get("feed") or {}).get("items") or []:
                key = it["link"] or it["id"]
                if key in seen:
                    continue
                seen.add(key)
                rows.append((it, name, lkey))
        rows.sort(key=lambda r: r[0]["date"], reverse=True)
        return rows, errors

    def run_context_menu_action(self, db_type, action_id, context):
        context = context if isinstance(context, dict) else {}
        try:
            if action_id == "init":
                return self._init()
            if action_id == "items":
                return self._items(context)
            if action_id == "item":
                return self._item(context)
            if action_id == "logos":
                return self._logos(context)
            if action_id == "save_settings":
                if not self.is_admin():
                    return {"success": False, "error": "관리자만 설정을 바꿀 수 있습니다."}
                self.save_settings({"outlets": context.get("outlets"), "cats": context.get("cats"), "feeds": context.get("feeds") or "",
                                    "logos": context.get("logos") or {}})
                return self._init()
        except ValueError as e:
            return {"success": False, "error": str(e)}
        return {"success": False, "error": f"알 수 없는 동작입니다: {action_id}"}

    def _init(self):
        settings = self.load_settings()
        out = {"success": True, "libs": [{"id": x["id"], "title": x["title"], "cats": x["cats"]} for x in build_libs(settings)],
               "is_admin": self.is_admin()}
        if out["is_admin"]:
            out["settings"] = {"outlets": settings["outlets"], "cats": settings["cats"], "feeds": feeds_text(settings["feeds"]),
                               "logos": settings["logos"]}
            out["sources"] = self._sources(settings)
            out["catalog"] = {"categories": CATEGORIES, "groups": GROUPS, "defaults": DEFAULT_OUTLETS,
                              "outlets": [{"id": k, "name": o["name"], "group": o["group"], "site": o.get("site", ""), "cats": list(o["feeds"])}
                                          for k, o in OUTLETS.items()]}
        return out

    def _sources(self, settings, all_outlets=True):
        """로고를 둘 수 있는 곳 [{"key", "name", "site"}] - 언론사 전부(설정 화면에서 고르기 전에도) + 직접 넣은 RSS"""
        out = [{"key": k, "name": o["name"], "site": o["site"]} for k, o in OUTLETS.items()
               if all_outlets or k in settings["outlets"]]
        for f in settings["feeds"]:
            hit = self.cache.data.get(f["url"]) or {}
            link = ((hit.get("feed") or {}).get("link")) or ""
            site = link or re.sub(r"^(https?://[^/]+).*$", r"\1/", f["url"])
            out.append({"key": f"f-{f['id']}", "name": f.get("title") or re.sub(r"^https?://(www\.)?", "", f["url"]).split("/")[0], "site": site})
        return out

    def _logos(self, q):
        """{"keys": [로고 key...]} -> {"logos": {key: {"src", "custom"}}} - 설정에서 넣은 그림이 먼저, 없으면 홈페이지의 로고"""
        settings = self.load_settings()
        keys = [str(k) for k in (q.get("keys") or []) if isinstance(k, str) and LOGO_KEY.match(k)][:80]
        custom = settings["logos"]
        sources = {s["key"]: s["site"] for s in self._sources(settings)}
        out = {k: {"src": custom[k], "custom": True} for k in keys if k in custom}
        need = {k: sources[k] for k in keys if k not in out and k in sources}
        if need:
            got = self.logos.get_many(os.path.join(self.settings_dir, LOGO_FILE), need, self.cache.pool)
            out.update({k: {"src": v, "custom": False} for k, v in got.items()})
        return {"success": True, "logos": out}

    def _items(self, q):
        try:
            start, size = max(0, int(q.get("start") or 0)), min(200, max(1, int(q.get("size") or 60)))
            hours = max(0.0, min(24 * 30.0, float(q.get("hours") or 0)))
        except (TypeError, ValueError):
            raise ValueError("start·size·hours는 숫자입니다.")
        rows, errors = self._rows(self.load_settings(), str(q.get("lib") or "@latest"), str(q.get("cat") or "@all"))
        if hours:   # 작성 시간대: 최근 N시간 안의 기사만
            since = time.time() - hours * 3600
            rows = [r for r in rows if r[0]["date"] >= since]
        return {"success": True, "total": len(rows), "errors": errors,
                "items": [public_item(it, name, src=lkey) for it, name, lkey in rows[start:start + size]]}

    def _item(self, q):
        rows, _errors = self._rows(self.load_settings(), str(q.get("lib") or "@latest"), str(q.get("cat") or "@all"))
        i = next((n for n, r in enumerate(rows) if r[0]["id"] == q.get("id")), -1)
        if i < 0:
            raise ValueError("기사를 찾을 수 없습니다 (피드에서 내려갔을 수 있습니다).")
        side = lambda r: {"id": r[0]["id"], "title": r[0]["title"]}  # noqa: E731
        return {"success": True, "item": public_item(rows[i][0], rows[i][1], full=True, src=rows[i][2]),
                "newer": side(rows[i - 1]) if i > 0 else None,
                "older": side(rows[i + 1]) if i + 1 < len(rows) else None}

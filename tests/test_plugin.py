# -*- coding: utf-8 -*-
"""BookOasis 밖에서 돌리는 테스트 (plugins.metadata.base·flask 없이)."""
import importlib.util
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("ym_news_rss_mod", os.path.join(ROOT, "ym_news_rss.py"))
m = importlib.util.module_from_spec(spec)
sys.modules["ym_news_rss_mod"] = m
spec.loader.exec_module(m)

NOW = int(time.time())


def rss(items, title="테스트 신문"):
    body = "".join(
        f"<item><title>{t}</title><link>https://ex.com/{i}</link><guid>{i}</guid>"
        f"<pubDate>{d}</pubDate><description><![CDATA[<p>첫 문단 {t}</p><p>둘째 문단</p><img src='https://ex.com/{i}.jpg'>]]></description></item>"
        for i, t, d in items)
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>{title}</title>{body}</channel></rss>'.encode()


def rfc(ts):
    import email.utils
    return email.utils.formatdate(ts)


ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>blog</title>
<entry><title>atom post</title><link href="https://blog.ex/1"/><id>tag:1</id><updated>2026-12-11T08:00:00+09:00</updated>
<summary>hello</summary></entry></feed>"""


def test_parse_feed_rss_and_atom():
    f = m.parse_feed(rss([("a", "옛 기사", rfc(NOW - 7200)), ("b", "새 기사", rfc(NOW - 60))]), NOW)
    assert [x["title"] for x in f["items"]] == ["새 기사", "옛 기사"]
    it = f["items"][0]
    assert it["image"] == "https://ex.com/b.jpg"
    assert it["summary"].startswith("첫 문단 새 기사\n\n둘째 문단")
    a = m.parse_feed(ATOM, NOW)
    assert a["items"][0]["link"] == "https://blog.ex/1" and a["items"][0]["date"] > 0


def test_future_and_missing_dates_use_fetch_time():
    f = m.parse_feed(rss([("a", "미래", rfc(NOW + 86400)), ("b", "없음", "")]), NOW)
    assert all(x["date"] == NOW and x["guessed"] for x in f["items"])
    known = {f["items"][0]["id"]: NOW - 500}
    g = m.parse_feed(rss([("a", "미래", rfc(NOW + 86400))]), NOW + 1000, known)
    assert g["items"][0]["date"] == NOW - 500


def test_html_is_rejected():
    with pytest.raises(ValueError):
        m.parse_feed(b"<html><body>no</body></html>", NOW)


def test_settings_and_groups():
    s = m.clean_settings({})
    assert s["outlets"] == m.DEFAULT_OUTLETS and s["cats"][0] == "all"
    s = m.clean_settings({"outlets": ["yna", "nope"], "cats": ["politics"],
                          "feeds": "https://a.ex/rss | IT 과학 | 블로그\nhttps://b.ex/rss | 내 모음 | 비\nftp://x | y\nhttps://a.ex/rss"})
    assert s["outlets"] == ["yna"] and s["cats"] == ["all", "politics"]
    assert [f["url"] for f in s["feeds"]] == ["https://a.ex/rss", "https://b.ex/rss"]
    libs = m.build_libs(s)
    ids = [x["id"] for x in libs]
    assert ids[0] == "@latest" and "g-general" in ids and "g-it" in ids and any(i.startswith("c-") for i in ids)
    assert len(libs[0]["targets"]["@all"]) == 3
    with pytest.raises(ValueError):
        m.clean_settings({"outlets": [], "feeds": ""})
    assert "https://a.ex/rss | IT 과학 | 블로그" in m.feeds_text(s["feeds"])


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    feeds = {
        "https://a.ex/rss": rss([("a1", "A 하나", rfc(NOW - 100)), ("a2", "A 둘", rfc(NOW - 5 * 3600))], "A"),
        "https://b.ex/rss": rss([("b1", "B 하나", rfc(NOW - 50))], "B"),
        "https://bad.ex/rss": None,
    }
    calls = []

    def getter(url):
        calls.append(url)
        if feeds.get(url) is None:
            raise m.FeedHTTPError(404)
        return feeds[url]

    p = m.YmNewsRssProvider()
    monkeypatch.setattr(p, "cache", m.FeedCache(getter))
    monkeypatch.setattr(p, "settings_dir", str(tmp_path))
    with open(tmp_path / m.SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump({"outlets": [], "feeds": "https://a.ex/rss | IT·과학 | A\nhttps://b.ex/rss | IT·과학 | B\nhttps://bad.ex/rss | 기타 | 나쁨"}, f)
    p.calls = calls
    return p


def test_contract(plugin):
    assert plugin.id == "ym_news_rss"
    assert plugin.search("general", "x") == []
    ok, _msg = plugin.apply("general", 1, {})
    assert ok is False
    assert plugin.category_tab["title"] and plugin.update_manifest["raw_base_url"].endswith("/ym_news_rss/main")


def test_actions(plugin):
    init = plugin.run_context_menu_action("general", "init", {})
    assert init["success"] and not init["is_admin"] and "settings" not in init
    assert [x["id"] for x in init["libs"]][:2] == ["@latest", "g-it"]
    r = plugin.run_context_menu_action("general", "items", {"lib": "@latest"})
    assert [x["title"] for x in r["items"]] == ["B 하나", "A 하나", "A 둘"]
    assert r["errors"] == ["나쁨: 피드 주소가 없습니다 (404)"]
    assert len(r["items"][0]["summary"]) <= m.LIST_SUMMARY + 2
    r = plugin.run_context_menu_action("general", "items", {"lib": "@latest", "hours": 1})
    assert r["total"] == 2
    r = plugin.run_context_menu_action("general", "items", {"lib": "g-it", "cat": r["items"][0] and init["libs"][1]["cats"][1][0]})
    assert all(x["origin"] == "A" for x in r["items"])
    one = plugin.run_context_menu_action("general", "item", {"lib": "@latest", "id": r["items"][0]["id"]})
    assert one["success"] and one["newer"]["title"] == "B 하나" and one["older"]["title"] == "A 둘"
    assert "둘째 문단" in one["item"]["summary"]
    bad = plugin.run_context_menu_action("general", "item", {"lib": "@latest", "id": "nope"})
    assert bad["success"] is False
    assert plugin.run_context_menu_action("general", "nope", {})["success"] is False
    assert plugin.run_context_menu_action("general", "items", {"lib": "g-zzz"})["success"] is False


def test_cache_keeps_feed_and_refreshes(plugin):
    plugin.run_context_menu_action("general", "items", {"lib": "@latest"})
    n = len(plugin.calls)
    plugin.run_context_menu_action("general", "items", {"lib": "@latest"})
    assert len(plugin.calls) == n          # TTL 안에서는 다시 받지 않는다
    for hit in plugin.cache.data.values():
        hit["at"] -= m.FEED_TTL + 1
    r = plugin.run_context_menu_action("general", "items", {"lib": "@latest"})
    assert r["total"] == 3                 # 오래된 것은 바로 주고
    plugin.cache.pool.shutdown(wait=True)
    assert len(plugin.calls) > n           # 뒤에서 새로 받았다


def test_save_settings_admin_only(plugin, monkeypatch):
    r = plugin.run_context_menu_action("general", "save_settings", {"outlets": ["yna"]})
    assert r["success"] is False
    monkeypatch.setattr(m.YmNewsRssProvider, "is_admin", staticmethod(lambda: True))
    init = plugin.run_context_menu_action("general", "init", {})
    assert init["catalog"]["outlets"] and "https://a.ex/rss" in init["settings"]["feeds"]
    r = plugin.run_context_menu_action("general", "save_settings", {"outlets": ["yna"], "cats": [], "feeds": ""})
    assert r["success"] and [x["id"] for x in r["libs"]] == ["@latest", "g-general"]
    assert plugin.load_settings()["outlets"] == ["yna"]
    r = plugin.run_context_menu_action("general", "save_settings", {"outlets": [], "feeds": ""})
    assert r["success"] is False


def test_http_get_retries(monkeypatch):
    import urllib.error
    seen = []

    class Resp(object):
        headers = {}

        def __init__(self, data):
            self.data = [data, b""]

        def read(self, n):
            return self.data.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=0):
        seen.append((req.full_url, req.get_header("User-agent")))
        if len(seen) == 1:
            raise urllib.error.HTTPError(req.full_url, 403, "no", {}, None)
        return Resp(b"ok")

    monkeypatch.setattr(m._opener, "open", fake)
    assert m.http_get("http://x.ex/rss") == b"ok"
    assert seen[1][1] == m.FEED_UA


def test_escaped_html_summary():
    body = "&lt;center&gt; &lt;img src=&quot;https://ex.com/p.jpg&quot;&gt; &lt;/center&gt;&lt;br&gt;본문 첫 줄 &amp;lt;인용&amp;gt;"
    feed = (f'<rss version="2.0"><channel><title>k</title><item><title>t</title><link>https://ex.com/1</link>'
            f'<description>{body}</description></item></channel></rss>').encode()
    it = m.parse_feed(feed, NOW)["items"][0]
    assert it["summary"] == "본문 첫 줄 <인용>"
    assert it["image"] == "https://ex.com/p.jpg"
    assert m.to_text("a &lt; b") == "a < b"


def test_follows_308():
    import threading
    from http.server import HTTPServer, BaseHTTPRequestHandler

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/old":
                self.send_response(308)
                self.send_header("Location", "/new")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"moved ok")

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert m.http_get(f"http://127.0.0.1:{srv.server_port}/old") == b"moved ok"
    finally:
        srv.shutdown()


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


def test_clean_logos():
    good = "data:image/png;base64,iVBORw0KGgo="
    out = m.clean_logos({"yna": "https://ex.com/a.png", "f-0123456789": good, "bad key": "https://x/y.png",
                         "chosun": "javascript:alert(1)", "hani": "data:image/svg+xml;base64,AAAA", "khan": ""})
    assert out == {"yna": "https://ex.com/a.png", "f-0123456789": good}
    assert m.clean_settings({"logos": {"yna": "https://ex.com/a.png"}})["logos"] == {"yna": "https://ex.com/a.png"}


def test_icon_candidates_and_find_logo():
    page = ('<html><head><link rel="icon" href="/fav16.png" sizes="16x16">'
            '<link rel="apple-touch-icon" href="//cdn.ex/touch.png">'
            '<link rel="mask-icon" href="/mask.svg"><meta property="og:image" content="/og.jpg"></head></html>')
    c = m.icon_candidates(page, "https://news.ex/main/")
    assert c == ["https://cdn.ex/touch.png", "https://news.ex/fav16.png", "https://news.ex/favicon.ico", "https://news.ex/og.jpg"]

    def fetch(url, **kw):
        if url == "https://news.ex/":
            return page.encode(), "https://news.ex/main/", "text/html"
        if url == "https://news.ex/fav16.png":
            return PNG, url, "image/png"
        raise ValueError("404")

    assert m.find_logo("https://news.ex/", fetch).startswith("data:image/png;base64,")

    def nothing(url, **kw):
        if url.endswith("/"):
            return b"<html></html>", url, "text/html"
        return b"<html>not image</html>", url, "text/html"

    assert m.find_logo("https://news.ex/", nothing) == ""


def test_logos_action(plugin, monkeypatch):
    found = []

    def finder(site):
        found.append(site)
        return "data:image/png;base64,AAAA" if "a.ex" in site else ""

    monkeypatch.setattr(plugin, "logos", m.LogoStore(finder))
    items = plugin.run_context_menu_action("general", "items", {"lib": "@latest"})["items"]
    srcs = {it["origin"]: it["src"] for it in items}
    assert srcs["A"].startswith("f-") and srcs["A"] != srcs["B"]
    keys = [srcs["A"], srcs["B"], "nope_key", "../x"]
    r = plugin.run_context_menu_action("general", "logos", {"keys": keys})
    assert r["logos"][srcs["A"]] == {"src": "data:image/png;base64,AAAA", "custom": False}
    assert r["logos"][srcs["B"]] == {"src": "", "custom": False}
    assert "nope_key" not in r["logos"]
    assert sorted(found) == ["https://a.ex/", "https://b.ex/"]
    n = len(found)
    plugin.run_context_menu_action("general", "logos", {"keys": keys})
    assert len(found) == n                       # 파일에 받아 둔 것을 쓴다
    assert os.path.exists(os.path.join(plugin.settings_dir, m.LOGO_FILE))
    # 설정에서 넣은 그림이 먼저
    monkeypatch.setattr(m.YmNewsRssProvider, "is_admin", staticmethod(lambda: True))
    init = plugin.run_context_menu_action("general", "init", {})
    assert any(x["key"] == "yna" for x in init["sources"]) and any(x["key"] == srcs["B"] for x in init["sources"])
    feeds = init["settings"]["feeds"]
    r = plugin.run_context_menu_action("general", "save_settings", {"outlets": [], "feeds": feeds,
                                                                       "logos": {srcs["B"]: "https://img.ex/b.png"}})
    assert r["success"] and r["settings"]["logos"] == {srcs["B"]: "https://img.ex/b.png"}
    r = plugin.run_context_menu_action("general", "logos", {"keys": [srcs["B"]]})
    assert r["logos"][srcs["B"]] == {"src": "https://img.ex/b.png", "custom": True}

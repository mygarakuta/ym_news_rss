# ym_news_rss — BookOasis 신문 · RSS 플러그인

YMPlayer의 **신문 · RSS** 소스를 BookOasis 카테고리 탭 플러그인으로 옮긴 것입니다.
고른 언론사의 RSS와 직접 넣은 RSS·Atom 피드를 분류별로 모아 보여 줍니다.

## 설치

이 저장소의 파일을 BookOasis의 `plugins/metadata/ym_news_rss/` 폴더에 넣고 BookOasis를 다시 시작합니다.

```
plugins/metadata/ym_news_rss/
  __init__.py
  ym_news_rss.py
  VERSION
  index.html
  style.css
  script.js
```

사이드바에 **신문 · RSS** 탭이 생깁니다 (모든 세션). 외부 패키지는 필요 없습니다 (표준 라이브러리만).
`update_manifest`가 이 저장소의 `main`을 가리키므로, 저장소가 공개되어 있으면 플러그인 업데이트로 새 버전을 받을 수 있습니다.

## 기능

- **최신 뉴스**: 고른 언론사·직접 넣은 RSS를 모두 섞어 최신순
- **분류**: 종합 · 경제 · 방송 · 통신·인터넷 · IT·과학 · 해외·영문 (+ 직접 넣은 RSS의 새 분류)
  - 분류 안의 단추: [전체] · 언론사 · "언론사 · 분야"(분야 피드) · 직접 넣은 RSS
- **작성 시간대**: 최신순(전체) · 최근 1·3·6·24시간
- 기사를 누르면 피드에 든 본문을 목록 자리에서 읽고, 최신/지난 기사로 넘기거나 **원문 보기**로 기사 페이지를 엽니다
- 날짜가 없거나 잘못된(받은 시각보다 10분 넘게 미래) 기사는 받은 시각으로 둡니다 (다시 받아도 맨 위로 올라오지 않게 처음 시각을 기억)
- 그림은 코어의 외부 이미지 캐시(`BookOasisPlugin.getCachedImageUrl`)를 거쳐 보여 줍니다

## 설정 (관리자)

관리자에게만 보이는 **설정** 단추에서:

- **언론사**: 43곳 중에서 고르기 (처음에는 연합뉴스·조선·동아·한겨레·경향·국민·세계·매경·SBS)
- **분야 피드**: 정치·경제·사회·국제·문화·스포츠·오피니언 — 분야 피드가 있는 언론사마다 단추가 생깁니다
- **직접 넣는 RSS**: 한 줄에 `주소 | 분류 | 이름` (분류·이름은 선택)
  - 분류가 정해진 분류(띄어쓰기·가운뎃점·오타 한 글자 정도는 봐줌)면 그 안에, 없던 이름이면 그 이름의 분류를 새로 만듭니다
  - 분류가 없으면 "기타"

설정은 플러그인 폴더의 `ym_news_rss_settings.json`에 저장됩니다 (BookOasis 전체 공통).

## 동작

- 화면(`script.js`)은 코어의 `POST /api/media/context-menu/book/plugins/action`을 이 플러그인의 RPC로 씁니다
  (`run_context_menu_action`: `init` · `items` · `item` · `save_settings`). `save_settings`는 관리자만.
- 피드는 서버가 받아 메모리에 10분 동안 둡니다. 오래된 것은 먼저 보여 주고 뒤에서 새로 받으며,
  받기에 실패하면 예전 것을 그대로 두고 2분 뒤에 다시 시도합니다.
- 받기: 브라우저 UA → 거절되면 피드 UA → http 주소면 https로도 한 번 더 (25초, 15MB까지).
- RSS 2.0 · RSS 1.0(RDF) · Atom을 읽습니다. 본문의 HTML은 글자로 바꿔 보여 줍니다 (태그를 그대로 넣지 않음).

## 테스트

```
pip install pytest
pytest -q tests
```

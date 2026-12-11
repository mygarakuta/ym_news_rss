// ym_news_rss - 신문 · RSS (BookOasis 카테고리 탭 풀페이지)
// 코어가 new Function('pluginId', 'container', 이 글) 로 실행한다.
(function (pluginIdArg, containerArg) {
  'use strict';
  const PLUGIN_ID = (typeof pluginIdArg === 'string' && pluginIdArg) || 'ym_news_rss';
  const root = (containerArg && containerArg.querySelector && containerArg.querySelector('.ynr-wrap'))
    || document.querySelector('.ynr-wrap');
  if (!root) return;
  const $ = (sel) => root.querySelector(sel);
  const PAGE = 40;

  const el = {
    libs: $('.ynr-libs'), cats: $('.ynr-cats'), hours: $('.ynr-hours'), reload: $('.ynr-reload'),
    openSettings: $('.ynr-open-settings'), listView: $('.ynr-list-view'), status: $('.ynr-status'),
    errors: $('.ynr-errors'), list: $('.ynr-list'), more: $('.ynr-more'),
    reader: $('.ynr-reader'), back: $('.ynr-back'), newer: $('.ynr-newer'), older: $('.ynr-older'),
    rTitle: $('.ynr-r-title'), rMeta: $('.ynr-r-meta'), rImage: $('.ynr-r-image'), rBody: $('.ynr-r-body'), rLink: $('.ynr-r-link'),
    settings: $('.ynr-settings'), outlets: $('.ynr-outlets'), logoRows: $('.ynr-logo-rows'), setCats: $('.ynr-set-cats'), feeds: $('.ynr-feeds'),
    defaults: $('.ynr-defaults'), cancel: $('.ynr-cancel'), save: $('.ynr-save'), setMsg: $('.ynr-set-msg'),
  };

  const state = { libs: [], lib: '@latest', cat: '@all', hours: 0, view: 'grid', logos: {}, logoWait: new Set(), logoEdits: {}, items: [], total: 0, seq: 0, init: null, alive: true };
  try {
    state.lib = localStorage.getItem('ynr.lib') || '@latest';
    state.cat = localStorage.getItem('ynr.cat') || '@all';
    state.hours = Number(localStorage.getItem('ynr.hours') || 0) || 0;
    state.view = localStorage.getItem('ynr.view') === 'list' ? 'list' : 'grid';
  } catch (e) { /* (저장소를 못 쓰는 브라우저) */ }
  el.hours.value = String(state.hours);
  const viewBtns = Array.from(root.querySelectorAll('.ynr-view'));

  // 보기 방식: 액자형(grid) · 리스트형(list)
  function applyView() {
    el.list.classList.toggle('ynr-grid', state.view === 'grid');
    viewBtns.forEach((b) => {
      const on = b.dataset.view === state.view;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  viewBtns.forEach((b) => b.addEventListener('click', () => {
    state.view = b.dataset.view === 'list' ? 'list' : 'grid';
    save('ynr.view', state.view);
    applyView();
  }));

  function dbType() {
    return document.documentElement.getAttribute('data-library-type') || 'general';
  }

  async function call(actionId, context) {
    const res = await fetch('/api/media/context-menu/book/plugins/action', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ plugin_id: PLUGIN_ID, action_id: actionId, type: dbType(), context: context || {} }),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* (JSON이 아님) */ }
    if (!data || !data.success) throw new Error((data && (data.error || data.message)) || ('HTTP ' + res.status));
    return data;
  }

  function toast(msg) {
    if (typeof window.showToast === 'function') window.showToast(msg);
  }

  function node(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function ago(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return '방금';
    if (s < 3600) return Math.floor(s / 60) + '분 전';
    if (s < 86400) return Math.floor(s / 3600) + '시간 전';
    if (s < 86400 * 7) return Math.floor(s / 86400) + '일 전';
    const d = new Date(ts * 1000);
    return d.getFullYear() + '. ' + (d.getMonth() + 1) + '. ' + d.getDate() + '.';
  }

  function fullDate(ts) {
    const d = new Date(ts * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  // 바깥 그림은 코어의 이미지 캐시를 거쳐서 (없으면 그대로)
  function imageSrc(url) {
    if (!url) return '';
    try {
      const api = window.BookOasisPlugin;
      if (api && typeof api.getCachedImageUrl === 'function') return api.getCachedImageUrl(url) || url;
    } catch (e) { /* 그대로 */ }
    return url;
  }

  function setImage(img, url, onFail) {
    const src = imageSrc(url);
    if (!src) { img.hidden = true; return; }
    img.hidden = false;
    img.referrerPolicy = 'no-referrer';
    img.onerror = () => {
      if (src !== url && img.src !== url) { img.src = url; return; }
      img.hidden = true;
      if (onFail) onFail();
    };
    img.src = src;
  }

  function save(key, value) {
    try { localStorage.setItem(key, String(value)); } catch (e) { /* 무시 */ }
  }

  // ── 분류·단추 ──────────────────────────────────────────────────────
  function currentLib() {
    return state.libs.find((x) => x.id === state.lib) || state.libs[0];
  }

  function renderChips() {
    el.libs.replaceChildren();
    state.libs.forEach((lib) => {
      const b = node('button', 'ynr-chip' + (lib.id === state.lib ? ' active' : ''), lib.title);
      b.type = 'button';
      b.addEventListener('click', () => {
        if (state.lib === lib.id) return;
        state.lib = lib.id; state.cat = '@all';
        save('ynr.lib', state.lib); save('ynr.cat', state.cat);
        renderChips(); showList(); loadItems(true);
      });
      el.libs.appendChild(b);
    });
    const lib = currentLib();
    el.cats.replaceChildren();
    const cats = (lib && lib.cats) || [];
    el.cats.hidden = !cats.length;
    if (cats.length && !cats.some((c) => c[0] === state.cat)) state.cat = '@all';
    cats.forEach(([value, label]) => {
      const b = node('button', 'ynr-chip' + (value === state.cat ? ' active' : ''), label);
      b.type = 'button';
      b.addEventListener('click', () => {
        if (state.cat === value) return;
        state.cat = value; save('ynr.cat', value);
        renderChips(); showList(); loadItems(true);
      });
      el.cats.appendChild(b);
    });
  }

  // ── 그림 없는 기사: 언론사 로고 (설정에서 넣은 그림이 먼저) ─────────────
  function placeholder(it) {
    const ph = node('div', 'ynr-item-ph');
    ph.dataset.src = it.src || '';
    ph.dataset.name = it.origin || '뉴스';
    fillPh(ph);
    return ph;
  }

  function fillPh(ph) {
    const logo = state.logos[ph.dataset.src];
    ph.replaceChildren();
    ph.classList.toggle('ynr-ph-custom', !!(logo && logo.src && logo.custom));
    if (logo && logo.src) {
      const img = node('img', logo.custom ? 'ynr-ph-cover' : 'ynr-ph-logo');
      img.alt = '';
      setImage(img, logo.src, () => { img.remove(); ph.classList.remove('ynr-ph-custom'); });
      ph.appendChild(img);
      if (logo.custom) return;
    }
    ph.appendChild(node('span', 'ynr-ph-name', ph.dataset.name));
  }

  async function requestLogos(keys) {
    const need = Array.from(new Set(keys)).filter((k) => k && !(k in state.logos) && !state.logoWait.has(k));
    if (!need.length) return;
    need.forEach((k) => state.logoWait.add(k));
    try {
      const data = await call('logos', { keys: need });
      Object.assign(state.logos, data.logos || {});
    } catch (e) {
      /* 로고는 없어도 된다 */
    } finally {
      need.forEach((k) => { state.logoWait.delete(k); if (!(k in state.logos)) state.logos[k] = { src: '' }; });
    }
    if (!state.alive) return;
    root.querySelectorAll('.ynr-item-ph').forEach((ph) => { if (need.includes(ph.dataset.src)) fillPh(ph); });
    renderLogoPreviews();
  }

  // ── 목록 ───────────────────────────────────────────────────────────
  function itemRow(it) {
    const li = node('li', 'ynr-item');
    li.tabIndex = 0;
    if (it.image) {
      const img = node('img', 'ynr-item-thumb');
      img.alt = ''; img.loading = 'lazy';
      setImage(img, it.image, () => { const ph = placeholder(it); img.replaceWith(ph); requestLogos([it.src]); });
      li.appendChild(img);
    } else {
      li.appendChild(placeholder(it));
    }
    const main = node('div', 'ynr-item-main');
    main.appendChild(node('div', 'ynr-item-title', it.title));
    main.appendChild(node('div', 'ynr-item-meta', [it.origin, ago(it.date), it.author !== it.origin && it.author].filter(Boolean).join(' · ')));
    if (it.summary) main.appendChild(node('div', 'ynr-item-sum', it.summary));
    li.appendChild(main);
    const open = () => openItem(it.id);
    li.addEventListener('click', open);
    li.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
    return li;
  }

  async function loadItems(reset) {
    if (!state.libs.length) return;
    const seq = ++state.seq;
    if (reset) { state.items = []; el.list.replaceChildren(); }
    el.status.textContent = '불러오는 중..';
    el.more.hidden = true;
    try {
      const data = await call('items', { lib: state.lib, cat: state.cat, start: state.items.length, size: PAGE, hours: state.hours });
      if (seq !== state.seq || !state.alive) return;
      state.total = data.total;
      (data.items || []).forEach((it) => { state.items.push(it); el.list.appendChild(itemRow(it)); });
      requestLogos((data.items || []).filter((it) => !it.image).map((it) => it.src));
      el.status.textContent = state.total
        ? '기사 ' + state.total + '개' + (state.hours ? ' (최근 ' + state.hours + '시간)' : '')
        : (state.hours ? '최근 ' + state.hours + '시간 안의 기사가 없습니다.' : '기사가 없습니다.');
      el.more.hidden = state.items.length >= state.total;
      const errs = data.errors || [];
      el.errors.hidden = !errs.length;
      el.errors.textContent = errs.length ? '받지 못한 피드 ' + errs.length + '개\n' + errs.join('\n') : '';
    } catch (e) {
      if (seq !== state.seq) return;
      el.status.textContent = '불러오지 못했습니다: ' + e.message;
    }
  }

  // ── 기사 읽기 (목록 자리에) ────────────────────────────────────────
  function showList() {
    el.reader.hidden = true;
    el.settings.hidden = true;
    el.listView.hidden = false;
  }

  async function openItem(id) {
    el.status.textContent = '기사를 여는 중..';
    try {
      const data = await call('item', { lib: state.lib, cat: state.cat, id: id });
      if (!state.alive) return;
      const it = data.item;
      el.rTitle.textContent = it.title;
      el.rMeta.textContent = [it.origin, it.author !== it.origin && it.author, fullDate(it.date)].filter(Boolean).join(' · ');
      setImage(el.rImage, it.image);
      el.rBody.replaceChildren();
      const paras = String(it.summary || '').split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
      if (paras.length) paras.forEach((p) => el.rBody.appendChild(node('p', '', p)));
      else el.rBody.appendChild(node('p', 'ynr-r-empty', '피드에 본문이 없습니다. [원문 보기]로 기사 페이지를 여세요.'));
      el.rLink.hidden = !it.link;
      if (it.link) el.rLink.href = it.link;
      el.newer.disabled = !data.newer;
      el.older.disabled = !data.older;
      el.newer.onclick = data.newer ? () => openItem(data.newer.id) : null;
      el.older.onclick = data.older ? () => openItem(data.older.id) : null;
      el.newer.title = data.newer ? data.newer.title : '';
      el.older.title = data.older ? data.older.title : '';
      el.listView.hidden = true;
      el.settings.hidden = true;
      el.reader.hidden = false;
      el.status.textContent = '';
      root.scrollIntoView({ block: 'start' });
    } catch (e) {
      el.status.textContent = '기사를 열지 못했습니다: ' + e.message;
      toast(e.message);
    }
  }

  // ── 설정 (관리자) ──────────────────────────────────────────────────
  function checkbox(value, label, checked, extra) {
    const lab = node('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox'; cb.value = value; cb.checked = !!checked;
    lab.appendChild(cb);
    lab.appendChild(document.createTextNode(label));
    if (extra) lab.appendChild(node('span', 'ynr-ocats', extra));
    return lab;
  }

  function renderSettings(outletIds) {
    const init = state.init;
    if (!init || !init.catalog) return;
    const cat = init.catalog, s = init.settings;
    const chosen = new Set(outletIds || s.outlets);
    const catNames = Object.fromEntries(cat.categories);
    el.outlets.replaceChildren();
    cat.groups.forEach(([gid, gname]) => {
      const list = cat.outlets.filter((o) => o.group === gid);
      if (!list.length) return;
      el.outlets.appendChild(node('div', 'ynr-group-name', gname));
      const box = node('div', 'ynr-checks');
      list.forEach((o) => {
        const extra = o.cats.filter((c) => c !== 'all').map((c) => catNames[c] || c).join('·');
        box.appendChild(checkbox(o.id, o.name, chosen.has(o.id), extra ? '(' + extra + ')' : ''));
      });
      el.outlets.appendChild(box);
    });
    el.setCats.replaceChildren();
    const cbox = node('div', 'ynr-checks');
    const cats = new Set(s.cats);
    cat.categories.slice(1).forEach(([c, name]) => cbox.appendChild(checkbox(c, name, cats.has(c))));
    el.setCats.appendChild(cbox);
    if (outletIds == null) el.feeds.value = s.feeds || '';
    el.outlets.querySelectorAll('input[type=checkbox]').forEach((cb) => cb.addEventListener('change', renderLogoRows));
    renderLogoRows();
  }

  // 로고 자리 그림: 지금 고른 언론사 + 직접 넣은 RSS
  function logoSources() {
    const init = state.init;
    const chosen = new Set(Array.from(el.outlets.querySelectorAll('input[type=checkbox]:checked')).map((x) => x.value));
    return (init.sources || []).filter((src) => src.key.startsWith('f-') || chosen.has(src.key));
  }

  function renderLogoRows() {
    if (!state.init || !state.init.sources) return;
    const list = logoSources();
    el.logoRows.replaceChildren();
    if (!list.length) { el.logoRows.appendChild(node('div', 'ynr-help', '고른 언론사·RSS가 없습니다.')); return; }
    list.forEach((src) => {
      const row = node('div', 'ynr-logo-row');
      row.dataset.key = src.key;
      const prev = node('div', 'ynr-logo-prev');
      const name = node('div', 'ynr-logo-name', src.name);
      const input = document.createElement('input');
      input.type = 'text'; input.className = 'ynr-logo-url'; input.spellcheck = false;
      input.placeholder = '기본: 홈페이지 로고 (그림 주소를 넣거나 [파일])';
      const cur = state.logoEdits[src.key] || '';
      input.value = cur.startsWith('data:') ? '' : cur;
      if (cur.startsWith('data:')) input.placeholder = '(올린 그림)';
      input.addEventListener('change', () => {
        const v = input.value.trim();
        if (v && !/^https?:\/\/\S+$/.test(v)) { input.value = ''; toast('http(s) 그림 주소를 넣어 주세요.'); return; }
        if (v) state.logoEdits[src.key] = v; else delete state.logoEdits[src.key];
        renderLogoPreviews();
      });
      const file = document.createElement('input');
      file.type = 'file'; file.accept = 'image/png,image/jpeg,image/gif,image/webp'; file.hidden = true;
      file.addEventListener('change', async () => {
        const f = file.files && file.files[0];
        file.value = '';
        if (!f) return;
        try {
          state.logoEdits[src.key] = await shrinkImage(f);
          input.value = ''; input.placeholder = '(올린 그림)';
          renderLogoPreviews();
        } catch (e) { toast('그림을 읽지 못했습니다: ' + e.message); }
      });
      const pick = node('button', 'ynr-btn', '파일');
      pick.type = 'button';
      pick.addEventListener('click', () => file.click());
      const reset = node('button', 'ynr-btn', '기본');
      reset.type = 'button'; reset.title = '홈페이지 로고로 되돌리기';
      reset.addEventListener('click', () => {
        delete state.logoEdits[src.key];
        input.value = ''; input.placeholder = '기본: 홈페이지 로고 (그림 주소를 넣거나 [파일])';
        renderLogoPreviews();
      });
      row.append(prev, name, input, pick, reset, file);
      el.logoRows.appendChild(row);
    });
    requestLogos(list.map((src) => src.key));
    renderLogoPreviews();
  }

  function renderLogoPreviews() {
    if (el.settings.hidden) return;
    el.logoRows.querySelectorAll('.ynr-logo-row').forEach((row) => {
      const key = row.dataset.key, prev = row.querySelector('.ynr-logo-prev');
      const edit = state.logoEdits[key];
      const saved = (state.init.settings.logos || {})[key];
      const auto = state.logos[key];
      // 저장된 그림을 [기본]으로 지웠으면 홈페이지 로고는 저장한 뒤에 보인다
      const src = edit || (!saved && auto && auto.src) || '';
      const want = src + '|' + (edit ? 1 : 0);
      if (prev.dataset.want === want) return;
      prev.dataset.want = want;
      prev.replaceChildren();
      prev.classList.toggle('ynr-ph-custom', !!edit);
      if (src) {
        const img = node('img', edit ? 'ynr-ph-cover' : 'ynr-ph-logo');
        img.alt = '';
        setImage(img, src, () => img.replaceWith(node('span', 'ynr-help', '열 수 없음')));
        prev.appendChild(img);
      } else {
        prev.appendChild(node('span', 'ynr-help', saved && !edit ? '저장 후 기본' : (state.logoWait.has(key) ? '..' : '없음')));
      }
    });
  }

  // 올린 그림은 긴 쪽 640px까지 줄여 data: 주소로 (설정 파일에 들어간다)
  function shrinkImage(fileObj) {
    return new Promise((resolve, reject) => {
      if (!/^image\/(png|jpeg|gif|webp)$/.test(fileObj.type)) { reject(new Error('png·jpg·gif·webp만')); return; }
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('파일을 읽지 못함'));
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => reject(new Error('그림이 아님'));
        img.onload = () => {
          const out = (max, type, q) => {
            const r = Math.min(1, max / Math.max(img.width, img.height));
            const c = document.createElement('canvas');
            c.width = Math.max(1, Math.round(img.width * r)); c.height = Math.max(1, Math.round(img.height * r));
            c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
            return c.toDataURL(type, q);
          };
          let url = out(640, fileObj.type === 'image/jpeg' ? 'image/jpeg' : 'image/png', 0.86);
          if (url.length > 380 * 1024) url = out(640, 'image/jpeg', 0.8);
          if (url.length > 380 * 1024) url = out(400, 'image/jpeg', 0.7);
          if (url.length > 380 * 1024) { reject(new Error('그림이 너무 큽니다')); return; }
          resolve(url);
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(fileObj);
    });
  }

  function openSettings() {
    state.logoEdits = Object.assign({}, (state.init.settings && state.init.settings.logos) || {});
    renderSettings();
    el.setMsg.textContent = '';
    el.listView.hidden = true;
    el.reader.hidden = true;
    el.settings.hidden = false;
    renderLogoPreviews();
  }

  async function saveSettings() {
    const pick = (box) => Array.from(box.querySelectorAll('input[type=checkbox]:checked')).map((x) => x.value);
    el.save.disabled = true;
    el.setMsg.textContent = '저장하는 중..';
    try {
      const data = await call('save_settings', { outlets: pick(el.outlets), cats: pick(el.setCats), feeds: el.feeds.value, logos: state.logoEdits });
      state.logos = {};   // (바뀐 로고로 다시)
      applyInit(data);
      el.setMsg.textContent = '저장했습니다.';
      toast('신문 · RSS 설정을 저장했습니다.');
      showList();
      loadItems(true);
    } catch (e) {
      el.setMsg.textContent = '저장하지 못했습니다: ' + e.message;
    } finally {
      el.save.disabled = false;
    }
  }

  // ── 시작 ───────────────────────────────────────────────────────────
  function applyInit(data) {
    state.init = data;
    state.libs = data.libs || [];
    if (!state.libs.some((x) => x.id === state.lib)) { state.lib = '@latest'; state.cat = '@all'; }
    el.openSettings.hidden = !data.is_admin;
    renderChips();
  }

  async function start() {
    el.status.textContent = '불러오는 중..';
    try {
      applyInit(await call('init'));
      if (state.libs.length <= 1 && state.init.is_admin) {
        el.status.textContent = '언론사·RSS가 없습니다. [설정]에서 고르세요.';
        return;
      }
      loadItems(true);
    } catch (e) {
      el.status.textContent = '불러오지 못했습니다: ' + e.message;
    }
  }

  el.hours.addEventListener('change', () => {
    state.hours = Number(el.hours.value) || 0;
    save('ynr.hours', state.hours);
    showList(); loadItems(true);
  });
  el.reload.addEventListener('click', () => { showList(); loadItems(true); });
  el.more.addEventListener('click', () => loadItems(false));
  el.back.addEventListener('click', () => { showList(); root.scrollIntoView({ block: 'start' }); });
  el.openSettings.addEventListener('click', openSettings);
  el.cancel.addEventListener('click', showList);
  el.save.addEventListener('click', saveSettings);
  el.defaults.addEventListener('click', () => renderSettings(state.init.catalog.defaults));

  // 탭을 떠날 때 정리
  const cleanups = window.__bookOasisViewerCleanups;
  const cleanup = () => { state.alive = false; state.seq++; };
  if (Array.isArray(cleanups)) cleanups.push(cleanup);
  else if (cleanups && typeof cleanups.add === 'function') cleanups.add(cleanup);

  applyView();
  start();
})(typeof pluginId !== 'undefined' ? pluginId : undefined, typeof container !== 'undefined' ? container : undefined);

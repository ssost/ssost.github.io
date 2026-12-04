/* 搜搜原声 SSOST · 站点交互 */
(function () {
  "use strict";

  var DATA = window.SSOST_DATA || { posts: [], catalog: [], meta: {} };
  var posts = window.SSOST_ALBUMS || [];
  var seenPostIds = Object.create(null);
  posts = posts.filter(function (p) {
    if (!p || !p.id) return false;
    var key = p.id + "|" + (p.no || "") + "|" + (p.title || "");
    if (seenPostIds[key]) return false;
    seenPostIds[key] = 1;
    return true;
  });
  var catalog = window.SSOST_CATALOG || [];
  var catalogLoaded = !!(DATA.catalog && DATA.catalog.length);
  var albumChunk = 1;          /* 已加载的专辑分片数 */
  var albumChunksTotal = (DATA.meta && DATA.meta.albumChunks) || 1;
  var albumsLoading = false;
  var ARTIST_LETTERS = DATA.artistLetters || {};
  var LETTER_BY_ARTIST = {};
  (DATA.artists || []).forEach(function (a) { if (a.letter) LETTER_BY_ARTIST[a.name] = a.letter; });
  var ARTIST_ALIASES = DATA.artistAliases || {};
  var DETAILS = window.SSOST_DETAILS || null;
  var detailsRequested = false;

  /* 弹窗详情按需加载：首次点开专辑时下载 details.js，之后直接读缓存 */
  function loadDetails(cb) {
    if (DETAILS) { cb(); return; }
    if (detailsRequested) { return; }
    detailsRequested = true;
    var s = document.createElement("script");
    s.src = "data/details.js";
    s.onload = function () {
      DETAILS = window.SSOST_DETAILS || {};
      cb();
    };
    s.onerror = function () {
      DETAILS = {};
      cb();
    };
    document.head.appendChild(s);
  }

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };

  var SKIP_ARTIST = /^(原声带|韩国原声带|华语原声带|日本原声带|欧美原声带|原声音乐|Soundtrack|Various Artists|群星|华语群星|韩国群星|日本群星|欧美群星|电视剧原声带|电影原声带|电视原声|电影原声)$/i;

  /* 论坛发帖标签：严格按论坛 slug 与用户指定分组 */
  var TAG_GROUPS = [
    { name: "地区", tags: ["Chinese", "Japanese&Korean", "Europe&America", "HongKong&Taiwan", "Others"] },
    { name: "音质", tags: ["Lossy", "Lossless", "hi-res", "dsd", "itunes"] },
    { name: "题材", tags: ["Movies&TV", "Animation", "game", "Documentary", "Stage", "EPIC", "Assorted", "VIP"] }
  ];
  var TAG_LABEL = {
    "Chinese": "华语", "Japanese&Korean": "日韩", "Europe&America": "欧美", "HongKong&Taiwan": "港台", "Others": "其他",
    "Lossy": "有损", "Lossless": "无损", "hi-res": "Hi-Res", "dsd": "DSD", "itunes": "iTunes",
    "Movies&TV": "影视", "Animation": "动画", "game": "游戏", "Documentary": "纪录片", "Stage": "舞台",
    "EPIC": "史诗", "Assorted": "精选", "VIP": "VIP"
  };
  var TAG_COLOR = {
    "Chinese": "#e2bd7c", "Japanese&Korean": "#e8898f", "Europe&America": "#8f9df5", "HongKong&Taiwan": "#d239d5", "Others": "#9aa7bd",
    "Lossy": "#a2679d", "Lossless": "#0fbf3b", "hi-res": "#f37e12", "dsd": "#0a799e", "itunes": "#6668e5",
    "Movies&TV": "#0088ff", "Animation": "#c22e75", "game": "#1c8897", "Documentary": "#bba1f2", "Stage": "#7e8038",
    "EPIC": "#9a9023", "Assorted": "#b96313", "VIP": "#499933"
  };
  function tlabel(tag) { return TAG_LABEL[tag] || tag; }

  var state = {
    artist: "", label: "", tags: [], letter: "", genre: "",
    artistLimit: 24, labelLimit: 24, albumLimit: 24, genreLimit: 24,
    catalogQuery: "", catalogFormat: "", catalogPage: 1,
    expanded: { artist: false, album: false, label: false, genre: false }
  };

  /* 手机端：先显示 5 排（双列瀑布流 × 5 排 = 10 张），点「显示全部」再展开 */
  var BASE_LIMIT = { artist: 24, album: 12, label: 24, genre: 24 };
  var MOBILE_ROWS = 5, MOBILE_COLS = 2;
  function isMobile() {
    return window.matchMedia("(max-width: 620px)").matches;
  }
  function initialLimit(key) {
    return isMobile() ? MOBILE_ROWS * MOBILE_COLS : (BASE_LIMIT[key] || 24);
  }
  function stepLimit(key) {
    return isMobile() ? MOBILE_COLS * 2 : (key === "artist" ? 96 : 48);
  }
  function resetLimit(key) {
    state[key + "Limit"] = initialLimit(key);
  }

  /* ---------- 主题 ---------- */
  function initTheme() {
    var saved = null;
    try {
      var fromUrl = new URLSearchParams(location.search).get("theme");
      saved = fromUrl || localStorage.getItem("ssost-theme");
    } catch (e) {}
    if (saved !== "light" && saved !== "dark") saved = "dark";
    document.documentElement.setAttribute("data-theme", saved);
    renderThemeButton(saved);
    $("themeToggle").addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("ssost-theme", next); } catch (e) {}
      renderThemeButton(next);
    });
  }
  function renderThemeButton(theme) {
    $("themeToggle").textContent = theme === "dark" ? "☾" : "☀";
    $("themeToggle").title = theme === "dark" ? "切换到浅色" : "切换到深色";
  }

  var toastTimer;
  function toast(msg) {
    var el = $("toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 2600);
  }

  /* ---------- 索引构建 ---------- */
  var artists = [], labels = [], genres = [], tagCounts = {};

  function buildArtists() {
    // 构建期已算好艺人索引（更小、更快），没有时才回退到运行时统计
    if (DATA.artists && DATA.artists.length) {
      artists = DATA.artists.map(function (a) { return { name: a.name, count: a.count }; });
      return;
    }
    var map = {};
    function add(name, item) {
      name = String(name || "").trim();
      if (!name || SKIP_ARTIST.test(name)) return;
      if (!map[name]) map[name] = { name: name, count: 0, items: [] };
      map[name].count += 1;
      map[name].items.push(item);
    }
    posts.forEach(function (p) {
      var list = p.artists && p.artists.length ? p.artists : [p.artist];
      list.forEach(function (a) {
        add(a, { kind: "post", id: p.id, title: p.title, cover: p.cover, year: p.year, url: p.url });
      });
    });
    catalog.forEach(function (c) {
      var names = (c.artists && c.artists.length) ? c.artists : (c.artist ? [c.artist] : []);
      names.forEach(function (n) {
        add(n, { kind: "catalog", no: c.no, title: c.album, english: c.english, format: c.format, url: c.url });
      });
    });
    artists = Object.keys(map).map(function (k) { return map[k]; })
      .sort(function (a, b) { return b.count - a.count || a.name.localeCompare(b.name, "zh"); });
  }

  var LABEL_LETTER = {};
  function buildLabels() {
    /* 构建期已算好厂牌索引（含首字母），直接用 */
    if (DATA.labelIndex && DATA.labelIndex.length) {
      labels = DATA.labelIndex.map(function (l) { return { name: l.name, count: l.count }; });
      DATA.labelIndex.forEach(function (l) { if (l.letter) LABEL_LETTER[l.name] = l.letter; });
      return;
    }
    var map = DATA.labelCounts || null;
    if (!map) {
      map = {};
      posts.forEach(function (p) {
        var name = String(p.label || "").trim();
        if (!name) return;
        map[name] = (map[name] || 0) + 1;
      });
    }
    labels = Object.keys(map).map(function (k) { return { name: k, count: map[k] }; })
      .sort(function (a, b) { return b.count - a.count || a.name.localeCompare(b.name, "en"); });
  }

  function buildTags() {
    if (DATA.tagCounts) {
      Object.keys(DATA.tagCounts).forEach(function (t) { tagCounts[t] = DATA.tagCounts[t]; });
      return;
    }
    posts.forEach(function (p) {
      (p.tags || []).forEach(function (t) { tagCounts[t] = (tagCounts[t] || 0) + 1; });
    });
  }

  function buildGenres() {
    var map = DATA.genreCounts || null;
    if (!map) {
      map = {};
      posts.forEach(function (p) {
        (p.genres || []).forEach(function (g) { map[g] = (map[g] || 0) + 1; });
      });
    }
    genres = Object.keys(map).map(function (k) { return { name: k, count: map[k] }; })
      .sort(function (a, b) { return b.count - a.count || a.name.localeCompare(b.name, "zh"); });
  }

  function groupKey(name) {
    /* 索引字母由构建期计算：中文取首字拼音首字母（徐嘉良 → X），韩文等归 # */
    var letter = LETTER_BY_ARTIST[name] || ARTIST_LETTERS[name];
    if (letter) return letter;
    var ch = String(name || "").charAt(0);
    return /[a-zA-Z]/.test(ch) ? ch.toUpperCase() : "#";
  }
  function avatarColor(name) {
    var h = 0;
    for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % 360;
    return "linear-gradient(135deg, hsl(" + h + ",52%,58%), hsl(" + ((h + 42) % 360) + ",48%,38%))";
  }

  /* ---------- 艺人 ---------- */
  function renderLetters() {
    var keys = ["#"];
    for (var i = 0; i < 26; i++) keys.push(String.fromCharCode(65 + i));
    var html = '<button type="button" data-letter="" class="' + (state.letter ? "" : "active") + '">全部</button>';
    keys.forEach(function (g) {
      var has = artists.some(function (a) { return groupKey(a.name) === g; });
      html += '<button type="button" data-letter="' + g + '" class="' + (state.letter === g ? "active" : "") + '"' + (has ? "" : ' disabled title="无匹配艺人"') + ">" + g + "</button>";
    });
    $("artistLetters").innerHTML = html;
    Array.prototype.forEach.call($("artistLetters").querySelectorAll("button:not([disabled])"), function (btn) {
      btn.addEventListener("click", function () {
        state.letter = btn.getAttribute("data-letter");
        resetLimit("artist");
        renderLetters();
        renderArtists();
      });
    });
  }
  function filteredArtists() {
    var q = ($("artistSearch").value || "").trim().toLowerCase();
    if (!q) {
      return artists.filter(function (a) { return !state.letter || groupKey(a.name) === state.letter; });
    }
    // 别名检索：繁体 / 带括号别名等写法也能命中同一位艺人
    var extra = {};
    Object.keys(ARTIST_ALIASES).forEach(function (k) {
      if (k.toLowerCase().indexOf(q) >= 0) extra[ARTIST_ALIASES[k]] = true;
    });
    return artists.filter(function (a) {
      if (state.letter && groupKey(a.name) !== state.letter) return false;
      if (a.name.toLowerCase().indexOf(q) === -1 && !extra[a.name]) return false;
      return true;
    });
  }
  function renderArtists() {
    var list = filteredArtists();
    var shown = list.slice(0, state.artistLimit);
    if (!shown.length) {
      $("artistGrid").innerHTML = '<div class="artist-empty">没有匹配的艺人，试试别的关键词</div>';
    } else {
      /* 方案 B：纯文字紧凑列表 —— 17px 彩色首字母圆点 + 名字 + 作品数 */
      $("artistGrid").innerHTML = shown.map(function (a) {
        var initial = /^[a-zA-Z]/.test(a.name) ? a.name.charAt(0).toUpperCase() : a.name.charAt(0);
        return '<button type="button" class="artist-card' + (state.artist === a.name ? " selected" : "") + '" data-name="' + esc(a.name) + '" title="' + esc(a.name) + ' · ' + a.count + ' 部作品">' +
          '<span class="artist-dot" style="background:' + avatarColor(a.name) + '" aria-hidden="true">' + esc(initial) + "</span>" +
          '<span class="artist-name">' + esc(a.name) + '</span><span class="artist-count">' + a.count + "</span></button>";
      }).join("");
      Array.prototype.forEach.call($("artistGrid").querySelectorAll(".artist-card"), function (card) {
        card.addEventListener("click", function () { selectArtist(card.getAttribute("data-name")); });
      });
    }
    $("artistMore").hidden = list.length <= state.artistLimit;
    $("artistMore").innerHTML = "显示全部艺人（共 " + list.length + " 位） <span aria-hidden=\"true\">↓</span>";
  }
  /* 清除全部筛选条件（新碟 / 艺人 / 厂牌 / 类型） */
  function clearAllFilters() {
    state.artist = ""; state.label = ""; state.tags = []; state.genre = "";
    resetLimit("album");
    applyAllFilters();
    toast("已清除全部筛选");
  }

  /* 右下角浮动「清除筛选」按钮：仅在有筛选条件时显示 */
  function syncClearFab() {
    var fab = $("clearFilterFab");
    if (!fab) return;
    var active = !!(state.artist || state.label || state.tags.length || state.genre);
    fab.hidden = !active;
  }

  function writeHash() {
    var parts = [];
    if (state.artist) parts.push("artist=" + encodeURIComponent(state.artist));
    if (state.label) parts.push("label=" + encodeURIComponent(state.label));
    if (state.tags.length) parts.push("tags=" + encodeURIComponent(state.tags.join(",")));
    if (state.genre) parts.push("genre=" + encodeURIComponent(state.genre));
    try { history.replaceState(null, "", parts.length ? "#" + parts.join("&") : "#top"); } catch (e) {}
  }
  function applyAllFilters() {
    writeHash();
    renderArtists(); renderLabels(); renderFilters(); renderGenres();
    renderAlbums(); updateAlbumsHint();
    syncClearFab();
    /* 有实际筛选条件时，把剩余分片补齐，保证筛选结果覆盖全站 */
    var filtering = state.artist || state.label || state.tags.length || state.genre;
    if (filtering && albumChunk < albumChunksTotal && !albumsLoading) {
      loadNextAlbumChunk(function () { applyAllFilters(); });
    }
  }
  function selectArtist(name) {
    state.artist = state.artist === name ? "" : name;
    resetLimit("album");
    applyAllFilters();
    if (state.artist) { toast("已筛选艺人：" + state.artist); $("albums").scrollIntoView({ behavior: "smooth" }); }
  }
  function toggleTag(tag, silent) {
    var i = state.tags.indexOf(tag);
    if (i >= 0) state.tags.splice(i, 1); else state.tags.push(tag);
    resetLimit("album");
    applyAllFilters();
    if (!silent) toast(i >= 0 ? "已取消标签：" + tlabel(tag) : "已按论坛标签筛选：" + tlabel(tag));
  }

  /* ---------- 厂牌 ---------- */
  function renderLabels() {
    var q = ($("labelSearch").value || "").trim().toLowerCase();
    var list = labels.filter(function (l) {
      if (!q) return true;
      var name = l.name.toLowerCase();
      if (name.indexOf(q) >= 0) return true;               /* 名称包含 */
      if (name.charAt(0) === q) return true;                /* 首字符匹配 */
      var letter = (LABEL_LETTER[l.name] || "").toLowerCase();
      if (letter && letter === q) return true;               /* 首字母匹配（中文按拼音） */
      return false;
    });
    var shown = list.slice(0, state.labelLimit);
    $("labelGrid").innerHTML = shown.length ? shown.map(function (l) {
      return '<button type="button" class="chip-card' + (state.label === l.name ? " active" : "") + '" data-name="' + esc(l.name) + '">' +
        '<span class="chip-ico">' + esc(l.name.charAt(0).toUpperCase()) + "</span>" +
        '<span class="chip-txt"><span class="chip-name" title="' + esc(l.name) + '">' + esc(l.name) + "</span>" +
        '<span class="chip-num">' + l.count + " 张专辑</span></span></button>";
    }).join("") : '<div class="artist-empty">没有匹配的厂牌</div>';
    Array.prototype.forEach.call($("labelGrid").querySelectorAll(".chip-card"), function (card) {
      card.addEventListener("click", function () {
        var name = card.getAttribute("data-name");
        state.label = state.label === name ? "" : name;
        resetLimit("album");
        applyAllFilters();
        if (state.label) { toast("已筛选厂牌：" + state.label); $("albums").scrollIntoView({ behavior: "smooth" }); }
      });
    });
    $("labelMore").hidden = list.length <= state.labelLimit;
    $("labelMore").innerHTML = "显示全部厂牌（共 " + list.length + " 家） <span aria-hidden=\"true\">↓</span>";
  }

  /* ---------- 论坛标签：新碟筛选 ---------- */
  function tagButton(tag) {
    var active = state.tags.indexOf(tag) >= 0;
    var zero = tagCounts[tag] ? "" : " zero";
    return '<button type="button" data-tag="' + esc(tag) + '" class="' + (active ? "active" : "") + zero + '" title="论坛标签：' + esc(tag) + '">' +
      esc(tlabel(tag)) + " <em>" + (tagCounts[tag] || 0) + "</em></button>";
  }
  function renderFilters() {
    var html = '<div class="filter-row filter-all"><button type="button" data-tag="" class="' + (state.tags.length ? "" : "active") + '">全部</button></div>';
    TAG_GROUPS.forEach(function (g) {
      html += '<div class="filter-row"><span class="filter-label">' + g.name + "</span>" +
        g.tags.map(tagButton).join("") + "</div>";
    });
    $("albumFilters").innerHTML = html;
    Array.prototype.forEach.call($("albumFilters").querySelectorAll("button"), function (btn) {
      btn.addEventListener("click", function () {
        var tag = btn.getAttribute("data-tag");
        if (!tag) { state.tags = []; resetLimit("album"); applyAllFilters(); toast("已清除全部标签筛选"); return; }
        toggleTag(tag);
      });
    });
  }

  /* ---------- 类型 Genre（正文类型Genre 字段） ---------- */
  function renderGenres() {
    var q = ($("genreSearch").value || "").trim().toLowerCase();
    var list = genres.filter(function (g) { return !q || g.name.toLowerCase().indexOf(q) >= 0; });
    var shown = list.slice(0, state.genreLimit);
    var max = list.length ? list[0].count : 1;
    var html = shown.map(function (g) {
      return '<button type="button" class="format-card' + (state.genre === g.name ? " active" : "") + '" data-genre="' + esc(g.name) + '" title="点击筛选，再次点击取消">' +
        '<strong>' + esc(g.name) + '</strong><span>' + g.count + " 张专辑</span>" +
        '<div class="format-bar"><i style="width:' + Math.round(g.count / max * 100) + '%"></i></div></button>';
    }).join("");
    $("genreGrid").innerHTML = list.length ? html : '<div class="artist-empty">没有匹配的类型</div>';
    Array.prototype.forEach.call($("genreGrid").querySelectorAll(".format-card"), function (card) {
      card.addEventListener("click", function () {
        var g = card.getAttribute("data-genre");
        state.genre = state.genre === g ? "" : g;
        resetLimit("album");
        applyAllFilters();
        if (state.genre) { toast("已筛选类型：" + state.genre); $("albums").scrollIntoView({ behavior: "smooth" }); }
      });
    });
    $("genreMore").hidden = list.length <= state.genreLimit;
    $("genreMore").innerHTML = "显示全部类型（共 " + genres.length + " 类） <span aria-hidden=\"true\">↓</span>";
  }

  /* ---------- 新碟 ---------- */
  function filteredPosts() {
    return posts.filter(function (p) {
      if (state.artist) {
        var list = p.artists && p.artists.length ? p.artists : [p.artist];
        if (list.indexOf(state.artist) === -1) return false;
      }
      if (state.label && String(p.label || "").trim() !== state.label) return false;
      if (state.genre && (p.genres || []).indexOf(state.genre) === -1) return false;
      for (var i = 0; i < state.tags.length; i++) {
        if ((p.tags || []).indexOf(state.tags[i]) === -1) return false;
      }
      return true;
    });
  }
  /* 专辑列表分片续传：用户展开「加载更多」时才拉下一片 */
  function loadNextAlbumChunk(cb) {
    if (albumsLoading || albumChunk >= albumChunksTotal) { if (cb) cb(); return; }
    albumsLoading = true;
    /* albumChunk 表示已加载的分片数：0 号片在 HTML 里加载，这里取下一个编号 */
    var n = albumChunk;
    albumChunk += 1;
    var s = document.createElement("script");
    s.src = "data/albums" + n + ".js";
    s.onload = function () {
      posts = dedupeAlbums(window.SSOST_ALBUMS || posts);
      albumsLoading = false;
      if (cb) cb();
    };
    s.onerror = function () {
      albumChunk = n; albumsLoading = false;
      if (cb) cb();
    };
    document.head.appendChild(s);
  }

  /* 按帖子 id 去重：同一张专辑被重复收录时只保留一条 */
  function dedupeAlbums(list) {
    var seen = Object.create(null);
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var p = list[i];
      if (!p || !p.id) continue;
      var key = p.id + "|" + (p.no || "") + "|" + (p.title || "");
      if (seen[key]) continue;
      seen[key] = 1;
      out.push(p);
    }
    return out;
  }

  /* 封面懒加载：只有滚动到视口附近才真正发起图片请求，避免首屏一次拉二十多张 */
  var coverObserver = null;
  function ensureCoverObserver() {
    if (coverObserver || !("IntersectionObserver" in window)) return coverObserver;
    coverObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        var img = e.target;
        var src = img.getAttribute("data-src");
        if (src) { img.src = src; img.removeAttribute("data-src"); }
        coverObserver.unobserve(img);
      });
    }, { rootMargin: "400px 0px" });
    return coverObserver;
  }
  function coverHtml(item) {
    var fallback = '<div class="cover-fallback" style="display:none">' + esc((item.artist || "原声").slice(0, 8)) + "</div>";
    if (item.cover) {
      return '<img data-src="' + esc(item.cover) + '" alt="" decoding="async" onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'grid\'">' + fallback;
    }
    return '<div class="cover-fallback">原声<br>收藏</div>';
  }
  function bindCovers(root) {
    var imgs = (root || document).querySelectorAll("img[data-src]");
    if (!imgs.length) return;
    var io = ensureCoverObserver();
    if (!io) {
      Array.prototype.forEach.call(imgs, function (img) {
        img.src = img.getAttribute("data-src");
        img.removeAttribute("data-src");
      });
      return;
    }
    Array.prototype.forEach.call(imgs, function (img) { io.observe(img); });
  }
  function albumBadge(p) {
    var tags = (p.tags || []).map(tlabel);
    return tags.length ? tags.join(" · ") : "OST";
  }
  function renderAlbums() {
    var list = filteredPosts();
    var shown = list.slice(0, state.albumLimit);
    if (!shown.length) {
      var pending = albumChunk < albumChunksTotal;
      $("albumGrid").innerHTML = pending
        ? '<div class="album-empty">正在载入专辑列表…</div>'
        : '<div class="album-empty">当前条件下没有专辑，试试清除筛选</div>';
      $("albumMore").hidden = !pending;
      return;
    }
    $("albumGrid").innerHTML = shown.map(function (p) {
      var badge = albumBadge(p);
      return '<article class="album-card" data-id="' + esc(p.id) + '">' +
        '<div class="album-cover">' + coverHtml(p) + '<span class="album-badge" title="' + esc(badge) + '">' + esc(badge) + "</span></div>" +
        '<div class="album-body"><div class="album-title">' + esc(p.title) + "</div>" +
        '<div class="album-artist">' + esc(p.artist || "原声带") + "</div>" +
        '<div class="album-meta"><span>' + esc(p.year || p.release || "—") + "</span><span>" + esc(p.label || "—") + "</span></div></div></article>";
    }).join("");
    Array.prototype.forEach.call($("albumGrid").querySelectorAll(".album-card"), function (card) {
      card.addEventListener("click", function () { openModal(card.getAttribute("data-id")); });
    });
    bindCovers($("albumGrid"));
    var hasMore = list.length > state.albumLimit || albumChunk < albumChunksTotal;
    $("albumMore").hidden = !hasMore;
    $("albumMore").innerHTML = "加载更多专辑（还有 " + Math.max(0, list.length - state.albumLimit) + " 张） <span aria-hidden=\"true\">↓</span>";
  }
  function updateAlbumsHint() {
    var bits = [];
    if (state.artist) bits.push("艺人 " + esc(state.artist));
    if (state.label) bits.push("厂牌 " + esc(state.label));
    if (state.genre) bits.push("类型 " + esc(state.genre));
    state.tags.forEach(function (t) { bits.push("标签 " + esc(tlabel(t))); });
    /* 无筛选时不显示提示文字；有筛选时列出当前条件并提供清除入口 */
    var hint = $("albumsHint");
    if (!bits.length) {
      hint.innerHTML = "";
      hint.hidden = true;
      return;
    }
    hint.hidden = false;
    hint.innerHTML = "筛选：" + bits.join(" · ") + ' · <a href="#" id="clearAll" style="color:var(--muted);border-bottom:1px solid var(--line)">清除全部</a>';
    $("clearAll").addEventListener("click", function (e) {
      e.preventDefault();
      clearAllFilters();
    });
  }

  /* ---------- 详情弹窗 ---------- */
  function openModal(id) {
    var p = posts.filter(function (x) { return x.id === id; })[0];
    if (!p) return;
    /* 详情字段（简介 / 完整标题 / 网盘）在首次点开时按需加载 */
    if (!DETAILS) {
      $("modalTitle").textContent = p.title || "";
      $("detailModal").hidden = false;
      document.body.style.overflow = "hidden";
      loadDetails(function () { renderModal(p); });
      return;
    }
    renderModal(p);
  }

  function renderModal(p) {
    var det = (DETAILS && DETAILS[p.id]) || {};
    $("modalTitle").textContent = det.fullTitle || p.title || "";
    $("modalKicker").textContent = (p.tags || []).map(tlabel).join(" · ") || "ALBUM";
    $("modalCover").innerHTML = coverHtml(p);
    bindCovers($("modalCover"));
    var genreChips = (p.genres && p.genres.length)
      ? p.genres.map(function (g) { return '<span class="genre-chip">' + esc(g) + "</span>"; }).join("")
      : "";
    var rows = [
      ["艺人 Artist", p.artists && p.artists.length ? p.artists.join(" / ") : p.artist],
      ["作曲 Composer", det.composer],
      ["品牌 Label", p.label],
      ["编号 ID", det.albumId],
      ["类型 Genre", det.genre || (p.genres || []).join("; ")],
      ["专辑风格 Style", det.style],
      ["出版 Publisher", det.publisher],
      ["发布 Release", p.release],
      ["格式 Format", p.format],
      ["语种 Language", det.language],
      ["类别 Category", det.category]
    ];
    if (det.singers && det.singers.length) rows.push(["演唱 / 演奏", det.singers.join("、")]);
    $("modalMeta").innerHTML = rows.filter(function (r) { return r[1]; }).map(function (r) {
      var wide = (r[0].indexOf("类型") === 0 || r[0].indexOf("风格") === 0 || String(r[1]).length > 38) ? " wide" : "";
      var value = r[0] === "类型 Genre" && genreChips ? genreChips : esc(r[1]);
      return '<div class="meta-item' + wide + '"><dt>' + esc(r[0]) + "</dt><dd>" + value + "</dd></div>";
    }).join("");
    $("modalSummary").textContent = det.summary || "该专辑暂无简介，点击下方可前往论坛阅读完整内容。";
    $("modalLink").href = p.url || ("https://ssost.freeflarum.com/d/" + p.id);

    // 城通网盘：有真实地址给链接，VIP 条目按文档文字提示展示
    var drive = det.drive || {};
    var driveText = drive.vip
      ? "SSOSTVIP成员查看(搜搜原声微信公众号私信：赞助)"
      : String(drive.text || "").trim();
    var driveLink = String(drive.link || "").trim();
    var driveBtn = $("modalDrive");
    var driveTip = $("modalDriveText");
    if (driveLink) {
      driveBtn.href = driveLink;
      driveBtn.hidden = false;
      driveTip.hidden = true;
      driveTip.textContent = "";
      driveTip.removeAttribute("href");
    } else if (driveText) {
      /* 会员专享 / 文字提示 → 按文档原文展示；原文带超链接时保留为可点击 */
      driveBtn.hidden = true;
      driveBtn.removeAttribute("href");
      driveTip.textContent = driveText;
      driveTip.hidden = false;
      var tipLink = String(drive.tipLink || drive.hint || "").trim();
      if (tipLink) {
        driveTip.href = tipLink;
      } else {
        driveTip.removeAttribute("href");
      }
    } else {
      driveBtn.hidden = true;
      driveBtn.removeAttribute("href");
      driveTip.hidden = true;
      driveTip.textContent = "";
      driveTip.removeAttribute("href");
    }
    $("detailModal").hidden = false;
    document.body.style.overflow = "hidden";
  }
  function closeModal() { $("detailModal").hidden = true; document.body.style.overflow = ""; }

  /* ---------- 格式与目录 ---------- */
  var formats = [];
  function buildFormats() {
    var m = {};
    catalog.forEach(function (c) {
      var list = c.formats && c.formats.length ? c.formats : (c.format ? [c.format] : []);
      list.forEach(function (f) { m[f] = (m[f] || 0) + 1; });
    });
    formats = Object.keys(m).map(function (k) { return { name: k, count: m[k] }; })
      .sort(function (a, b) { return b.count - a.count || a.name.localeCompare(b.name, "en"); });
    var sel = $("catalogFormat");
    if (sel) {
      sel.innerHTML = '<option value="">全部格式</option>' +
        formats.map(function (f) { return '<option value="' + esc(f.name) + '">' + esc(f.name) + "（" + f.count + "）</option>"; }).join("");
      /* 恢复之前选中的格式 */
      if (state.catalogFormat) sel.value = state.catalogFormat;
    }
    renderFormatPop();
  }

  /* ---------- 格式下拉：页面内展开，手机端不再弹系统选择器 ---------- */
  function currentFormatLabel() {
    if (!state.catalogFormat) return "全部格式";
    var f = formats.filter(function (x) { return x.name === state.catalogFormat; })[0];
    return f ? f.name : state.catalogFormat;
  }

  function renderFormatPop() {
    var list = $("formatPopList");
    if (!list) return;
    var html = '<button type="button" class="format-pop-item' + (state.catalogFormat ? "" : " active") +
      '" data-format="" role="option" aria-selected="' + (state.catalogFormat ? "false" : "true") + '">' +
      '<span>全部格式</span><em>' + catalog.length + "</em></button>";
    html += formats.map(function (f) {
      var active = state.catalogFormat === f.name;
      return '<button type="button" class="format-pop-item' + (active ? " active" : "") +
        '" data-format="' + esc(f.name) + '" role="option" aria-selected="' + (active ? "true" : "false") + '">' +
        "<span>" + esc(f.name) + "</span><em>" + f.count + "</em></button>";
    }).join("");
    list.innerHTML = html;
    /* 事件用委托绑定，避免重建 DOM 后失效 */
    if (!list.dataset.bound) {
      list.dataset.bound = "1";
      list.addEventListener("click", function (e) {
        var btn = e.target.closest ? e.target.closest(".format-pop-item") : null;
        if (!btn) return;
        var val = btn.getAttribute("data-format");
        setCatalogFormat(val);
      });
    }
    var text = $("catalogFormatText");
    if (text) text.textContent = currentFormatLabel();
    var sel = $("catalogFormat");
    if (sel && sel.value !== state.catalogFormat) sel.value = state.catalogFormat;
  }

  /* 统一设置格式筛选：确保「全部格式」能彻底清除 */
  function setCatalogFormat(value) {
    state.catalogFormat = value || "";
    state.catalogPage = 1;
    closeFormatPop();
    renderFormatPop();
    renderCatalog();
  }

  function openFormatPop() {
    var pop = $("formatPop");
    var btn = $("catalogFormatBtn");
    if (!pop) return;
    pop.hidden = false;
    pop.classList.add("open");
    btn.setAttribute("aria-expanded", "true");
  }
  function closeFormatPop() {
    var pop = $("formatPop");
    var btn = $("catalogFormatBtn");
    if (!pop) return;
    pop.hidden = true;
    pop.classList.remove("open");
    btn.setAttribute("aria-expanded", "false");
  }

  function filteredCatalog() {
    var q = state.catalogQuery.toLowerCase();
    return catalog.filter(function (c) {
      if (state.artist) {
        var names = (c.artists && c.artists.length) ? c.artists : (c.artist ? [c.artist] : []);
        if (names.indexOf(state.artist) === -1) return false;
      }
      if (state.catalogFormat) {
        var list = c.formats && c.formats.length ? c.formats : (c.format ? [c.format] : []);
        if (list.indexOf(state.catalogFormat) === -1) return false;
      }
      if (q && [c.no, c.artist, c.album, c.english, c.format].join(" ").toLowerCase().indexOf(q) === -1) return false;
      return true;
    });
  }
  /* 专辑名中 " - " 之后的译名：去掉连字符改用空格，默认同行显示，过长时自然换行 */
  function albumTitleHtml(c) {
    var parts = String(c.album || "").split(" - ");
    var html = esc(parts[0]);
    if (parts.length > 1) html += ' <span class="album-sub">' + esc(parts.slice(1).join(" - ")) + "</span>";
    if (c.english) html += ' <span class="album-sub">' + esc(c.english) + "</span>";
    return html;
  }

  function renderCatalog() {
    if (!catalogLoaded) {
      $("catalogBody").innerHTML = "";
      $("catalogEmpty").hidden = true;
      $("catalogPager").innerHTML = '<span>目录数据加载中…</span>';
      return;
    }
    var list = filteredCatalog();
    var pages = Math.max(1, Math.ceil(list.length / 20));
    if (state.catalogPage > pages) state.catalogPage = pages;
    var rows = list.slice((state.catalogPage - 1) * 20, state.catalogPage * 20);
    $("catalogBody").innerHTML = rows.map(function (c) {
      var names = (c.artists && c.artists.length) ? c.artists : (c.artist ? [c.artist] : []);
      return "<tr><td class=\"c-no\">" + esc(c.no) + "</td>" +
        '<td class="c-artist" title="' + esc(names.join(" / ")) + '">' + esc(names[0] || "") + "</td>" +
        "<td class=\"c-album\">" + albumTitleHtml(c) + "</td>" +
        "<td class=\"c-format\">" + esc(c.formatText || c.format) + "</td>" +
        '<td class="c-link"><a href="' + esc(c.url) + '" target="_blank" rel="noopener" title="在论坛中查看">↗</a></td></tr>';
    }).join("");
    $("catalogEmpty").hidden = list.length > 0;
    var html = '<span>共 ' + list.length + " 条 · 第 " + state.catalogPage + "/" + pages + " 页</span>";
    html += '<button type="button" data-page="' + Math.max(1, state.catalogPage - 1) + '">上一页</button>';
    var from = Math.max(1, state.catalogPage - 2), to = Math.min(pages, from + 4);
    for (var i = from; i <= to; i++) {
      html += '<button type="button" data-page="' + i + '" class="' + (i === state.catalogPage ? "active" : "") + '">' + i + "</button>";
    }
    html += '<button type="button" data-page="' + Math.min(pages, state.catalogPage + 1) + '">下一页</button>';
    $("catalogPager").innerHTML = html;
    Array.prototype.forEach.call($("catalogPager").querySelectorAll("button"), function (btn) {
      btn.addEventListener("click", function () { state.catalogPage = Number(btn.getAttribute("data-page")); renderCatalog(); });
    });
  }

  function initStats() {
    /* 专辑总数用 meta 里的全量计数，分片只影响已加载的部分 */
    var totalPosts = (DATA.meta && DATA.meta.postCount) || posts.length;
    var values = [totalPosts, artists.length];
    Array.prototype.forEach.call($("heroStats").querySelectorAll("strong"), function (el, i) { el.textContent = values[i]; });
    var withCover = posts.filter(function (p) { return p.cover; });
    if (withCover.length) {
      var img = $("floatingCoverImg");
      img.onload = function () {
        img.hidden = false;
        var fallback = $("floatingCover").querySelector(".cover-fallback");
        if (fallback) fallback.style.display = "none";
      };
      img.onerror = function () { img.hidden = true; };
      img.src = withCover[0].cover;
    }
  }

  function globalSearch(q) {
    if (!q) { toast("请输入艺人、厂牌、专辑或论坛标签"); return; }
    var lower = q.toLowerCase();
    var tag = null;
    Object.keys(tagCounts).some(function (t) {
      if (t.toLowerCase() === lower || tlabel(t).toLowerCase() === lower) { tag = t; return true; }
      return false;
    });
    if (tag) { toggleTag(tag, true); $("albums").scrollIntoView({ behavior: "smooth" }); toast("已按论坛标签筛选：" + tlabel(tag)); return; }
    var genre = genres.filter(function (g) { return g.name.toLowerCase().indexOf(lower) >= 0; })[0];
    if (genre) {
      state.genre = genre.name; resetLimit("album"); applyAllFilters();
      $("albums").scrollIntoView({ behavior: "smooth" }); toast("已按类型筛选：" + genre.name); return;
    }
    var artist = artists.filter(function (a) { return a.name.toLowerCase().indexOf(lower) >= 0; })[0];
    if (artist) { if (state.artist !== artist.name) selectArtist(artist.name); else $("albums").scrollIntoView({ behavior: "smooth" }); toast("已找到艺人：" + artist.name); return; }
    var label = labels.filter(function (l) { return l.name.toLowerCase().indexOf(lower) >= 0; })[0];
    if (label) {
      state.label = label.name; applyAllFilters();
      $("albums").scrollIntoView({ behavior: "smooth" }); toast("已找到厂牌：" + label.name); return;
    }
    var p = posts.filter(function (x) {
      return (x.title || "").toLowerCase().indexOf(lower) >= 0 || (x.artist || "").toLowerCase().indexOf(lower) >= 0;
    })[0];
    if (p) { openModal(p.id); return; }
    var c = catalog.filter(function (x) {
      return (x.album || "").toLowerCase().indexOf(lower) >= 0 || (x.artist || "").toLowerCase().indexOf(lower) >= 0;
    })[0];
    if (c) {
      $("catalogSearch").value = q; state.catalogQuery = lower; state.catalogPage = 1; renderCatalog();
      $("catalog").scrollIntoView({ behavior: "smooth" }); toast("已在完整目录中找到相关条目"); return;
    }
    toast("没有找到与「" + q + "」匹配的内容");
  }

  function initEvents() {
    $("artistSearch").addEventListener("input", function () { resetLimit("artist"); renderArtists(); });
    $("artistMore").addEventListener("click", function () {
      state.expanded.artist = true; state.artistLimit += stepLimit("artist"); renderArtists();
    });
    $("labelSearch").addEventListener("input", function () { resetLimit("label"); renderLabels(); });
    $("labelMore").addEventListener("click", function () {
      state.expanded.label = true; state.labelLimit += stepLimit("label"); renderLabels();
    });
    $("genreSearch").addEventListener("input", function () { resetLimit("genre"); renderGenres(); });
    $("genreMore").addEventListener("click", function () {
      state.expanded.genre = true; state.genreLimit += stepLimit("genre"); renderGenres();
    });
    $("albumMore").addEventListener("click", function () {
      state.expanded.album = true; state.albumLimit += stepLimit("album");
      if (albumChunk < albumChunksTotal) {
        $("albumMore").disabled = true;
        $("albumMore").textContent = "正在载入…";
        loadNextAlbumChunk(function () {
          $("albumMore").disabled = false;
          renderAlbums();
        });
      } else {
        renderAlbums();
      }
    });
    $("catalogSearch").addEventListener("input", function () { state.catalogQuery = this.value.trim(); state.catalogPage = 1; renderCatalog(); });
    var fab = $("clearFilterFab");
    if (fab) fab.addEventListener("click", clearAllFilters);
    var fmtBtn = $("catalogFormatBtn");
    if (fmtBtn) {
      fmtBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        var pop = $("formatPop");
        if (pop.hidden) openFormatPop(); else closeFormatPop();
      });
    }
    var fmtSel = $("catalogFormat");
    if (fmtSel) {
      fmtSel.addEventListener("change", function () {
        setCatalogFormat(this.value);
      });
    }
    /* 点击下拉外部关闭 */
    document.addEventListener("click", function (e) {
      var wrap = $("formatWrap");
      if (wrap && !wrap.contains(e.target)) closeFormatPop();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeFormatPop();
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-close]"), function (el) { el.addEventListener("click", closeModal); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !$("detailModal").hidden) closeModal();
      if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("heroSearch").focus(); }
    });
    $("heroSearchForm").addEventListener("submit", function (e) { e.preventDefault(); globalSearch($("heroSearch").value.trim()); });
    var wechatBtn = $("wechatToggle");
    var wechatPanel = $("wechatPanel");
    if (wechatBtn && wechatPanel) {
      wechatBtn.addEventListener("click", function () {
        var open = wechatPanel.classList.toggle("open");
        wechatBtn.setAttribute("aria-expanded", open ? "true" : "false");
        wechatBtn.innerHTML = open
          ? '收起二维码 <span aria-hidden="true">↓</span>'
          : '关注微信公众号 <span aria-hidden="true">↑</span>';
        if (open) setTimeout(function () { wechatPanel.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, 120);
      });
    }
    var copyBtn = $("copyMail");
    if (copyBtn) {
      copyBtn.addEventListener("click", function () {
        var mail = "ostost@foxmail.com";
        var done = function () { toast("站长邮箱已复制：" + mail); };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(mail).then(done, function () { fallbackCopy(mail, done); });
        } else {
          fallbackCopy(mail, done);
        }
      });
    }
  }
  function fallbackCopy(text, done) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { toast("复制失败，请手动记录邮箱"); }
    document.body.removeChild(ta);
  }

  function applyHash() {
    try {
      var h = location.hash.replace(/^#/, "");
      var params = {};
      h.split("&").forEach(function (pair) {
        var i = pair.indexOf("=");
        if (i > 0) params[pair.slice(0, i)] = decodeURIComponent(pair.slice(i + 1).replace(/\+/g, " "));
      });
      var changed = false;
      if (params.artist && artists.some(function (a) { return a.name === params.artist; })) { state.artist = params.artist; changed = true; }
      if (params.label && labels.some(function (l) { return l.name === params.label; })) { state.label = params.label; changed = true; }
      if (params.genre && genres.some(function (g) { return g.name === params.genre; })) { state.genre = params.genre; changed = true; }
      if (params.tags) {
        state.tags = params.tags.split(",").map(function (t) { return t.trim(); })
          .filter(function (t) { return tagCounts[t]; });
        changed = changed || state.tags.length > 0;
      }
      if (changed) {
        resetLimit("album");
        renderArtists(); applyAllFilters();
      }
    } catch (e) {}
  }

  function applyViewportLimits() {
    ["artist", "album", "label", "genre"].forEach(function (key) {
      if (!state.expanded[key]) resetLimit(key);
    });
  }

  var resizeTimer;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      applyViewportLimits();
      renderArtists(); renderLabels(); renderGenres(); renderAlbums();
    }, 180);
  });

  window.SSOST_ON_CATALOG = function (items) {
    catalog = items || [];
    catalogLoaded = catalog.length > 0;
    buildFormats();
    renderCatalog();
  };

  function boot() {
    initTheme();
    applyViewportLimits();
    document.body.classList.remove("is-loading");
    if (!posts.length && !catalog.length) {
      /* 数据没到位：给出可重试的友好提示，而不是开发者文案 */
      var tip = $("bootTip");
      if (tip) {
        tip.classList.add("boot-error");
        var msg = $("bootMsg");
        if (msg) msg.innerHTML = '数据没有加载成功，请检查网络后重试。<br><a href="" id="bootRetry2" style="color:var(--gold)">重新加载页面</a>';
        var r2 = document.getElementById("bootRetry2");
        if (r2) r2.addEventListener("click", function (e) { e.preventDefault(); location.reload(); });
        tip.style.opacity = "1";
        tip.style.visibility = "visible";
        tip.style.pointerEvents = "auto";
      }
      $("albumGrid").innerHTML = '<div class="album-empty">数据加载中，请稍候…</div>';
      $("artistGrid").innerHTML = '<div class="artist-empty">数据加载中，请稍候…</div>';
      return;
    }
    buildArtists(); buildLabels(); buildTags(); buildGenres(); buildFormats();
    initStats(); renderLetters(); renderArtists(); renderLabels(); renderFilters();
    renderGenres(); renderAlbums(); updateAlbumsHint();
    renderCatalog(); initEvents(); applyHash();
  }

  boot();
})();

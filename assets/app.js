/* 搜搜原声 SSOST · 站点交互 */
(function () {
  "use strict";

  var DATA = window.SSOST_DATA || { posts: [], catalog: [], meta: {} };
  var posts = window.SSOST_ALBUMS || [];
  /* 合集类标签的专辑已内联在 site.js（数量少、散落在靠后分片），
     先并入 posts 供筛选使用；后面分片加载时 dedupeAlbums 会去掉重复。 */
  var sparsePosts = (DATA.sparseTagPosts || []).slice();
  posts = posts.concat(sparsePosts);
  var seenPostIds = Object.create(null);
  posts = posts.filter(function (p) {
    if (!p || !p.id) return false;
    var key = p.id + "|" + (p.no || "") + "|" + (p.title || "");
    if (seenPostIds[key]) return false;
    seenPostIds[key] = 1;
    return true;
  });
  var catalog = window.SSOST_CATALOG || [];
  var catalogLoaded = catalog.length > 0;
  var albumChunk = 1;          /* 已加载的专辑分片数 */
  var albumChunksTotal = (DATA.meta && DATA.meta.albumChunks) || 1;
  var albumsLoading = false;
  var allChunksLoading = false;   /* 筛选后后台并行补齐全部分片中；此时 posts 只是首屏数据 */
  var ARTIST_LETTERS = DATA.artistLetters || {};
  var LETTER_BY_ARTIST = {};
  (DATA.artists || []).forEach(function (a) { if (a.letter) LETTER_BY_ARTIST[a.name] = a.letter; });
  var ARTIST_ALIASES = DATA.artistAliases || {};
  var DETAILS = window.SSOST_DETAILS || null;
  var DETAIL_FILES = window.SSOST_DETAIL_FILES || null;   /* id → 内容哈希 */
  var detailFileRequested = false;
  var detailFileCallbacks = [];
  var detailCache = Object.create(null);                 /* 已加载的专辑详情 */
  var detailsRequested = false;
  var detailsFailed = false;
  var detailsCallbacks = [];
  var modalToken = 0;
  /* 弹窗打开期间暂停背景封面懒加载：封面图与详情分片同域，
     背景几十张图会把详情分片挤到连接队尾，导致曲目一直转圈。 */
  var modalOpen = false;

  function flushDetailFileCallbacks() {
    var queue = detailFileCallbacks;
    detailFileCallbacks = [];
    queue.forEach(function (cb) { cb(); });
  }

  /* 加载 id→哈希 映射（很小，约 20KB），只需一次 */
  function loadDetailIndex(cb) {
    /* 首页空闲时可能已预取过 index.js，直接复用，省一次往返 */
    if (DETAIL_FILES || window.SSOST_DETAIL_FILES) {
      DETAIL_FILES = DETAIL_FILES || window.SSOST_DETAIL_FILES;
      cb(); return;
    }
    detailFileCallbacks.push(cb);
    if (detailFileRequested) return;
    detailFileRequested = true;
    var s = document.createElement("script");
    s.src = "data/details/index.js";
    s.onload = function () {
      DETAIL_FILES = window.SSOST_DETAIL_FILES || {};
      flushDetailFileCallbacks();
    };
    s.onerror = function () {
      DETAIL_FILES = {};
      flushDetailFileCallbacks();
    };
    document.head.appendChild(s);
  }

  /* 兜底：整份 details.js（仅在小文件加载失败时才下载） */
  function loadDetailsFallback(cb) {
    if (DETAILS) { cb(); return; }
    detailsCallbacks.push(cb);
    if (detailsRequested) return;
    detailsRequested = true;
    var s = document.createElement("script");
    s.src = "data/details.js";
    s.onload = function () {
      DETAILS = window.SSOST_DETAILS || {};
      flushDetailsCallbacks();
    };
    s.onerror = function () {
      DETAILS = {};
      detailsFailed = true;
      flushDetailsCallbacks();
    };
    document.head.appendChild(s);
  }

  /* 优先按 ID 加载单张详情小文件；失败则回退整份 details.js。
     同一 id 只加载一次，结果缓存；连点多张互不阻塞。 */
  function loadDetail(id, cb) {
    id = String(id || "");
    if (!id) { cb(); return; }
    if (detailCache[id]) { cb(); return; }
    loadDetailIndex(function () {
      var hash = DETAIL_FILES && DETAIL_FILES[id];
      if (!hash) { loadDetailsFallback(cb); return; }
      var s = document.createElement("script");
      s.src = "data/details/" + id + "." + hash + ".js";
      s.onload = function () {
        var one = window.SSOST_DETAIL_ONE || {};
        detailCache[id] = one[id] || {};
        if (!DETAILS) DETAILS = Object.create(null);
        DETAILS[id] = detailCache[id];
        cb();
      };
      s.onerror = function () {
        /* 小文件失败（数据未生成/网络抖动）→ 回退整份兜底 */
        loadDetailsFallback(cb);
      };
      document.head.appendChild(s);
    });
  }

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };

  var SKIP_ARTIST = /^(原声带|韩国原声带|华语原声带|日本原声带|欧美原声带|原声音乐|Soundtracks?|群星|华语群星|韩国群星|日本群星|欧美群星|电视剧原声带|电影原声带|电视原声|电影原声)$/i;
  /* 合集类标签：专辑已内联在 site.js，筛选时无需下载专辑分片 */
  var SPARSE_TAGS = ["Collection", "Artist", "Label", "SoundEffect"];

  /* 论坛发帖标签：严格按论坛 slug 与用户指定分组 */
  var TAG_GROUPS = [
    { name: "地区", tags: ["Chinese", "Japanese&Korean", "Europe&America", "HongKong&Taiwan", "Others"] },
    { name: "音质", tags: ["Lossy", "Lossless", "hi-res", "dsd", "itunes"] },
    { name: "题材", tags: ["Movies&TV", "Animation", "game", "Documentary", "Stage", "EPIC", "Assorted", "VIP"] },
    /* 合集子标签：论坛里艺人/厂牌/音效是「合集」的子标签，作为独立维度放在题材之后 */
    { name: "合集", tags: ["Collection", "Artist", "Label", "SoundEffect"] }
  ];
  var TAG_LABEL = {
    "Chinese": "华语", "Japanese&Korean": "日韩", "Europe&America": "欧美", "HongKong&Taiwan": "港台", "Others": "其他",
    "Lossy": "有损", "Lossless": "无损", "hi-res": "Hi-Res", "dsd": "DSD", "itunes": "iTunes",
    "Movies&TV": "影视", "Animation": "动画", "game": "游戏", "Documentary": "纪录片", "Stage": "舞台",
    "EPIC": "史诗", "Assorted": "精选", "VIP": "VIP",
    /* 合集子标签；Ultimate-VIP(至尊) 展示上归到 VIP，不单列 */
    "Collection": "合集", "Artist": "艺人", "Label": "厂牌", "SoundEffect": "音效", "Ultimate-VIP": "VIP"
  };
  function tlabel(tag) { return TAG_LABEL[tag] || tag; }

  /* 类型英文译名：仅纯中文类型需要补齐，确保与已有中英混排写法统一 */
  var GENRE_EN = {
    "剧情": "Drama", "爱情": "Romance", "喜剧": "Comedy", "奇幻": "Fantasy",
    "古装": "Costume", "历史": "History", "悬疑": "Suspense", "犯罪": "Crime",
    "游戏": "Game", "横版过关": "Platformer", "惊悚": "Thriller", "运动": "Sports",
    "动作": "Action", "动画": "Animation", "家庭": "Family", "儿童": "Children",
    "科幻": "Sci-Fi", "冒险": "Adventure", "武侠": "Wuxia", "传记": "Biography",
    "战争": "War", "精选集": "Compilation", "模拟": "Simulation", "车辆战斗": "Vehicle Combat",
    "恐怖": "Horror", "纪录片": "Documentary", "音乐": "Music", "独立": "Indie",
    "策略": "Strategy", "大型多人在线": "MMORPG", "即时战略": "RTS", "影视": "Film TV",
    "动漫": "Anime", "情色": "Erotic", "同性": "LGBTQ", "第一人称射击": "FPS",
    "灾难": "Disaster", "乱斗": "Brawl", "清版": "Beat Em Up", "角色扮演": "RPG",
    "文字冒险": "Text Adventure", "益智": "Puzzle", "射击": "Shooter", "音乐剧": "Musical",
    "歌舞": "Song Dance", "格斗": "Fighting", "摇滚": "Rock", "蓝调": "Blues",
    "爵士": "Jazz", "配乐": "Score", "西部": "Western", "教育": "Education",
    "剧情片": "Drama Film", "精选": "Compilation", "说唱": "Rap", "合集": "Collection",
    "短片": "Short Film", "伦理": "Ethics", "话剧": "Stage Play", "精选辑": "Compilation",
    "音乐广播剧": "Audio Drama", "动作冒险": "Action Adventure", "竞速": "Racing",
    "舞台": "Stage", "实景演出": "Live Show", "史诗": "Epic", "舞台与银幕": "Stage Screen",
    "电子角色扮演游戏": "Electronic RPG", "冒险游戏": "Adventure Game", "动作游戏": "Action Game",
    "独立游戏": "Indie Game", "古装、爱情、战争": "Costume Romance War",
    "古装、浪漫、爱情": "Costume Romance Love"
  };
  var genreNormCache = {};
  /* 统一为「中文English」无空格形式：已有的中英写法去空格，纯中文查表补英文 */
  function normalizeGenre(name) {
    name = String(name || "").trim();
    if (!name) return name;
    if (genreNormCache[name]) return genreNormCache[name];
    var out = name;
    var m = name.match(/^([\u4e00-\u9fff]+)(.*)$/);
    if (m) {
      var cn = m[1], en = (m[2] || "").trim();
      if (en && /^[A-Za-z0-9.\- &']+$/.test(en)) out = cn + en;
      else if (!en || /^[、，,\s]+$/.test(en)) out = GENRE_EN[cn] ? cn + GENRE_EN[cn] : cn;
      else out = GENRE_EN[name] ? name + GENRE_EN[name] : name;
    }
    genreNormCache[name] = out;
    return out;
  }
  /* 首字方块取英文首字母，无英文时回退中文首字 */
  function genreInitial(name) {
    var m = String(name).match(/[A-Za-z]/);
    return m ? m[0].toUpperCase() : String(name).charAt(0).toUpperCase();
  }

  var state = {
    artist: "", label: "", tags: [], letter: "", genre: "", albumQuery: "",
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
  /* 读取专辑网格当前实际列数（auto-fill 会随窗口宽度变化）。
     grid-template-columns 的计算值是若干像素宽，用空格分隔，个数即列数。 */
  function albumCols() {
    var grid = $("albumGrid");
    if (!grid || !window.getComputedStyle) return 4;
    var cols = window.getComputedStyle(grid).gridTemplateColumns || "";
    var n = cols.trim() ? cols.trim().split(/\s+/).length : 0;
    return n > 0 ? n : 4;
  }
  function stepLimit(key) {
    /* 新碟「加载更多」每次只加 2 行：手机 2 列→4 张，电脑按当前列数×2。
       其余列表保持原步长不变。 */
    if (key === "album") return isMobile() ? MOBILE_COLS * 2 : albumCols() * 2;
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
    if (saved !== "light" && saved !== "dark") {
      saved = (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) ? "light" : "dark";
    }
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
  var artists = [], labels = [], genres = [], tagCounts = {}, genreAlias = {};

  /* 厂牌可能是多家并列（如「㈜블렌딩, ㈜싱크팝」）：
     优先取 labels 多值列表，旧数据回退到单个 label 字段。 */
  function labelListOf(p) {
    if (!p) return [];
    var list = p.labels && p.labels.length ? p.labels : [];
    if (!list.length) {
      var single = String(p.label || "").trim();
      list = single ? [single] : [];
    }
    return list.map(function (s) { return String(s).trim(); }).filter(Boolean);
  }

  function buildArtists() {
    // 构建期已算好艺人索引（更小、更快），没有时才回退到运行时统计
    if (DATA.artists && DATA.artists.length) {
      artists = DATA.artists.map(function (a) { return { name: a.name, count: a.count }; });
      return;
    }
    var map = {};
    function add(name, no, item) {
      name = String(name || "").trim();
      if (!name || SKIP_ARTIST.test(name)) return;
      if (!map[name]) map[name] = { name: name, nos: {}, items: [] };
      map[name].nos[String(no)] = 1;  /* 按专辑编号去重，避免 posts/catalog 双计 */
      map[name].items.push(item);
    }
    posts.forEach(function (p) {
      var list = p.artists && p.artists.length ? p.artists : [p.artist];
      var no = p.no || p.id;
      list.forEach(function (a) {
        add(a, no, { kind: "post", id: p.id, title: p.title, cover: p.cover, year: p.year, url: p.url });
      });
    });
    catalog.forEach(function (c) {
      var names = (c.artists && c.artists.length) ? c.artists : (c.artist ? [c.artist] : []);
      names.forEach(function (n) {
        add(n, c.no, { kind: "catalog", no: c.no, title: c.album, english: c.english, format: c.format, url: c.url });
      });
    });
    Object.keys(map).forEach(function (k) { map[k].count = Object.keys(map[k].nos).length; });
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
        labelListOf(p).forEach(function (name) {
          map[name] = (map[name] || 0) + 1;
        });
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
    /* 归一化并合并同义类型：动作 / 动作 Action / 动作Action 归为一个 */
    var merged = {}, alias = {};
    Object.keys(map).forEach(function (k) {
      var norm = normalizeGenre(k);
      alias[k] = norm;
      merged[norm] = (merged[norm] || 0) + map[k];
    });
    genreAlias = alias;
    genres = Object.keys(merged).map(function (k) {
      return { name: k, count: merged[k], initial: genreInitial(k) };
    }).sort(function (a, b) { return b.count - a.count || a.name.localeCompare(b.name, "zh"); });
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
  /* 清除全部筛选条件（新碟 / 艺人字母 / 厂牌 / 类型 / 目录格式 / 搜索框） */
  function clearAllFilters() {
    state.artist = ""; state.label = ""; state.tags = []; state.genre = ""; state.albumQuery = "";
    state.letter = ""; state.catalogFormat = ""; state.catalogQuery = ""; state.catalogPage = 1;
    ["heroSearch", "artistSearch", "labelSearch", "genreSearch", "catalogSearch"].forEach(function (id) {
      var el = $(id);
      if (el) el.value = "";
    });
    resetLimit("album");
    renderLetters();
    renderFormatPop();
    applyAllFilters();
    renderCatalog();
    toast("已清除全部筛选");
  }

  /* 右下角浮动「清除筛选」按钮：仅在有筛选条件时显示 */
  function syncClearFab() {
    var fab = $("clearFilterFab");
    if (!fab) return;
    var active = !!(state.artist || state.label || state.tags.length || state.genre || state.albumQuery ||
      state.letter || state.catalogFormat || state.catalogQuery);
    fab.hidden = !active;
  }

  var suppressHash = false;   /* 由 hash 恢复筛选时抑制回写，避免产生循环历史记录 */
  function writeHash() {
    if (suppressHash) return;
    var parts = [];
    if (state.artist) parts.push("artist=" + encodeURIComponent(state.artist));
    if (state.label) parts.push("label=" + encodeURIComponent(state.label));
    if (state.tags.length) parts.push("tags=" + encodeURIComponent(state.tags.join(",")));
    if (state.genre) parts.push("genre=" + encodeURIComponent(state.genre));
    if (state.albumQuery) parts.push("q=" + encodeURIComponent(state.albumQuery));
    /* 无筛选时用不带 hash 的地址（logo 的 #top 是导航锚点，不能代表清空筛选） */
    var targetHash = parts.length ? "#" + parts.join("&") : "";
    try {
      /* pushState 让用户主动筛选进入历史，浏览器后退可逐步恢复 */
      if (location.hash !== targetHash) {
        history.pushState(null, "", targetHash ? location.pathname + location.search + targetHash
          : location.pathname + location.search);
      }
    } catch (e) {}
  }
  function renderFilterViews() {
    renderArtists(); renderLabels(); renderFilters(); renderGenres();
    renderAlbums(); updateAlbumsHint();
    syncClearFab();
  }
  function applyAllFilters() {
    writeHash();
    var filtering = state.artist || state.label || state.tags.length || state.genre || state.albumQuery;
    /* 合集类标签的专辑已全部内联在首屏，点它们无需下分片；
       否则筛选会触发 6 片下载，占满连接把随后点开的曲目挤到最后。 */
    var onlySparseTags = state.tags.length && !state.artist && !state.label && !state.genre && !state.albumQuery &&
      state.tags.every(function (t) { return SPARSE_TAGS.indexOf(t) >= 0; });
    var needBackfill = filtering && !onlySparseTags && albumChunk < albumChunksTotal && !albumsLoading;
    /* 先标记后台补片，再立即渲染：这样首次渲染就显示「正在载入…」，
       不会先闪一下按首屏分片算出的错误数字（如「还有 0 张」）。
       渲染本身仍用已加载分片即时反馈，补齐后再统一重渲染。 */
    if (needBackfill) allChunksLoading = true;
    renderFilterViews();
    if (needBackfill) loadAllAlbumChunks(renderFilterViews);
  }
  /* 并行补齐所有剩余专辑分片：一次并发请求全部，避免串行累加 RTT。
     原实现逐片串行下载（6 片 = 6 次往返），慢网下首次筛选要等几十秒。
     用 async=false 让脚本按插入顺序执行，保持列表顺序与串行版一致。 */
  function loadAllAlbumChunks(cb) {
    if (albumChunk >= albumChunksTotal) { if (cb) cb(); return; }
    albumsLoading = true;
    allChunksLoading = true;
    var total = albumChunksTotal - albumChunk;
    var done = 0;
    var firstFailed = -1;
    for (var n = albumChunk; n < albumChunksTotal; n++) {
      (function (idx) {
        var s = document.createElement("script");
        s.src = "data/albums" + idx + ".js";
        s.async = false;   /* 并行下载、按序执行，专辑顺序不变 */
        s.onload = function () { if (++done === total) finish(); };
        s.onerror = function () {
          if (firstFailed < 0 || idx < firstFailed) firstFailed = idx;
          if (++done === total) finish();
        };
        document.head.appendChild(s);
      })(n);
    }
    albumChunk = albumChunksTotal;   /* 立即占位，避免重复触发 */
    function finish() {
      posts = dedupeAlbums(window.SSOST_ALBUMS || posts);
      albumChunk = firstFailed >= 0 ? firstFailed : albumChunksTotal;  /* 失败留待下次重试 */
      albumsLoading = false;
      allChunksLoading = false;
      if (cb) cb();
    }
  }
  function selectArtist(name) {
    state.artist = state.artist === name ? "" : name;
    state.albumQuery = "";
    resetLimit("album");
    applyAllFilters();
    if (state.artist) { toast("已筛选艺人：" + state.artist); $("albums").scrollIntoView({ behavior: "smooth" }); }
  }
  function toggleTag(tag, silent) {
    var i = state.tags.indexOf(tag);
    if (i >= 0) state.tags.splice(i, 1); else state.tags.push(tag);
    state.albumQuery = "";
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
        state.albumQuery = "";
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
    var isLetter = /^[a-z]$/.test(q) ? q : "";  /* 单个字母 = 首字母检索 */
    var list = genres.filter(function (g) {
      if (!q) return true;
      if (isLetter) return g.initial.toLowerCase() === isLetter;      /* 英文首字母 */
      if (g.name.toLowerCase().indexOf(q) >= 0) return true;          /* 名称包含（中文/完整英文） */
      if (g.name.charAt(0) === q) return true;                         /* 中文首字 */
      return false;
    });
    var shown = list.slice(0, state.genreLimit);
    var html = shown.map(function (g) {
      return '<button type="button" class="chip-card' + (state.genre === g.name ? " active" : "") + '" data-genre="' + esc(g.name) + '" title="点击筛选，再次点击取消">' +
        '<span class="chip-ico">' + esc(g.initial) + '</span>' +
        '<span class="chip-txt"><span class="chip-name" title="' + esc(g.name) + '">' + esc(g.name) + '</span>' +
        '<span class="chip-num">' + g.count + " 张专辑</span></span></button>";
    }).join("");
    $("genreGrid").innerHTML = list.length ? html : '<div class="artist-empty">没有匹配的类型</div>';
    Array.prototype.forEach.call($("genreGrid").querySelectorAll(".chip-card"), function (card) {
      card.addEventListener("click", function () {
        var g = card.getAttribute("data-genre");
        state.genre = state.genre === g ? "" : g;
        state.albumQuery = "";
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
      if (state.label && labelListOf(p).indexOf(state.label) === -1) return false;
      if (state.genre) {
        var gs = p.genres || [];
        if (gs.indexOf(state.genre) === -1 && !gs.some(function (g) { return normalizeGenre(g) === state.genre; })) return false;
      }
      for (var i = 0; i < state.tags.length; i++) {
        if ((p.tags || []).indexOf(state.tags[i]) === -1) return false;
      }
      if (state.albumQuery) {
        var q = state.albumQuery.toLowerCase();
        var names = (p.artists && p.artists.length) ? p.artists.join(" ") : (p.artist || "");
        if ((p.title || "").toLowerCase().indexOf(q) === -1 &&
            String(names).toLowerCase().indexOf(q) === -1) return false;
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
        /* 弹窗打开时：先不发起背景封面的请求，把连接让给详情分片。
           保留观察（不 unobserve），关闭弹窗后会重新触发加载。 */
        if (modalOpen && !img.closest("#detailModal")) return;
        var src = img.getAttribute("data-src");
        if (src) { img.src = src; img.removeAttribute("data-src"); armCoverWatchdog(img); }
        coverObserver.unobserve(img);
      });
    }, { rootMargin: "400px 0px" });
    return coverObserver;
  }
  /* 封面走 jsDelivr CDN：绕开中国→GitHub 跨境链路（实测失败率 25%→5%、耗时降约 3 倍）。
     数据里 cover 仍是相对路径 assets/covers/xxx.jpg，只在渲染时拼 CDN 前缀，
     所以增量/全量抓取、数据文件都无需改动。失败时三级回退，杜绝"半天加载不出来"。 */
  var COVER_CDN = "https://cdn.jsdelivr.net/gh/ssost/ssost.github.io@master/";
  var COVER_CDN_ALT = "https://gcore.jsdelivr.net/gh/ssost/ssost.github.io@master/";
  /* 网易云 / QQ 音乐封面放行直链（不本地化），只在渲染时补齐缩略尺寸：
     网易补 param=240y240，QQ 音乐把 T002R800x800M 换成 T002R300x300M。
     规则与 tools/fetch_posts.py 的 direct_cover_url() 保持一致，旧数据也立即生效。 */
  var NETEASE_PARAM = "param=240y240";
  var QQ_COVER_SIZE = "300x300";
  function normalizeRemoteCover(url) {
    var m = /^https?:\/\/([^\/:?#]+)/i.exec(url);
    if (!m) return url;
    var host = m[1].toLowerCase();
    if (host === "music.126.net" || /\.music\.126\.net$/.test(host)) {
      /* 原帖自带 ?param=800y800 等尺寸也统一替换为 240y240，没有则补上 */
      if (/[?&]param=/i.test(url)) {
        return url.replace(/([?&])param=[^&#]*/i, function (all, sep) { return sep + NETEASE_PARAM; });
      }
      return url + (url.indexOf("?") >= 0 ? "&" : "?") + NETEASE_PARAM;
    }
    if (host === "y.gtimg.cn" || /\.gtimg\.cn$/.test(host)) {
      return url.replace(/(\/music\/photo_new\/T002R)\d+x\d+(M)/, function (all, head, tail) {
        return head + QQ_COVER_SIZE + tail;
      });
    }
    return url;
  }
  function cdnCover(origin) {
    if (!origin) return origin;
    if (/^https?:\/\//i.test(origin)) return normalizeRemoteCover(origin);   /* 外链直链只规整尺寸，不拼本站 CDN 前缀 */
    return COVER_CDN + origin.replace(/^\.?\//, "");
  }

  /* 封面加载失败三级回退：jsDelivr 主节点 → gcore 备用节点 → GitHub 原图 → 文字占位。
     每一级都是不同域名，天然绕过失败缓存，无需时间戳。
     onFinalFail：可选，三级都失败时的自定义收尾（首页悬浮图用，默认走占位逻辑）。 */
  /* 封面加载看门狗：请求挂起(pending)时既不 load 也不 error，
     而三级回退只挂在 onerror 上，于是图片会永久停在灰块。
     给每次 src 赋值挂一个超时定时器，超时仍未完成则主动推进回退。
     正常 load 时立即清除定时器，不干扰成功加载。 */
  var COVER_TIMEOUT_MS = 8000;
  function clearCoverWatchdog(img) {
    if (img._coverTimer) { clearTimeout(img._coverTimer); img._coverTimer = null; }
  }
  function armCoverWatchdog(img) {
    clearCoverWatchdog(img);
    if (!img._wdLoadBound) {
      img.addEventListener("load", function () { clearCoverWatchdog(img); });  /* 闭包捕获 img：直接传函数会收到 Event 对象 */
      img._wdLoadBound = true;
    }
    img._coverTimer = setTimeout(function () {
      img._coverTimer = null;
      if (!img.complete || img.naturalWidth === 0) coverRetry(img);  /* 挂起 → 主动推进下一级 */
    }, COVER_TIMEOUT_MS);
  }
  function coverRetry(img, onFinalFail) {
    clearCoverWatchdog(img);
    var origin = img.getAttribute("data-origin") || "";
    /* 外链封面（网易云 / QQ 音乐直链）：CDN 三级回退只对站内相对路径有效，
       对绝对地址会拼出 .../https://... 的错地址。先按规整后的直链重试一次，仍失败再走占位。 */
    if (/^https?:\/\//i.test(origin)) {
      if (!img.getAttribute("data-ext-retry")) {
        img.setAttribute("data-ext-retry", "1");
        setTimeout(function () {
          img.style.display = "";
          img.src = normalizeRemoteCover(origin);
          armCoverWatchdog(img);
        }, 800);
        return;
      }
      if (typeof onFinalFail === "function") { onFinalFail(img); return; }
      img.style.display = "none";
      var fbExt = img.nextElementSibling;
      if (fbExt && fbExt.classList.contains("cover-fallback")) fbExt.style.display = "grid";
      return;
    }
    var level = parseInt(img.getAttribute("data-cdn-level") || "0", 10) || 0;
    var rel = origin.replace(/^\.?\//, "");
    if (level === 0 && origin) {
      img.setAttribute("data-cdn-level", "1");
      img.src = COVER_CDN_ALT + rel;
      armCoverWatchdog(img);
      return;
    }
    if (level === 1 && origin) {
      img.setAttribute("data-cdn-level", "2");
      img.src = origin;                 /* 回退到 GitHub Pages 同域原图 */
      armCoverWatchdog(img);
      return;
    }
    if (typeof onFinalFail === "function") { onFinalFail(img); return; }
    img.style.display = "none";
    var fb = img.nextElementSibling;
    if (fb && fb.classList.contains("cover-fallback")) fb.style.display = "grid";
  }
  window.SSOST_COVER_RETRY = coverRetry;

  function coverHtml(item) {
    var fallback = '<div class="cover-fallback" style="display:none">' + esc((item.artist || "原声").slice(0, 8)) + "</div>";
    if (item.cover) {
      return '<img data-src="' + esc(cdnCover(item.cover)) + '" data-origin="' + esc(item.cover) + '" alt="" decoding="async" onerror="window.SSOST_COVER_RETRY(this)">' + fallback;
    }
    return '<div class="cover-fallback">原声<br>收藏</div>';
  }
  function bindCovers(root) {
    var scope = root || document;
    /* 重新渲染前，先解除该容器内旧节点（含已完成懒加载的图片）的观察，避免内存持续增长 */
    if (coverObserver) {
      Array.prototype.forEach.call(scope.querySelectorAll("img"), function (old) {
        coverObserver.unobserve(old);
      });
    }
    var imgs = scope.querySelectorAll("img[data-src]");
    if (!imgs.length) return;
    var io = ensureCoverObserver();
    if (!io) {
      Array.prototype.forEach.call(imgs, function (img) {
        img.src = img.getAttribute("data-src");
        img.removeAttribute("data-src");
        armCoverWatchdog(img);
      });
      return;
    }
    Array.prototype.forEach.call(imgs, function (img) { io.observe(img); });
  }
  function albumBadge(p) {
    var tags = (p.tags || []).map(tlabel);
    return tags.length ? tags.join(" · ") : "OST";
  }
  function albumCardHtml(p) {
    var badge = albumBadge(p);
    return '<article class="album-card" data-id="' + esc(p.id) + '">' +
      '<div class="album-cover">' + coverHtml(p) + '<span class="album-badge" title="' + esc(badge) + '">' + esc(badge) + "</span></div>" +
      '<div class="album-body"><div class="album-title">' + esc(p.title) + "</div>" +
      '<div class="album-artist">' + esc(p.artist || "原声带") + "</div>" +
      '<div class="album-meta"><span>' + esc(p.year || p.release || "—") + "</span><span>" + esc(labelListOf(p).join(" / ") || "—") + "</span></div></div></article>";
  }
  /* append=true：只在网格末尾追加新卡片，不重建已加载的卡片。
     手机端点「加载更多」时，上方封面已加载完成；若整块 innerHTML 重建，
     所有 <img> 会被销毁重建、重新走懒加载，表现为「封面刷新一次全没了」。
     增量追加保留已有 img 节点，只给新增卡片绑定事件与懒加载。 */
  function bindAlbumCards(cards) {
    Array.prototype.forEach.call(cards, function (card) {
      card.addEventListener("click", function () { openModal(card.getAttribute("data-id")); });
    });
  }
  /* 只观察给定卡片里的 data-src 图片；已有的已加载图片不动，避免重复请求 */
  function observeCardCovers(cards) {
    Array.prototype.forEach.call(cards, function (card) {
      Array.prototype.forEach.call(card.querySelectorAll("img[data-src]"), function (img) {
        if (coverObserver) coverObserver.observe(img);
        else {
          /* 无 IntersectionObserver 时直接兜底加载 */
          img.src = img.getAttribute("data-src");
          img.removeAttribute("data-src");
          armCoverWatchdog(img);
        }
      });
    });
  }
  /* 「加载更多」按钮状态：后台补分片期间不显示数字。
     此时 posts 只含首屏分片，数字会算成 0（如纪录片统计 20 张、首屏只命中 2 张），
     是错误提示；统一显示载入状态，补齐后由 renderFilterViews 重渲染出正确数字。 */
  function setAlbumMore(mode, remaining) {
    var btn = $("albumMore");
    if (mode === "loading") {
      btn.hidden = false;
      btn.disabled = true;
      btn.innerHTML = "正在载入全部专辑…";
    } else if (mode === "retry") {
      /* 分片下载失败：仍有未载入数据，点按钮可重试，不显示误导性的 0 张 */
      btn.hidden = false;
      btn.disabled = false;
      btn.innerHTML = "继续加载专辑（部分分片未载入） <span aria-hidden=\"true\">↓</span>";
    } else if (mode === "none") {
      btn.hidden = true;
      btn.disabled = false;
    } else {
      btn.hidden = false;
      btn.disabled = false;
      btn.innerHTML = "加载更多专辑（还有 " + Math.max(0, remaining) + " 张） <span aria-hidden=\"true\">↓</span>";
    }
  }
  function renderAlbums(append) {
    var list = filteredPosts();
    /* 顶部搜索命中多张时，直接在新碟栏里全部列出，不用再点「加载更多」 */
    if (state.albumQuery && list.length > state.albumLimit) state.albumLimit = list.length;
    var grid = $("albumGrid");
    var shown = list.slice(0, state.albumLimit);
    if (!shown.length) {
      var pending = albumChunk < albumChunksTotal || albumsLoading;
      grid.innerHTML = pending
        ? '<div class="album-empty">正在载入专辑列表…</div>'
        : '<div class="album-empty">当前条件下没有专辑，试试清除筛选</div>';
      if (allChunksLoading) setAlbumMore("loading");
      else setAlbumMore("none");
      return;
    }
    if (append && grid.querySelector(".album-card")) {
      /* 追加模式：仅渲染本次新增的尾部卡片，保留上方已加载封面 */
      var existing = grid.querySelectorAll(".album-card");
      var oldCount = existing.length;
      if (oldCount < shown.length) {
        var added = shown.slice(oldCount);
        var frag = document.createDocumentFragment();
        added.forEach(function (p) {
          var wrap = document.createElement("div");
          wrap.innerHTML = albumCardHtml(p);
          while (wrap.firstChild) frag.appendChild(wrap.firstChild);
        });
        grid.appendChild(frag);
        var newCards = Array.prototype.slice.call(grid.querySelectorAll(".album-card"), oldCount);
        bindAlbumCards(newCards);
        observeCardCovers(newCards);
      }
    } else {
      /* 全量重建：筛选 / 搜索 / 首屏等场景 */
      grid.innerHTML = shown.map(albumCardHtml).join("");
      bindAlbumCards(grid.querySelectorAll(".album-card"));
      bindCovers(grid);   /* 统一重绑封面懒加载（内部会先 unobserve 旧节点） */
    }
    if (allChunksLoading) { setAlbumMore("loading"); return; }
    /* 无筛选/无搜索时，「还有 N 张」按全站总数算，不按已下载分片算。
       否则点一次「加载更多」会下载 200 张但只多显示 8 张，N 反而从 192 跳到 380。
       筛选/搜索时用已加载列表长度（此时分片已补齐，数字本来就是准的）。 */
    var total = list.length;
    if (!state.artist && !state.label && !state.genre && !state.tags.length && !state.albumQuery) {
      var fullCount = (DATA.meta && DATA.meta.postCount) || 0;
      if (fullCount > total) total = fullCount;
    }
    var remaining = total - shown.length;
    if (remaining > 0) setAlbumMore("more", remaining);
    else if (albumChunk < albumChunksTotal) setAlbumMore("retry");
    else setAlbumMore("none");
  }
  function updateAlbumsHint() {
    var bits = [];
    if (state.artist) bits.push("艺人 " + esc(state.artist));
    if (state.label) bits.push("厂牌 " + esc(state.label));
    if (state.genre) bits.push("类型 " + esc(state.genre));
    if (state.albumQuery) bits.push("搜索「" + esc(state.albumQuery) + "」");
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
  var lastFocused = null;
  function focusableInModal() {
    var card = $("detailModal").querySelector(".modal-card");
    if (!card) return [];
    return Array.prototype.filter.call(
      card.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])'),
      function (el) { return !el.hidden && el.offsetParent !== null; }
    );
  }
  function openModal(id) {
    var p = posts.filter(function (x) { return x.id === id; })[0];
    if (!p) return;
    /* 每次打开递增令牌：详情异步到达时只渲染最后一次点击的专辑 */
    var token = ++modalToken;
    lastFocused = document.activeElement;
    /* 打开弹窗即冻结背景封面加载：封面与详情分片同域，若此时仍在拉几十张图，
       详情分片会被挤到连接队尾，曲目迟迟出不来。关闭后由 resumePausedCovers 恢复。 */
    modalOpen = true;
    /* 先用专辑基础数据渲染骨架（封面 / 艺人 / 厂牌 / 格式 / 类型等），
       避免详情未到时弹窗一片空白；详情字段随后异步补齐。 */
    renderModalSkeleton(p);
    $("detailModal").hidden = false;
    document.body.style.overflow = "hidden";
    /* 焦点移入弹窗，Tab 在弹窗内循环（焦点陷阱），关闭后归还焦点 */
    var first = focusableInModal()[0];
    if (first) first.focus();
    /* 详情字段（曲目 / 完整标题 / 网盘）首次点开时按 ID 按需加载；
       已缓存的专辑直接渲染，不再重复下载。 */
    if (!detailCache[String(p.id || "")]) {
      loadDetail(p.id, function () {
        if (token !== modalToken || $("detailModal").hidden) return;
        renderModal(p);
      });
      return;
    }
    renderModal(p);
  }

  /* 弹窗内可点击筛选值：点击后关闭弹窗、应用筛选并滚动到新碟区。
     type 支持 artist / label / genre，与页面筛选状态对应。 */
  function filterLinkHtml(type, value) {
    var name = String(value == null ? "" : value).trim();
    if (!name) return "";
    return '<button type="button" class="meta-filter" data-filter-type="' + type +
      '" data-filter-value="' + esc(name) + '" title="点击按此筛选">' + esc(name) + "</button>";
  }
  /* 多个值用分隔符拆成独立链接（艺人 / 类型可能多值），Label 单值。 */
  function filterLinksHtml(type, value, seps) {
    if (value == null || value === "") return "";
    if (Array.isArray(value)) {
      return value.map(function (v) { return filterLinkHtml(type, v); }).filter(Boolean).join('<span class="meta-sep"> / </span>');
    }
    var parts = String(value).split(seps || /[;；]/);
    return parts.map(function (v) { return filterLinkHtml(type, v); }).filter(Boolean).join('<span class="meta-sep"> / </span>');
  }
  /* 给弹窗内所有筛选链接绑定事件（每次渲染后调用）。 */
  function bindModalFilters() {
    Array.prototype.forEach.call(
      $("modalMeta").querySelectorAll(".meta-filter"),
      function (btn) {
        btn.addEventListener("click", function () {
          var type = btn.getAttribute("data-filter-type");
          var value = btn.getAttribute("data-filter-value");
          if (!value) return;
          if (type === "artist") {
            state.artist = value;
          } else if (type === "label") {
            state.label = value;
          } else if (type === "genre") {
            state.genre = normalizeGenre(value);
          }
          state.albumQuery = "";
          resetLimit("album");
          applyAllFilters();
          closeModal();
          $("albums").scrollIntoView({ behavior: "smooth" });
          toast("已筛选" + (type === "artist" ? "艺人" : type === "label" ? "厂牌" : "类型") + "：" + value);
        });
      }
    );
  }

  /* 详情未到时的即时骨架：所有字段取自 posts 基础数据，网盘按钮先隐藏，
     简介位置显示加载提示，详情到达后由 renderModal 覆盖。 */
  function renderModalSkeleton(p) {
    $("modalTitle").textContent = p.title || "";
    $("modalKicker").textContent = (p.tags || []).map(tlabel).join(" · ") || "ALBUM";
    $("modalCover").innerHTML = coverHtml(p);
    bindCovers($("modalCover"));
    var artistVal = p.artists && p.artists.length ? p.artists : (p.artist ? [p.artist] : []);
    var rows = [
      ["艺人 Artist", filterLinksHtml("artist", artistVal)],
      ["厂牌 Label", filterLinksHtml("label", labelListOf(p))],
      ["类型 Genre", filterLinksHtml("genre", p.genres || [], /[;；,，/]/)],
      ["发布 Release", p.release],
      ["格式 Format", p.format]
    ];
    $("modalMeta").innerHTML = rows.filter(function (r) { return r[1]; }).map(function (r) {
      var wide = (r[0].indexOf("类型") === 0 || String(r[1]).length > 38) ? " wide" : "";
      var value = r[1];
      return '<div class="meta-item' + wide + '"><dt>' + esc(r[0]) + "</dt><dd>" + value + "</dd></div>";
    }).join("");
    bindModalFilters();
    $("modalSummary").innerHTML = '<span class="modal-loading"><span class="modal-spinner" aria-hidden="true"></span>曲目信息加载中，请稍候…</span>';
    $("modalLink").href = p.url || ("https://ssost.freeflarum.com/d/" + p.id);
    $("modalDrive").hidden = true;
    $("modalDrive").removeAttribute("href");
    $("modalDriveText").hidden = true;
    $("modalDriveText").textContent = "";
    $("modalDriveText").removeAttribute("href");
  }

  function renderModal(p) {
    var det = (DETAILS && DETAILS[p.id]) || {};
    $("modalTitle").textContent = det.fullTitle || p.title || "";
    $("modalKicker").textContent = (p.tags || []).map(tlabel).join(" · ") || "ALBUM";
    $("modalCover").innerHTML = coverHtml(p);
    bindCovers($("modalCover"));
    /* 艺人优先取详情字段（合集帖列表数据可能为空），再退回列表数据 */
    var detArtists = (det.artists && det.artists.length) ? det.artists : (det.artist ? [det.artist] : []);
    var listArtists = (p.artists && p.artists.length) ? p.artists : (p.artist ? [p.artist] : []);
    var artistVal = detArtists.length ? detArtists : listArtists;
    var genreVal = det.genre || (p.genres || []);
    var rows = [
      ["艺人 Artist", filterLinksHtml("artist", artistVal)],
      ["译名 Translation", det.translation],
      ["地区 Region", det.region],
      ["代表 Representative", det.representative],
      ["作曲 Composer", det.composer],
      ["厂牌 Label", filterLinksHtml("label", labelListOf(det).length ? labelListOf(det) : labelListOf(p))],
      ["编号 ID", det.albumId],
      ["类型 Genre", filterLinksHtml("genre", genreVal, /[;；,，/]/)],
      ["音效 Sound Effect", det.soundEffect],
      ["专辑风格 Style", det.style],
      ["出版 Publisher", det.publisher],
      ["发布 Release", p.release],
      ["格式 Format", p.format],
      ["语种 Language", det.language],
      ["类别 Category", det.category]
    ];
    /* 演唱 / 演奏：多首曲目常有多位演唱者，逐个列出并可换行，避免挤成一长串。
       旧数据里 "孙俪;黄晓明" 这类分号并列还没拆开，这里按 ;/； 兜底拆分并去重；
       数据层 parse_singers 修复后通常不会再含分号，此逻辑无副作用。 */
    if (det.singers && det.singers.length) {
      var singerSeen = Object.create(null);
      var singerNames = [];
      det.singers.forEach(function (raw) {
        String(raw == null ? "" : raw).split(/[;；]/).forEach(function (s) {
          s = s.trim();
          if (s && !singerSeen[s]) { singerSeen[s] = 1; singerNames.push(s); }
        });
      });
      if (singerNames.length) {
        rows.push(["演唱 / 演奏", singerNames.map(function (s) {
          return '<span class="singer-item">' + esc(s) + "</span>";
        }).join("")]);
      }
    }
    $("modalMeta").innerHTML = rows.filter(function (r) { return r[1]; }).map(function (r) {
      var wide = (r[0].indexOf("类型") === 0 || r[0].indexOf("风格") === 0 || r[0].indexOf("艺人") === 0
        || r[0].indexOf("演唱") === 0 || String(r[1]).length > 38) ? " wide" : "";
      return '<div class="meta-item' + wide + '"><dt>' + esc(r[0]) + "</dt><dd>" + r[1] + "</dd></div>";
    }).join("");
    bindModalFilters();
    /* 曲目替代简介：按行渲染，保留编号与分隔；
       多专辑（CD 1 / CD 2）标记行单独渲染成分段标题，曲目分行列出。 */
    var tracks = det.tracks || "";
    if (tracks) {
      var lines = tracks.split("\n");
      /* 分段标题识别：
         老数据继续用 CD 1 / 中文名+数字 规则；新数据按位置认——
         曲目重置行（01. / 1 ）前面的 1~2 行原样保留为标题，
         兼容原贴一行、两行（任意文字）、CD1、歌曲专辑 / 配乐专辑等写法。 */
      var resetRe = /^(?:0?1[.、]\s*|0?1\s+)\S/;
      var numRe = /^\d{1,3}\s*(?:[.、\-－]|\s|$)/;
      var buildDiscIdx = function () {
        var idx = Object.create(null);
        var nextNonEmpty = function (from) {
          for (var k = from; k < lines.length; k++) {
            if (lines[k].trim()) return k;
          }
          return -1;
        };
        for (var i = 0; i < lines.length; i++) {
          var cur = lines[i].trim();
          if (!cur || numRe.test(cur)) continue;
          var j = nextNonEmpty(i + 1);
          if (j < 0) continue;
          var nxt = lines[j].trim();
          if (resetRe.test(nxt)) { idx[i] = 1; continue; }
          if (!numRe.test(nxt)) {
            var k = nextNonEmpty(j + 1);
            if (k >= 0 && resetRe.test(lines[k].trim())) {
              idx[i] = 1; idx[j] = 1;
            }
          }
        }
        return idx;
      };
      var discIdx = buildDiscIdx();
      var isDiscLine = function (s, i) {
        return !!discIdx[i]
          || /^(CD|Disc|DISC)\s*[0-9１-９]{1,2}\b/i.test(s)
          || /^[\u4e00-\u9fff]{2,10}[0-9]{1,2}$/.test(s)
          || /^[^\d].*[\u4e00-\u9fff]{2,12}[0-9]{1,2}$/.test(s); // 带前缀的中文标题，如「新洛神 电视剧原声专辑1」
      };
      /* 前端兜底截断：老数据未在抓取端按 66 首截断时，这里补齐。
         幂等：已含「另有 N 首」提示或曲目不超上限时不重复处理。 */
      var TRACK_MAX = 66;
      var isHintLine = function (s) { return /^…\s*另有\s*\d+\s*首/.test(s); };
      var realCount = 0, hasHint = false;
      lines.forEach(function (l, i) {
        var s = l.trim();
        if (!s || isDiscLine(s, i)) return;
        if (isHintLine(s)) { hasHint = true; return; }
        realCount++;
      });
      if (realCount > TRACK_MAX && !hasHint) {
        var kept = [], n = 0;
        lines.forEach(function (l, i) {
          var s = l.trim();
          if (!s) return;
          if (isDiscLine(s, i)) { kept.push(l); return; }
          if (++n > TRACK_MAX) return;
          kept.push(l);
        });
        kept.push("… 另有 " + (realCount - TRACK_MAX) + " 首，前往原贴查看");
        lines = kept;
        discIdx = buildDiscIdx();   /* 截断后行号变了，重建标题索引 */
      }
      $("modalSummary").innerHTML = lines.map(function (line, i) {
        var s = line.trim();
        if (!s) return "";
        if (isDiscLine(s, i)) {
          return '<div class="track-disc">' + esc(s) + "</div>";
        }
        /* 曲目截断提示：渲染成独立提示行，而不是看起来像第 67 首曲目 */
        if (isHintLine(s)) {
          return '<div class="track-more">' + esc(s) + "</div>";
        }
        return '<div class="track-line">' + esc(line) + "</div>";
      }).join("");
    } else {
      $("modalSummary").textContent = detailsFailed
        ? "曲目信息暂时加载失败，请检查网络后重试，或点击下方按钮前往论坛阅读原帖。"
        : "该专辑暂无曲目信息，点击下方可前往论坛阅读完整内容。";
    }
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
    /* 弹窗是否显示由 openModal 决定；这里不再强制打开，
       避免详情异步到达时把已被用户关闭的弹窗重新弹出 */
  }
  /* 关闭弹窗后，把打开期间被暂停的背景封面（视口附近的）恢复加载。
     视口外的仍交给 IntersectionObserver，滚到时按需加载。 */
  function resumePausedCovers() {
    var vh = window.innerHeight || document.documentElement.clientHeight;
    Array.prototype.forEach.call(document.querySelectorAll("img[data-src]"), function (img) {
      if (img.closest("#detailModal")) return;
      var r = img.getBoundingClientRect();
      if (r.bottom < -400 || r.top > vh + 400) return;
      var src = img.getAttribute("data-src");
      if (src) { img.src = src; img.removeAttribute("data-src"); armCoverWatchdog(img); }
      if (coverObserver) coverObserver.unobserve(img);
    });
  }
  function closeModal() {
    modalToken++;
    $("detailModal").hidden = true;
    document.body.style.overflow = "";
    modalOpen = false;
    resumePausedCovers();
    if (lastFocused && typeof lastFocused.focus === "function") {
      try { lastFocused.focus(); } catch (e) {}
      lastFocused = null;
    }
  }
  /* Tab / Shift+Tab 在弹窗内循环，避免焦点跑到被遮罩的页面上 */
  function trapModalFocus(e) {
    if (e.key !== "Tab" || $("detailModal").hidden) return;
    var items = focusableInModal();
    if (!items.length) return;
    var first = items[0], last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    else if (items.indexOf(document.activeElement) === -1) { e.preventDefault(); first.focus(); }
  }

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
      if (q) {
        var names = (c.artists && c.artists.length) ? c.artists.join(" ") : (c.artist || "");
        var haystack = [c.no, c.artist, names, c.album, c.english, c.format].join(" ").toLowerCase();
        if (haystack.indexOf(q) === -1) return false;
      }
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
      var origin = withCover[0].cover;
      var img = $("floatingCoverImg");
      img.setAttribute("data-origin", origin);
      img.onload = function () {
        img.hidden = false;
        var fallback = $("floatingCover").querySelector(".cover-fallback");
        if (fallback) fallback.style.display = "none";
      };
      /* 首页悬浮封面也走 CDN + 三级回退，与卡片封面一致；
         三级都失败则隐藏图片，露出原本就显示着的文字占位。 */
      img.onerror = function () {
        coverRetry(img, function (el) { el.hidden = true; });
      };
      img.src = cdnCover(origin);
      armCoverWatchdog(img);   /* 挂起时靠超时回退，避免悬浮封面卡成空白 */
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
      state.genre = genre.name; state.albumQuery = ""; resetLimit("album"); applyAllFilters();
      $("albums").scrollIntoView({ behavior: "smooth" }); toast("已按类型筛选：" + genre.name); return;
    }
    var artist = artists.filter(function (a) { return a.name.toLowerCase().indexOf(lower) >= 0; })[0];
    if (artist) { state.albumQuery = ""; if (state.artist !== artist.name) selectArtist(artist.name); else { applyAllFilters(); $("albums").scrollIntoView({ behavior: "smooth" }); } toast("已找到艺人：" + artist.name); return; }
    var label = labels.filter(function (l) { return l.name.toLowerCase().indexOf(lower) >= 0; })[0];
    if (label) {
      state.label = label.name; state.albumQuery = ""; applyAllFilters();
      $("albums").scrollIntoView({ behavior: "smooth" }); toast("已找到厂牌：" + label.name); return;
    }
    function matchPosts() {
      return posts.filter(function (x) {
        var names = (x.artists && x.artists.length) ? x.artists.join(" ") : (x.artist || "");
        return (x.title || "").toLowerCase().indexOf(lower) >= 0 ||
          String(names).toLowerCase().indexOf(lower) >= 0;
      });
    }
    function afterAlbumChunks() {
      var hits = matchPosts();
      if (hits.length === 1) { openModal(hits[0].id); return; }
      if (hits.length > 1) {
        /* 多张命中：清掉其他筛选，把关键词作为新碟栏筛选条件，全部列出 */
        state.artist = ""; state.label = ""; state.tags = []; state.genre = "";
        state.letter = ""; state.catalogFormat = ""; state.catalogQuery = ""; state.catalogPage = 1;
        var catInput = $("catalogSearch"); if (catInput) catInput.value = "";
        state.albumQuery = q;
        resetLimit("album");
        state.expanded.album = true;
        applyAllFilters();
        $("albums").scrollIntoView({ behavior: "smooth" });
        toast("已在新碟栏显示 " + hits.length + " 张与「" + q + "」相关的专辑");
        return;
      }
      var c = catalog.filter(function (x) {
        var names = (x.artists && x.artists.length) ? x.artists.join(" ") : (x.artist || "");
        return (x.album || "").toLowerCase().indexOf(lower) >= 0 ||
          String(names).toLowerCase().indexOf(lower) >= 0;
      })[0];
      if (c) {
        state.albumQuery = "";
        $("catalogSearch").value = q; state.catalogQuery = lower; state.catalogPage = 1; renderCatalog();
        $("catalog").scrollIntoView({ behavior: "smooth" }); toast("已在完整目录中找到相关条目"); return;
      }
      toast("没有找到与「" + q + "」匹配的内容");
    }
    /* 只有一张命中也要确认后续分片里没有更多，所以先补齐再判断 */
    if (albumChunk < albumChunksTotal && !albumsLoading) loadAllAlbumChunks(afterAlbumChunks);
    else afterAlbumChunks();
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
      if (allChunksLoading) return;   /* 后台正在补齐分片，按钮已置灰；防提前误点 */
      state.expanded.album = true; state.albumLimit += stepLimit("album");
      if (albumChunk < albumChunksTotal) {
        $("albumMore").disabled = true;
        $("albumMore").textContent = "正在载入…";
        loadNextAlbumChunk(function () {
          $("albumMore").disabled = false;
          renderAlbums(true);   /* 增量追加：保留已加载封面，不整块重建 */
        });
      } else {
        renderAlbums(true);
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
      trapModalFocus(e);
      if (e.key === "Escape" && !$("detailModal").hidden) closeModal();
      if (e.key === "/" && document.activeElement.tagName !== "INPUT" && $("detailModal").hidden) { e.preventDefault(); $("heroSearch").focus(); }
    });
    /* 浏览器前进/后退、手动改地址栏 hash 时恢复筛选状态 */
    window.addEventListener("popstate", applyHash);
    window.addEventListener("hashchange", applyHash);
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
      var keys = ["artist", "label", "genre", "tags", "q"];
      var hasFilterKey = keys.some(function (k) { return Object.prototype.hasOwnProperty.call(params, k); });
      /* 只有筛选 hash（含筛选参数）或空 hash（表示无筛选）才处理；
         普通导航锚点（#top / #artists 等）不含筛选信息，忽略以免误清筛选 */
      if (!hasFilterKey && h !== "") return;

      var nextArtist = (params.artist && artists.some(function (a) { return a.name === params.artist; })) ? params.artist : "";
      var nextLabel = (params.label && labels.some(function (l) { return l.name === params.label; })) ? params.label : "";
      var nextGenreRaw = params.genre ? normalizeGenre(params.genre) : "";
      var nextGenre = (nextGenreRaw && genres.some(function (g) { return g.name === nextGenreRaw; })) ? nextGenreRaw : "";
      var nextTags = params.tags
        ? params.tags.split(",").map(function (t) { return t.trim(); }).filter(function (t) { return tagCounts[t]; })
        : [];
      var nextQuery = params.q || "";
      var changed = nextArtist !== state.artist || nextLabel !== state.label || nextGenre !== state.genre ||
        nextTags.join(",") !== state.tags.join(",") || nextQuery !== state.albumQuery;
      if (changed) {
        state.artist = nextArtist; state.label = nextLabel; state.genre = nextGenre; state.tags = nextTags;
        state.albumQuery = nextQuery;
        state.expanded.album = state.expanded.album || !!nextQuery;
        resetLimit("album");
        /* 从地址栏恢复筛选时抑制回写，避免覆盖历史记录 */
        suppressHash = true;
        applyAllFilters();
        suppressHash = false;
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

  function onCatalogReady(items) {
    catalog = items || window.SSOST_CATALOG || [];
    catalogLoaded = catalog.length > 0;
    buildFormats();
    renderCatalog();
  }
  window.SSOST_ON_CATALOG = onCatalogReady;
  /* 竞态兜底：目录脚本可能早于本文件执行（空闲回调先触发），
     那时回调还没挂上，数据已经到 window 上却没人渲染。
     这里发现数据已在就补一次，避免目录永远停在“加载中…”。 */
  if (catalog.length > 0) onCatalogReady(catalog);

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
    /* 不做任何后台分片预取：实测打开就点专辑时，预取的 6 个分片会占满
       浏览器并发连接，把详情小文件挤到最后（曲目从 560ms 变 4343ms）。
       合集类标签的专辑已内联在首屏 site.js，点这类筛选零请求；
       其它筛选首次点击时按需并行补齐分片即可。 */
  }

  boot();
})();

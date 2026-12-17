(function () {
  "use strict";

  var root = document.documentElement;

  /* ── 1. Bilingual UI Toggle (EN / 繁中) ────────────────────────────────── */
  function currentLang() {
    return root.getAttribute("data-ui-lang") === "zh" ? "zh" : "en";
  }

  function setLang(lang, save) {
    var next = lang === "zh" ? "zh" : "en";
    root.setAttribute("data-ui-lang", next);
    root.setAttribute("lang", next === "zh" ? "zh-Hant" : "en");
    if (save) {
      try { localStorage.setItem("lp_site_lang", next); } catch (e) { /* ignore */ }
    }
    var btn = document.querySelector("[data-lang-toggle]");
    if (btn) {
      btn.textContent = next === "zh" ? "EN / 中文" : "中文 / EN";
      btn.setAttribute("aria-label", next === "zh" ? "Switch to English" : "切換至繁體中文");
    }
    renderPreviewGame();
  }

  var langBtn = document.querySelector("[data-lang-toggle]");
  if (langBtn) {
    langBtn.addEventListener("click", function () {
      setLang(currentLang() === "zh" ? "en" : "zh", true);
    });
  }

  /* ── 2. OS Platform Tabs (auto-detect macOS / Windows / Android) ───────── */
  var osTabs = Array.prototype.slice.call(document.querySelectorAll("[data-os-tab]"));
  var osPanes = Array.prototype.slice.call(document.querySelectorAll("[data-os-pane]"));

  function selectOS(os) {
    if (!osTabs.length) { return; }
    osTabs.forEach(function (tab) {
      var active = tab.getAttribute("data-os-tab") === os;
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    osPanes.forEach(function (pane) {
      pane.hidden = pane.getAttribute("data-os-pane") !== os;
    });
  }

  if (osTabs.length) {
    osTabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        selectOS(tab.getAttribute("data-os-tab"));
      });
    });
    var ua = (navigator.userAgent || "") + " " + (navigator.platform || "");
    if (/Android/i.test(ua)) {
      selectOS("android");
    } else if (/Mac|iPhone|iPad/i.test(ua) && !/Windows/i.test(ua)) {
      selectOS("macos");
    } else {
      selectOS("windows");
    }
  }

  /* ── 3. Interactive Launcher Showcase (6 Authentic Games) ──────────────── */
  var GAMES = {
    LP1: {
      banner: "assets/games/hero_lp1.png",
      era_en: "2006 · Flash Classic",
      era_zh: "2006 · Flash 經典",
      os_en: "Windows & macOS",
      os_zh: "Windows 及 macOS",
      title_en: "Little Prince · 星願小王子",
      title_zh: "星願小王子 · Little Prince",
      desc_en: "Unlocked minigames, local account & save persistence, star-element mod presets, and optional patches for original CD copies.",
      desc_zh: "解鎖全部學習小遊戲，支援本機帳戶存檔、星之元素模組預設，並附原版光碟修補檔。"
    },
    LP5: {
      banner: "assets/games/hero_lp5.png",
      era_en: "2016 · Unity Mobile Remake",
      era_zh: "2016 · 手機重製版",
      os_en: "Windows · Intel Mac · Android",
      os_zh: "Windows · Intel Mac · Android",
      title_en: "Starwish Reunion · 星夜重圓",
      title_zh: "星夜重圓 · Starwish Reunion",
      desc_en: "17 learning games run locally in an auto-configured Android 9 x86 emulator (or on Android 10+ 32-bit phones via the patched APK), with full wallet & level mods.",
      desc_zh: "收錄 17 款學習遊戲；自動配置本機 Android 模擬器（亦提供 Android 10+ 修補版 APK），支援金幣、星石與關卡模組。"
    },
    LP2: {
      banner: "assets/games/hero_lp2.png",
      era_en: "2007 · Flash Classic",
      era_zh: "2007 · Flash 經典",
      os_en: "Windows & macOS",
      os_zh: "Windows 及 macOS",
      title_en: "Starwish Legend · 星願外傳",
      title_zh: "星願外傳 · Starwish Legend",
      desc_en: "The Vanishing Constellation adventure, served through the local portal with offline activation, logout fix, local saves, and title-specific mods.",
      desc_zh: "《星座消失之謎》完整冒險，由本機伺服器處理啟動驗證、登出修正、進度存檔與專屬模組。"
    },
    LP3: {
      banner: "assets/games/hero_lp3.png",
      era_en: "2008 · Flash Classic",
      era_zh: "2008 · Flash 經典",
      os_en: "Windows & macOS",
      os_zh: "Windows 及 macOS",
      title_en: "Prince Adventure · 星願歷奇",
      title_zh: "星願歷奇 · Prince Adventure",
      desc_en: "Farm Adventure with full local progress saving, card-unlock mod presets, and CD-edition SWF patches.",
      desc_zh: "《農場大作戰》本機完整存檔支援，內建卡片解鎖模組預設及原版光碟修補檔。"
    },
    LP4: {
      banner: "assets/games/hero_lp4.png",
      era_en: "Web Build · Stage3D Flash",
      era_zh: "網頁版 · Stage3D Flash",
      os_en: "Windows & macOS",
      os_zh: "Windows 及 macOS",
      title_en: "Starwish Whispers · 星願思語",
      title_zh: "星願思語 · 星空聯盟",
      desc_en: "Stage3D (Starling) web build with all 7 difficulty tiers unlocked locally, plus local shop, allies, question banks, and leaderboards.",
      desc_zh: "Stage3D 網頁版本機重現，預設解鎖全部 7 個難度等級，完整支援商店、夥伴養成、題庫與排行榜。"
    },
    LPO: {
      banner: "assets/games/hero_lpo.png",
      era_en: "MMO World · Flash + AMF",
      era_zh: "線上世界 · Flash + AMF",
      os_en: "Windows & macOS",
      os_zh: "Windows 及 macOS",
      title_en: "Little Prince Online · 星願小王子 Online",
      title_zh: "星願小王子 Online",
      desc_en: "Local replacement MMO gateway with accounts, wardrobe & avatar portraits, castle notice board, mail/friends, and LAN multiplayer relay (:8443).",
      desc_zh: "本機重現線上世界伺服器，支援角色紙娃娃衣櫥、城堡佈告欄、好友信件及區域網路多人對戰（:8443）。"
    }
  };

  var selectedCode = "LP1";
  var gameBtns = Array.prototype.slice.call(document.querySelectorAll("[data-preview-game]"));

  function renderPreviewGame() {
    var g = GAMES[selectedCode];
    if (!g) { return; }
    var zh = currentLang() === "zh";
    var img = document.getElementById("preview-hero");
    var era = document.getElementById("preview-era");
    var os = document.getElementById("preview-os");
    var title = document.getElementById("preview-title");
    var code = document.getElementById("preview-code");
    var desc = document.getElementById("preview-desc");
    var link = document.getElementById("preview-guide-link");

    if (img && img.getAttribute("src") !== g.banner) {
      img.setAttribute("src", g.banner);
    }
    if (era) { era.textContent = zh ? g.era_zh : g.era_en; }
    if (os) { os.textContent = zh ? g.os_zh : g.os_en; }
    if (title) { title.textContent = zh ? g.title_zh : g.title_en; }
    if (code) { code.textContent = selectedCode; }
    if (desc) { desc.textContent = zh ? g.desc_zh : g.desc_en; }
    if (link) { link.setAttribute("href", "guide.html#" + selectedCode.toLowerCase()); }
  }

  if (gameBtns.length) {
    gameBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        selectedCode = btn.getAttribute("data-preview-game") || "LP1";
        gameBtns.forEach(function (b) {
          b.setAttribute("aria-selected", b === btn ? "true" : "false");
        });
        renderPreviewGame();
      });
    });
  }

  /* ── 4. Sync Metadata from download.json (Progressive Enhancement) ─────── */
  if (document.querySelector("[data-dl-url]")) {
    fetch("download.json")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) { return; }
        ["windows", "macos", "android"].forEach(function (key) {
          var info = d[key];
          if (!info) { return; }
          Array.prototype.forEach.call(
            document.querySelectorAll('[data-dl-url="' + key + '"]'),
            function (a) { if (info.url) { a.href = info.url; } }
          );
          Array.prototype.forEach.call(
            document.querySelectorAll('[data-dl-sha="' + key + '"]'),
            function (el) { if (info.sha256) { el.textContent = info.sha256; } }
          );
        });
      })
      .catch(function () { /* offline or file:// view uses static HTML values */ });
  }

  /* ── 5. Copy SHA-256 Checksum Buttons ──────────────────────────────────── */
  Array.prototype.forEach.call(document.querySelectorAll("[data-copy-target]"), function (btn) {
    btn.addEventListener("click", function () {
      var targetId = btn.getAttribute("data-copy-target");
      var el = document.getElementById(targetId);
      if (!el) { return; }
      var text = el.textContent.trim();
      var zh = currentLang() === "zh";
      var orig = btn.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () {
          btn.textContent = zh ? "已複製" : "Copied";
          setTimeout(function () { btn.textContent = orig; }, 2000);
        });
      } else {
        var range = document.createRange();
        range.selectNodeContents(el);
        var sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        btn.textContent = zh ? "已全選" : "Selected";
        setTimeout(function () { btn.textContent = orig; }, 2000);
      }
    });
  });

  /* ── 6. Guide TOC Collapse on Mobile & Print Helper ────────────────────── */
  var toc = document.querySelector("[data-contents]");
  if (toc) {
    var mq = window.matchMedia("(min-width: 1021px)");
    var syncToc = function () { toc.open = mq.matches; };
    syncToc();
    if (mq.addEventListener) { mq.addEventListener("change", syncToc); }
  }

  var printBtn = document.querySelector("[data-print]");
  if (printBtn) {
    printBtn.addEventListener("click", function () {
      var faqs = Array.prototype.slice.call(document.querySelectorAll(".faq"));
      var prev = faqs.map(function (f) { return f.open; });
      faqs.forEach(function (f) { f.open = true; });
      var restore = function () {
        faqs.forEach(function (f, i) { f.open = prev[i]; });
        window.removeEventListener("afterprint", restore);
      };
      window.addEventListener("afterprint", restore);
      window.print();
    });
  }

  setLang(currentLang(), false);
})();

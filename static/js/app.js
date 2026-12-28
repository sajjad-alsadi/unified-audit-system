/* سلوك الواجهة المشتركة: طيّ الشريط الجانبي وحفظ حالته، تبديل المظهر، إخفاء التنبيه اللحظي، ومنع الإرسال المزدوج. بلا اعتماديات خارجية. */
(function () {
  /* لقطات صفحات HTMX القديمة (htmx-history-cache) كانت تُحفظ في localStorage قبل ضبط historyCacheSize=0؛ تُمحى من متصفحات المستخدمين مرة عند كل تحميل */
  try { localStorage.removeItem("htmx-history-cache"); } catch (e) {}

  /* مساعدات مشتركة للتفاعلات الدقيقة: احترام reduced-motion وتثبيت الأحداث المتكررة */
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function debounce(fn, wait) {
    var timer = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(self, args); }, wait);
    };
  }

  /* سجل التهيئة: كل ما يرتبط بعناصر داخل #main يُسجَّل هنا فيُهيَّأ عند التحميل وبعد كل تبديل HTMX (التنقل المعزَّز يستبدل #main)،
     مرة واحدة لكل عنصر. المستمعات على document/window تُسجَّل مرة واحدة خارجه (تفويض الأحداث) فلا تتراكم مع التنقل. */
  var UAS = window.UAS = window.UAS || {};
  var uasInits = [];
  function uasRunOne(def, root) {
    var scope = root && root.querySelectorAll ? root : document;
    var els = Array.prototype.slice.call(scope.querySelectorAll(def.selector));
    if (scope !== document && scope.matches && scope.matches(def.selector)) els.unshift(scope);
    els.forEach(function (el) {
      var done = el.__uasInit || (el.__uasInit = {});
      if (done[def.name]) return;
      done[def.name] = true;
      try { def.fn(el); } catch (err) { if (window.console) console.error("UAS.init[" + def.name + "]", err); }
    });
  }
  UAS.init = function (name, selector, fn) {
    var def = { name: name, selector: selector, fn: fn };
    uasInits.push(def);
    uasRunOne(def, document);
  };
  UAS.run = function (root) { uasInits.forEach(function (def) { uasRunOne(def, root || document); }); };
  document.addEventListener("htmx:afterSettle", function () { UAS.run(document); });

  /* التنقل المعزَّز (hx-boost على <body> للمصادَقين): الروابط ونماذج GET تستبدل #main فقط والخادم يعيد الصفحة كاملة كما كان.
     ما يبقى تنقلاً أصلياً: نماذج POST (حالة/جلسة/CSRF/رفع/تأكيد)، التنزيل، تبديل اللغة، target خارجي. وأي استجابة ليست «صدفة» كاملة
     ناجحة (خطأ 4xx/5xx، تنزيل، صفحة دخول) تُحوَّل إلى تنقل كامل إلى العنوان نفسه فتظهر صفحتها الحقيقية كما اليوم. */
  var uasBoostedSwap = false;
  document.addEventListener("htmx:beforeProcessNode", function (e) {
    var el = e.target;
    if (!el || !el.matches) return;
    if (el.matches("a[download], a[lang], a[data-no-boost]") ||
        (el.tagName === "FORM" && (el.getAttribute("method") || "get").toLowerCase() !== "get")) {
      el.setAttribute("hx-boost", "false");
    }
  });
  /* طلب جزئي (تصفية/ترقيم) تعود له صفحة كاملة بلا هيكل التطبيق — صفحة الدخول بعد انتهاء الجلسة عبر تحويل 302 يتبعه XHR —
     لا يُدرج داخل منطقة النتائج بل يتحول إلى تنقل كامل إلى عنوانها (و-14). HX-Redirect من الخادم يبقى المسار المفضّل. */
  document.addEventListener("htmx:beforeSwap", function (e) {
    var d = e.detail;
    if (!d || d.boosted || !d.xhr) return;
    var body = d.xhr.responseText || "";
    if (d.xhr.status >= 200 && d.xhr.status < 300 && /<html[\s>]/i.test(body) && body.indexOf('id="shell"') === -1) {
      d.shouldSwap = false;
      window.location.assign(d.xhr.responseURL || window.location.href);
    }
  });
  document.addEventListener("htmx:beforeSwap", function (e) {
    var d = e.detail;
    if (!d || !d.boosted) return;
    var xhr = d.xhr;
    var type = xhr.getResponseHeader("Content-Type") || "", disp = xhr.getResponseHeader("Content-Disposition") || "";
    var wholeShell = xhr.status >= 200 && xhr.status < 300 && /text\/html/i.test(type) && !/attachment/i.test(disp) &&
      (xhr.responseText || "").indexOf('id="shell"') !== -1;
    if (wholeShell) { uasBoostedSwap = true; return; }
    d.shouldSwap = false;
    d.isError = false;
    window.location.assign(xhr.responseURL || (d.pathInfo && d.pathInfo.requestPath) || window.location.href);
  });
  document.addEventListener("htmx:sendError", function (e) {
    var cfg = e.detail && e.detail.requestConfig;
    if (cfg && cfg.boosted && cfg.path) window.location.assign(cfg.path);
  });
  /* حارس البيانات غير المحفوظة للتنقل المعزَّز (لا beforeunload فيه): نفس التحذير قبل استبدال #main */
  document.addEventListener("htmx:confirm", function (e) {
    var d = e.detail;
    if (!d || !d.target || d.target.id !== "main" || !UAS.hasUnsavedChanges || !UAS.hasUnsavedChanges()) return;
    e.preventDefault();
    var body = document.body;
    UAS.askConfirm({
      message: body.getAttribute("data-leave-msg") || "",
      okLabel: body.getAttribute("data-leave-go"),
      cancelLabel: body.getAttribute("data-leave-stay"),
      onOk: function () { d.issueRequest(true); }
    });
  });
  /* بعد التبديل: حالة القائمة (aria-current) من مفتاح الصفحة الجديدة، وإعلان العنوان لقارئ الشاشة، ونقل التركيز إلى العنوان */
  document.addEventListener("htmx:afterSettle", function () {
    if (!uasBoostedSwap) return;
    uasBoostedSwap = false;
    var main = document.getElementById("main");
    if (!main) return;
    var key = main.getAttribute("data-nav-key") || "";
    var links = document.querySelectorAll(".uas-nav [data-nav-key], .uas-sheet [data-nav-key]");
    Array.prototype.forEach.call(links, function (link) {
      if (key && link.getAttribute("data-nav-key") === key) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    var current = document.querySelector(".uas-nav [aria-current=page]");
    var group = current && current.closest(".uas-nav__group");
    if (group && group.hasAttribute("data-collapsed")) {
      group.removeAttribute("data-collapsed");
      var gt = group.querySelector(".uas-nav__section");
      if (gt) gt.setAttribute("aria-expanded", "true");
    }
    var more = document.getElementById("nav-more");
    if (more) {
      if (current && current.getAttribute("data-bucket") === "more") more.setAttribute("data-active", "true");
      else more.removeAttribute("data-active");
    }
    var moreSheet = document.getElementById("uas-more"); /* الورقة خارج #main: تُغلق بعد نجاح التنقل منها وإلا بقيت modal فوق الصفحة الجديدة */
    if (moreSheet && moreSheet.open) moreSheet.close();
    var live = document.getElementById("uas-live");
    if (live) { live.textContent = ""; setTimeout(function () { live.textContent = document.title; }, 50); }
    var heading = main.querySelector("h1");
    if (heading) { heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: true }); }
    else { main.setAttribute("tabindex", "-1"); main.focus({ preventScroll: true }); }
  });

  var shell = document.getElementById("shell"), btn = document.getElementById("nav-toggle");
  if (shell && btn) {
    try { if (localStorage.getItem("uas-nav") === "mini") shell.classList.add("is-mini"); } catch (e) {}
    btn.addEventListener("click", function () {
      var mini = shell.classList.toggle("is-mini");
      btn.setAttribute("aria-expanded", mini ? "false" : "true");
      try { localStorage.setItem("uas-nav", mini ? "mini" : "full"); } catch (e) {}
    });
  }

  /* مجموعات القائمة القابلة للطي + ورقة «المزيد» على الجوال. الحفظ محلي لتفضيل العرض فقط (لا بيانات حساسة)؛
     والمجموعة التي تحوي الصفحة الحالية تُفتح دائماً حتى لا يختفي مكان المستخدم. */
  (function () {
    var KEY = "uas-nav-groups", collapsed = [];
    try { collapsed = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) { collapsed = []; }
    if (!Array.isArray(collapsed)) collapsed = [];
    function setGroup(group, isCollapsed) {
      var toggle = group.querySelector(".uas-nav__section");
      if (isCollapsed) group.setAttribute("data-collapsed", ""); else group.removeAttribute("data-collapsed");
      if (toggle) toggle.setAttribute("aria-expanded", isCollapsed ? "false" : "true");
    }
    Array.prototype.forEach.call(document.querySelectorAll(".uas-nav__group"), function (group) {
      var key = group.getAttribute("data-nav-group"), toggle = group.querySelector(".uas-nav__section");
      var hasCurrent = !!group.querySelector("[aria-current=page]");
      setGroup(group, !hasCurrent && collapsed.indexOf(key) !== -1);
      if (!toggle) return;
      toggle.addEventListener("click", function () {
        var now = !group.hasAttribute("data-collapsed");
        setGroup(group, now);
        collapsed = collapsed.filter(function (k) { return k !== key; });
        if (now) collapsed.push(key);
        try { localStorage.setItem(KEY, JSON.stringify(collapsed)); } catch (e) {}
      });
    });

    var more = document.getElementById("nav-more"), sheet = document.getElementById("uas-more");
    if (more && sheet && typeof sheet.showModal === "function") {
      more.addEventListener("click", function () { if (!sheet.open) sheet.showModal(); });
      if (shell) shell.setAttribute("data-nav-sheet", "");
      sheet.addEventListener("click", function (e) {
        if (e.target === sheet || (e.target.closest && e.target.closest("[data-sheet-close]"))) sheet.close();
      });
      if (window.matchMedia) {
        var phone = window.matchMedia("(max-width: 640px)");
        var onChange = function () { if (!phone.matches && sheet.open) sheet.close(); };
        if (phone.addEventListener) phone.addEventListener("change", onChange); else if (phone.addListener) phone.addListener(onChange);
      }
    }
  })();

  /* تبديل المظهر بثلاث حالات: فاتح ← داكن ← تلقائي (حسب النظام). الحفظ محلي للتفضيل فقط (لا بيانات حساسة) */
  var themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    var rootEl = document.documentElement;
    var THEME_ORDER = ["light", "dark", "auto"];
    var THEME_LABELS = {
      light: themeBtn.getAttribute("data-label-light"),
      dark: themeBtn.getAttribute("data-label-dark"),
      auto: themeBtn.getAttribute("data-label-auto"),
    };
    var systemDark = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    var themeMode = "auto";
    try {
      var storedTheme = localStorage.getItem("uas-theme");
      if (THEME_ORDER.indexOf(storedTheme) > -1) themeMode = storedTheme;
    } catch (e) {}
    var themeDark = function (mode) { return mode === "dark" || (mode === "auto" && systemDark && systemDark.matches); };
    var applyTheme = function (mode) {
      if (themeDark(mode)) {
        rootEl.setAttribute("data-theme", "dark");
        rootEl.classList.add("dark");
      } else {
        rootEl.removeAttribute("data-theme");
        rootEl.classList.remove("dark");
      }
      rootEl.setAttribute("data-theme-state", mode);
      var label = THEME_LABELS[mode];
      if (label) themeBtn.setAttribute("aria-label", label);
    };
    var themeFade = null;
    applyTheme(themeMode);
    themeBtn.addEventListener("click", function () {
      themeMode = THEME_ORDER[(THEME_ORDER.indexOf(themeMode) + 1) % THEME_ORDER.length];
      try { localStorage.setItem("uas-theme", themeMode); } catch (e) {}
      if (!reduceMotion && document.startViewTransition) {
        rootEl.setAttribute("data-theme-state", themeMode); // الحالة فوراً؛ اللون وحده ينتظر الانتقال
        rootEl.classList.add("uas-theme-anim");
        var fade = themeFade = document.startViewTransition(function () { applyTheme(themeMode); });
        fade.finished.then(function () {
          if (themeFade === fade) rootEl.classList.remove("uas-theme-anim");
        });
      } else {
        applyTheme(themeMode);
      }
    });
    if (systemDark && systemDark.addEventListener) {
      systemDark.addEventListener("change", function () {
        if (themeMode === "auto") applyTheme("auto");
      });
    }
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.tagName || form.tagName !== "FORM" || (form.getAttribute("method") || "").toLowerCase() !== "post") return;
    if (form.hasAttribute("data-confirm")) {
      if (form.dataset.confirmed === "1") {
        form.dataset.confirmed = "";
      } else {
        e.preventDefault();
        openConfirm(form, e.submitter);
        return;
      }
    }
    form.querySelectorAll("button[type=submit],input[type=submit]").forEach(function (b) {
      if (!b.name) b.disabled = true;
    });
    if (form.hasAttribute("data-loading") || (form.enctype || "").toLowerCase() === "multipart/form-data") {
      form.querySelectorAll("button[type=submit]").forEach(function (b) {
        if (b.name || b.querySelector(".uas-btn-spinner")) return;
        var ring = document.createElement("span");
        ring.className = "uas-btn-spinner";
        ring.setAttribute("aria-hidden", "true");
        b.insertBefore(ring, b.firstChild);
      });
    }
    form.querySelectorAll("button[type=submit][data-loading-label] [data-btn-text]").forEach(function (t) {
      t.textContent = t.closest("button").getAttribute("data-loading-label");
    });
  });

  /* شريط تقدم HTMX العلوي: يظهر بعد 150ms لتفادي الوميض، ويكتمل ويتلاشى عند انتهاء الطلب.
     يُحسَب كل طلب عند htmx:beforeSend (الطلب دخل الإرسال فعلاً — فالإلغاء في beforeRequest لا يزيد العداد)،
     ويُنهى بالمطابقة عبر detail.xhr مع منع الخصم المكرر: afterRequest قد يصلك وحدها أو مع sendAbort/sendError،
     فلا يُخصم الطلب الواحد مرتين، والعدّاد لا ينزل عن الصفر ما دام هناك طلب نشط */
  var progress = document.getElementById("uas-progress");
  if (progress) {
    var progressTimer = null, progressHide = null, activeRequests = 0, activeXhrs = [];
    var progressShow = function (event) {
      var xhr = event.detail && event.detail.xhr;
      if (xhr) {
        if (activeXhrs.indexOf(xhr) !== -1) return;
        activeXhrs.push(xhr);
      }
      activeRequests += 1;
      if (activeRequests > 1) return;
      clearTimeout(progressHide);
      progress.classList.remove("is-done");
      if (progressTimer || progress.classList.contains("is-active")) return;
      progressTimer = setTimeout(function () {
        progressTimer = null;
        progress.classList.remove("is-done");
        progress.classList.add("is-active");
      }, 150);
    };
    var progressFinish = function (event) {
      var xhr = event.detail && event.detail.xhr;
      if (xhr) {
        var idx = activeXhrs.indexOf(xhr);
        if (idx === -1) return;
        activeXhrs.splice(idx, 1);
      }
      if (activeRequests > 0) activeRequests -= 1;
      if (activeRequests > 0) return;
      clearTimeout(progressTimer);
      progressTimer = null;
      if (!progress.classList.contains("is-active")) return;
      progress.classList.add("is-done");
      progressHide = setTimeout(function () {
        progress.classList.remove("is-active", "is-done");
      }, 250);
    };
    document.body.addEventListener("htmx:beforeSend", progressShow);
    document.body.addEventListener("htmx:afterRequest", progressFinish);
    document.body.addEventListener("htmx:sendAbort", progressFinish);
    document.body.addEventListener("htmx:sendError", progressFinish);
  }

  /* رسائل استجابة الرفع غير المتزامن (و-01): الخادم يعيد التوجيه مع رسائل Django فيتبعه XHR ويستهلكها في صفحة لا تُعرض.
     تُقرأ هنا من التنبيهات [data-toast] في HTML الاستجابة، أو من {messages:[{level,text}], redirect} إن ردّ الخادم بـ JSON. */
  var flashKey = "uas-flash";
  function noteLevel(level) {
    level = String(level || "").toLowerCase();
    if (level === "error" || level === "danger") return "error";
    return level === "success" || level === "warning" ? level : "info";
  }
  function responseNotes(req) {
    var out = [];
    out.redirect = "";
    var type = (req.getResponseHeader && req.getResponseHeader("Content-Type")) || "", body = req.responseText || "";
    if (/application\/json/i.test(type)) {
      try {
        var data = JSON.parse(body) || {};
        (data.messages || []).forEach(function (m) { if (m && m.text) out.push({ v: noteLevel(m.level), t: String(m.text) }); });
        if (typeof data.redirect === "string" && /^\/(?!\/)/.test(data.redirect)) {
          out.redirect = window.URL ? new window.URL(data.redirect, window.location.href).href : data.redirect;
        }
      } catch (e) {}
      return out;
    }
    if (!/text\/html/i.test(type) || !window.DOMParser) return out;
    try {
      var parsed = new window.DOMParser().parseFromString(body, "text/html");
      Array.prototype.forEach.call(parsed.querySelectorAll("[data-toast]"), function (el) {
        var m = /\balert-(error|danger|success|warning|info)\b/.exec(el.getAttribute("class") || "");
        var text = (el.textContent || "").trim();
        if (text) out.push({ v: noteLevel(m && m[1]), t: text });
      });
    } catch (e) {}
    return out;
  }
  /* رسائل النجاح تُحفظ لمرة واحدة في sessionStorage وتُعرض بعد الانتقال في الصفحة نفسها فقط، خلال دقيقة (نص فقط عبر textContent) */
  (function restoreFlash() {
    var raw = null, data = null;
    try {
      raw = window.sessionStorage && window.sessionStorage.getItem(flashKey);
      if (raw) window.sessionStorage.removeItem(flashKey);
      data = raw ? JSON.parse(raw) : null;
    } catch (e) { return; }
    var here = String((window.location && window.location.href) || "").split("#")[0];
    if (!data || data.u !== here || !(Date.now() - data.at < 60000) || !data.n || !data.n.slice) return;
    var main = document.getElementById("main");
    if (!main) return;
    data.n.slice(0, 5).reverse().forEach(function (n) {
      if (!n || typeof n.t !== "string") return;
      var v = noteLevel(n.v), t = document.createElement("div");
      t.className = "uas-toast alert alert-" + v;
      t.setAttribute("data-toast", "");
      t.setAttribute("role", v === "error" ? "alert" : "status");
      if (v !== "error") t.setAttribute("aria-live", "polite");
      t.textContent = n.t;
      main.insertBefore(t, main.firstChild || null);
    });
  })();

  /* رفع الأدلة عبر XHR بنسبة وحجم وزر إلغاء (تحسين تدريجي: النموذج يعمل بلا JS) */
  UAS.init("upload-progress", "form[data-upload-progress]", function (form) {
    var fileInput = form.querySelector('input[type="file"]');
    if (!fileInput) return;
    var maxBytes = parseInt(form.getAttribute("data-max-bytes") || "0", 10);
    var box = document.createElement("div");
    box.className = "uas-upload-progress";
    box.hidden = true;
    box.innerHTML = '<div class="uas-upload-progress__bar"><span></span></div>' +
      '<p class="uas-upload-progress__text" role="status"></p>' +
      '<button type="button" class="btn" data-variant="outline" data-size="sm" data-upload-cancel hidden></button>';
    var err = document.createElement("p");
    err.className = "uas-upload-progress__error alert alert-error";
    err.setAttribute("role", "alert");
    err.hidden = true;
    form.appendChild(box);
    form.appendChild(err);
    var bar = box.querySelector("span");
    var text = box.querySelector(".uas-upload-progress__text");
    var cancelBtn = box.querySelector("[data-upload-cancel]");
    var cancelLabel = form.getAttribute("data-cancel-label") || "";
    if (cancelLabel) cancelBtn.textContent = cancelLabel;
    var xhr = null;
    var fmtSize = function (n) { return (n / 1048576).toFixed(1) + " MB"; };
    var fail = function () {
      xhr = null;
      cancelBtn.hidden = true;
      box.hidden = true;
      err.textContent = form.getAttribute("data-error-label") || "";
      err.hidden = false;
    };
    fileInput.addEventListener("change", function () {
      err.hidden = true;
      var f = fileInput.files && fileInput.files[0];
      if (!f) { box.hidden = true; return; }
      if (maxBytes && f.size > maxBytes) {
        err.textContent = form.getAttribute("data-size-error") || "";
        err.hidden = false;
        box.hidden = true;
        fileInput.value = "";
        return;
      }
      text.textContent = fmtSize(f.size);
      bar.style.transform = "scaleX(0)";
      box.hidden = false;
    });
    cancelBtn.addEventListener("click", function () { if (xhr) xhr.abort(); });
    form.addEventListener("submit", function (e) {
      var f = fileInput.files && fileInput.files[0];
      if (!f || xhr) { if (xhr) e.preventDefault(); return; }
      e.preventDefault();
      err.hidden = true;
      box.hidden = false;
      cancelBtn.hidden = false;
      text.textContent = "0% — " + fmtSize(f.size);
      var token = form.querySelector("[name=csrfmiddlewaretoken]");
      xhr = new XMLHttpRequest();
      xhr.open("POST", form.action);
      if (token) xhr.setRequestHeader("X-CSRFToken", token.value);
      xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
      xhr.upload.addEventListener("progress", function (ev) {
        if (!ev.lengthComputable) return;
        var pct = Math.round((ev.loaded / ev.total) * 100);
        bar.style.transform = "scaleX(" + (pct / 100) + ")";
        text.textContent = pct + "% — " + fmtSize(ev.loaded) + " / " + fmtSize(ev.total);
      });
      xhr.addEventListener("load", function () {
        var req = xhr, code = req.status, notes = responseNotes(req), url = notes.redirect || req.responseURL;
        var errors = notes.filter(function (n) { return n.v === "error"; });
        xhr = null;
        cancelBtn.hidden = true;
        if (errors.length) {
          box.hidden = true;
          fileInput.value = "";
          err.textContent = errors.map(function (n) { return n.t; }).join(" ");
          err.hidden = false;
          return;
        }
        if (code >= 200 && code < 400 && url) {
          box.hidden = true;
          if (notes.length) {
            try { window.sessionStorage.setItem(flashKey, JSON.stringify({ u: String(url).split("#")[0], n: notes.slice(0, 5), at: Date.now() })); } catch (e) {}
          }
          window.location.assign(url);
          return;
        }
        fail();
      });
      xhr.addEventListener("error", fail);
      xhr.addEventListener("abort", function () {
        xhr = null;
        cancelBtn.hidden = true;
        box.hidden = true;
        fileInput.value = "";
        text.textContent = "";
      });
      xhr.send(new FormData(form));
    });
  });

  /* مجموع ملفات نموذج يُرسل كاملاً (بلا شريط تقدم): ما فوق الحد يُفرغ برسالة قبل أن يرفضه الخادم الأمامي */
  UAS.init("max-bytes", "form[data-max-bytes]:not([data-upload-progress])", function (form) {
    var fileInput = form.querySelector('input[type="file"]');
    if (!fileInput) return;
    var err = document.createElement("p");
    err.className = "alert alert-error";
    err.setAttribute("role", "alert");
    err.hidden = true;
    fileInput.parentNode.appendChild(err);
    fileInput.addEventListener("change", function () {
      var total = Array.prototype.reduce.call(fileInput.files || [], function (sum, f) { return sum + f.size; }, 0);
      err.hidden = total <= parseInt(form.getAttribute("data-max-bytes") || "0", 10);
      if (err.hidden) return;
      err.textContent = form.getAttribute("data-size-error") || "";
      fileInput.value = "";
    });
  });

  /* عدّاد مهلة رد عميل التدقيق: عرض بصري فقط من قيمة الخادم؛ منطق الحساب والمسؤولية في الخادم */
  UAS.init("deadline", ".uas-deadline[data-deadline]", function (el) {
    var deadline = new Date(el.getAttribute("data-deadline"));
    if (isNaN(deadline.getTime())) return;
    var attr = function (name, fallback) { return el.getAttribute("data-" + name) || fallback; };
    var prefix = attr("prefix", "متبقٍ");
    var overLabel = attr("overdue", "تجاوزت المهلة");
    var lessHour = attr("less-hour", "أقل من ساعة");
    /* صيغ الجمع من Intl.PluralRules للغة الصفحة (و-06): العربية one/two/few/many/other والإنكليزية one/other؛
       الصيغة الناقصة ترجع إلى many ثم إلى الرقم وحده. والربط بين اليوم والساعة من قالب مترجم على body لا «و» ثابتة. */
    var lang = (document.documentElement && document.documentElement.lang) || "ar";
    var plural = null;
    try { plural = window.Intl && window.Intl.PluralRules ? new window.Intl.PluralRules(lang) : null; } catch (e) { plural = null; }
    var unit = function (name, n) {
      var cat = plural ? plural.select(n) : (n === 1 ? "one" : n === 2 ? "two" : n % 100 >= 3 && n % 100 <= 10 ? "few" : "many");
      if (cat === "one" && n === 1) return attr(name + "-one", String(n));
      if (cat === "two" && n === 2) return attr(name + "-two", String(n));
      var word = (cat === "one" || cat === "two" ? "" : attr(name + "-" + cat, "")) || attr(name + "-many", "");
      return word ? n + " " + word : String(n);
    };
    var pair = function (a, b) {
      var tpl = el.getAttribute("data-list-pair") || (document.body && document.body.getAttribute("data-list-pair"));
      if (tpl && tpl.indexOf("{a}") !== -1 && tpl.indexOf("{b}") !== -1) return tpl.replace("{a}", a).replace("{b}", b);
      try { if (window.Intl && window.Intl.ListFormat) return new window.Intl.ListFormat(lang, { type: "conjunction" }).format([a, b]); } catch (e) {}
      return a + " " + b;
    };
    var render = function () {
      var diff = deadline.getTime() - Date.now();
      el.classList.remove("uas-deadline--warn", "uas-deadline--over");
      if (diff <= 0) {
        el.textContent = overLabel;
        el.classList.add("uas-deadline--over");
        return;
      }
      var totalHours = Math.floor(diff / 3600000);
      var days = Math.floor(totalHours / 24);
      var hours = totalHours % 24;
      var text = prefix + " ";
      if (days > 0 && hours > 0) text += pair(unit("day", days), unit("hour", hours));
      else if (days > 0) text += unit("day", days);
      else if (hours > 0) text += unit("hour", hours);
      else text += lessHour;
      el.textContent = text;
      if (diff < 86400000) el.classList.add("uas-deadline--warn");
    };
    render();
    var deadlineTimer = setInterval(function () {
      if (!el.isConnected) { clearInterval(deadlineTimer); return; } /* العنصر استُبدل بالتنقل المعزَّز: لا مؤقتات يتيمة */
      render();
    }, 60000);
  });

  /* الهياكل العظمية (03): aria-busy على حاوية النتائج أثناء طلب HTMX، تلاشٍ متقاطع للمحتوى الجديد، ورسالة فشل مع إعادة محاولة */
  document.body.addEventListener("htmx:beforeRequest", function (event) {
    var target = event.detail && event.detail.target;
    if (target) target.setAttribute("aria-busy", "true");
  });
  var resultsError = null;
  document.body.addEventListener("htmx:afterRequest", function (event) {
    var target = event.detail && event.detail.target;
    if (!target) return;
    target.removeAttribute("aria-busy");
    /* رسالة الفشل لا تُزال إلا بعد نجاح طلب (كانت تُزال فور إدراجها لأن afterRequest يلي responseError فلا يراها المستخدم) */
    if (event.detail.successful && resultsError && resultsError.parentNode === target) resultsError.remove();
    /* التصفية الحية تبدّل النتائج وحدها، وزر التصدير ومبدّل العرض خارجها: رابطاهما يتبعان الطلب نفسه */
    if (event.detail.successful && target.id && document.querySelector('form.uas-filters[hx-target="#' + target.id + '"]')) {
      document.querySelectorAll("a[data-export],a[data-view]").forEach(function (link) {
        var query = new URL(event.detail.pathInfo.finalRequestPath, location.href).searchParams;
        query.delete("page");
        query.delete("view");
        if (link.dataset.view) query.set("view", link.dataset.view);
        link.search = query.toString();
        window.htmx.process(link); /* الرابط المعزَّز يحفظ وجهته عند تهيئته */
      });
    }
  });
  document.body.addEventListener("htmx:afterSwap", function (event) {
    var t = event.target;
    if (t && t.matches && t.matches("[data-swap-focus]")) t.focus();
    if (!reduceMotion && t && t.classList) {
      t.classList.add("uas-swap-in");
      setTimeout(function () { t.classList.remove("uas-swap-in"); }, 220);
    }
  });
  document.body.addEventListener("htmx:responseError", function (event) {
    var detail = event.detail || {};
    var target = detail.target;
    if (!target) return;
    var path = detail.pathInfo && detail.pathInfo.requestPath;
    if (!path) return;
    if (resultsError && resultsError.parentNode) resultsError.remove();
    resultsError = document.createElement("div");
    resultsError.className = "alert alert-error";
    resultsError.setAttribute("role", "alert");
    var body = document.body;
    var msg = body.getAttribute("data-results-error") || "";
    var retryLabel = body.getAttribute("data-results-retry") || "";
    resultsError.textContent = msg + " ";
    var retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn";
    retry.setAttribute("data-variant", "outline");
    retry.setAttribute("data-size", "sm");
    retry.textContent = retryLabel;
    retry.addEventListener("click", function () {
      resultsError.remove();
      if (window.htmx) {
        /* المصدر الافتراضي لـhtmx.ajax هو body فيرث hx-select=#main وhx-select-oob من التنقل المعزَّز؛ والجزء لا يحوي #main فيُفرَّغ.
           حاوية النتائج تقطع الوراثة، وهي المصدر. */
        target.setAttribute("hx-select", "unset");
        target.setAttribute("hx-select-oob", "unset");
        window.htmx.ajax("GET", path, { source: target, target: target, swap: "innerHTML" });
      }
    });
    resultsError.appendChild(retry);
    target.insertBefore(resultsError, target.firstChild);
  });

  /* الضغط المطوّل للتأكيد (07): للإجراءات غير القابلة للتراجع فقط — 1.2 ثانية بتعبئة تقدّمية،
     إلغاء فوري برفع الإصبع أو Esc، بديل لوحة المفاتيح Enter/Space، وإعلان الحالة لقارئ الشاشة */
  var holdCancels = [], holdKey = null, holdCount = 0;
  var cancelHolds = function () {
    holdCancels = holdCancels.filter(function (h) { return h.form.isConnected; });
    holdCancels.forEach(function (h) { h.cancel(); });
  };
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { cancelHolds(); return; }
    /* مفتاح بدأ به ضغط مطوّل ولم يُرفع بعد: تكراره لا يصل إلى ما انتقل إليه التركيز (حقل ناقص أو نافذة تعديل) */
    if (e.key !== holdKey) return;
    if (e.repeat) { e.preventDefault(); e.stopPropagation(); }
    else holdKey = null; // ضغطة جديدة: ضاع حدث الرفع السابق
  }, true);
  document.addEventListener("keyup", function (e) { if (e.key === holdKey) holdKey = null; }, true);
  window.addEventListener("blur", cancelHolds);
  document.addEventListener("visibilitychange", cancelHolds);
  /* التمرير لا يلغي الضغط (قد يكون تمرير التركيز إلى الزر نفسه): يتبع نص العاقبة زره */
  var placeHolds = function () { holdCancels.forEach(function (h) { h.place(); }); };
  window.addEventListener("resize", placeHolds);
  document.addEventListener("scroll", placeHolds, true);
  UAS.init("hold-confirm", "form[data-hold-confirm]", function (form) {
    var btn = form.querySelector("button[type=submit]");
    if (!btn) return;
    var HOLD_MS = 1200;
    var fill = document.createElement("span");
    fill.className = "uas-hold__fill";
    fill.setAttribute("aria-hidden", "true");
    btn.classList.add("uas-hold");
    btn.insertBefore(fill, btn.firstChild);
    var hint = document.createElement("span");
    hint.className = "uas-hold__hint";
    hint.setAttribute("popover", "manual");
    hint.setAttribute("id", "uas-hold-hint-" + (++holdCount));
    btn.setAttribute("aria-describedby", hint.getAttribute("id"));
    hint.setAttribute("aria-hidden", "true");
    hint.textContent = form.getAttribute("data-hold-confirm") || "";
    btn.insertAdjacentElement("afterend", hint);
    var live = document.createElement("span");
    live.className = "sr-only";
    live.setAttribute("aria-live", "assertive");
    btn.insertAdjacentElement("afterend", live);
    /* العاقبة في الطبقة العليا (popover) تحت الزر، أو فوقه إن ضاق أسفل الشاشة: لا تدخل في تدفق الصفحة فلا تزيح الزر من تحت المؤشر
       فينقطع الضغط، ولا يقصها جدول أو قائمة. */
    var placeHint = function () {
      if (!holding || !hint.togglePopover) return;
      var gap = 8, at = btn.getBoundingClientRect(), box = hint.getBoundingClientRect();
      var left = getComputedStyle(btn).direction === "rtl" ? at.right - box.width : at.left;
      var top = at.bottom + gap;
      if (top + box.height > window.innerHeight - gap) top = at.top - gap - box.height;
      hint.style.left = Math.max(gap, Math.min(left, document.documentElement.clientWidth - box.width - gap)) + "px";
      hint.style.top = Math.max(gap, top) + "px";
    };
    var showHint = function () {
      hint.classList.add("is-holding");
      if (hint.togglePopover) hint.togglePopover(true);
      placeHint();
    };
    var hideHint = function () {
      hint.classList.remove("is-holding");
      if (hint.togglePopover && hint.isConnected) hint.togglePopover(false);
    };
    var startTs = 0, rafId = null, holding = false, done = false;
    var reset = function () {
      holding = false;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = null;
      fill.style.transform = "scaleX(0)";
      btn.classList.remove("is-holding");
      hideHint();
    };
    /* نموذج ناقص: يعرض المتصفح الخطأ على حقله ولا يُحسب التأكيد، وإلا أرسلته النقرة التالية بلا ضغط */
    var incomplete = function () { return !form.noValidate && !!form.reportValidity && !form.reportValidity(); };
    var complete = function () {
      reset();
      if (incomplete()) return;
      done = true;
      live.textContent = form.getAttribute("data-hold-done") || document.body.getAttribute("data-hold-done") || "";
      if (form.requestSubmit) form.requestSubmit();
      else form.submit();
    };
    var tick = function () {
      if (!holding) return;
      var progress = Math.min(1, (Date.now() - startTs) / HOLD_MS);
      fill.style.transform = "scaleX(" + progress + ")";
      if (progress >= 1) { complete(); return; }
      rafId = requestAnimationFrame(tick);
    };
    var startHold = function (e) {
      if (e.button || done || form.dataset.confirmed === "1") return;
      e.preventDefault();
      holding = true;
      holdKey = e.type === "keydown" ? e.key : null;
      startTs = Date.now();
      btn.classList.add("is-holding");
      showHint();
      live.textContent = form.getAttribute("data-hold-hint") || document.body.getAttribute("data-hold-hint") || "";
      rafId = requestAnimationFrame(tick);
    };
    var cancelHold = function () { if (holding) reset(); };
    btn.addEventListener("pointerdown", startHold);
    btn.addEventListener("pointerup", cancelHold);
    btn.addEventListener("pointerleave", cancelHold);
    btn.addEventListener("pointercancel", cancelHold);
    btn.addEventListener("blur", cancelHold);
    btn.addEventListener("contextmenu", function (e) { if (holding) e.preventDefault(); });
    btn.addEventListener("keydown", function (e) {
      if ((e.key === "Enter" || e.key === " ") && !holding) startHold(e);
    });
    btn.addEventListener("keyup", function (e) {
      if (e.key === "Enter" || e.key === " ") cancelHold();
    });
    /* بديل لا يعتمد على الضغط المطوّل (و-03، WCAG 2.1.1): قارئ الشاشة والتحكم الصوتي يرسلان نقرة بلا pointerdown ولا keydown،
       فتفتح النقرة نافذة التأكيد الموحّدة #uas-confirm برسالة data-hold-confirm. نقرة المؤشر القصيرة تبقى تتطلب الضغط المطوّل. */
    var lastPointer = 0;
    ["pointerdown", "pointerup"].forEach(function (type) {
      btn.addEventListener(type, function () { lastPointer = Date.now(); });
    });
    btn.addEventListener("click", function (e) {
      if (done || form.dataset.confirmed === "1") return;
      e.preventDefault();
      if (holding || (lastPointer && Date.now() - lastPointer < 3000)) return;
      askConfirm({
        message: form.getAttribute("data-hold-confirm") || "",
        okLabel: btn.textContent.trim(),
        tone: btn.getAttribute("data-variant") === "destructive" ? "destructive" : "primary",
        cancelLabel: confirmBack(),
        onOk: function () {
          if (incomplete()) return;
          form.dataset.confirmed = "1";
          if (form.requestSubmit) form.requestSubmit(); else form.submit();
        }
      });
    });
    holdCancels.push({ form: form, cancel: cancelHold, place: placeHint });
    form.addEventListener("submit", function (e) {
      if (!done && form.dataset.confirmed !== "1") { e.preventDefault(); return; }
      if (form.dataset.editor && UAS.openPostEditor) {
        e.preventDefault();
        e.stopPropagation();
        done = false;
        delete form.dataset.confirmed;
        live.textContent = "";
        UAS.openPostEditor(form);
      }
    });
  });

  /* جسيمات الإنجاز (09): لحظات إنجاز فعلية فقط (رسائل موسومة celebrate من الخادم)،
     تعطيل كلي من ملف المستخدم أو تفضيل محلي، وبديل هادئ تحت reduced-motion */
  var particlesEnabled = (function () {
    try { return localStorage.getItem("uas-particles") !== "off"; } catch (e) { return true; }
  })();
  function celebrate(anchor) {
    if (!particlesEnabled) return;
    var host = document.createElement("div");
    host.className = "uas-particles";
    host.setAttribute("aria-hidden", "true");
    var rect = anchor.getBoundingClientRect();
    var cx = rect.left + rect.width / 2;
    var cy = rect.top + rect.height / 2;
    for (var i = 0; i < 12; i++) {
      var p = document.createElement("span");
      var angle = (Math.PI * 2 * i) / 12 + Math.random() * 0.5;
      var dist = 40 + Math.random() * 46;
      p.style.setProperty("--dx", Math.cos(angle) * dist + "px");
      p.style.setProperty("--dy", Math.sin(angle) * dist - 24 + "px");
      p.style.left = cx + "px";
      p.style.top = cy + "px";
      host.appendChild(p);
    }
    document.body.appendChild(host);
    setTimeout(function () { host.remove(); }, 900);
  }
  UAS.init("celebrate", "[data-toast].celebrate", function (toast) {
    if (reduceMotion) return;
    celebrate(toast);
  });

  /* مفتاح تعطيل الجسيمات في الملف الشخصي: تفضيل محلي غير حساس (لا بيانات تدقيق) */
  UAS.init("particles-toggle", "#particles-toggle", function (particlesToggle) {
    try { particlesToggle.checked = localStorage.getItem("uas-particles") !== "off"; } catch (e) {}
    particlesToggle.addEventListener("change", function () {
      try { localStorage.setItem("uas-particles", particlesToggle.checked ? "on" : "off"); } catch (e) {}
    });
  });

  /* نافذة التأكيد الداخلية الوحيدة (#uas-confirm): تأكيد نماذج data-confirm وتحذير مغادرة نموذج غير محفوظ.
     التسميات تُكتب لكل استدعاء وتُعاد افتراضية عند أي إغلاق (زر/Esc) فلا تتسرّب بين الاستخدامين. بلا النافذة (حالة نظرية)
     يُرجَع إلى window.confirm الأصلي فلا يمضي إجراء ولا تضيع بيانات بصمت. */
  var pendingConfirm = null;
  function resetConfirmLabels(dlg) {
    [].forEach.call(dlg.querySelectorAll("[data-default-label]"), function (b) { b.textContent = b.getAttribute("data-default-label"); });
  }
  function askConfirm(opts) {
    var dlg = document.getElementById("uas-confirm");
    if (!dlg) { if (window.confirm(opts.message || "")) opts.onOk(); return; }
    var ok = dlg.querySelector("[data-confirm-ok]"), cancel = dlg.querySelector("[data-confirm-cancel]");
    if (!dlg.hasAttribute("data-labels-saved")) {
      ok.setAttribute("data-default-label", ok.textContent);
      cancel.setAttribute("data-default-label", cancel.textContent);
      dlg.setAttribute("data-labels-saved", "1");
      dlg.addEventListener("close", function () { if (!dlg.open) resetConfirmLabels(dlg); });
    }
    pendingConfirm = opts.onOk;
    /* السؤال عنوان النافذة، وما بعده شرح تحته؛ رسالة بلا سؤال تأخذ العنوان العام */
    var message = opts.message || "", note = dlg.querySelector("#uas-confirm-note"), mark = message.search(/[؟?]/) + 1;
    if (note) {
      note.textContent = (mark ? message.slice(mark) : message).trim();
      note.parentNode.hidden = !note.textContent;
      message = mark ? message.slice(0, mark) : dlg.getAttribute("data-title") || "";
    }
    dlg.querySelector("#uas-confirm-text").textContent = message;
    ok.setAttribute("data-variant", opts.tone || "destructive");
    if (opts.okLabel) ok.textContent = opts.okLabel;
    if (opts.cancelLabel) cancel.textContent = opts.cancelLabel;
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
    cancel.focus();
  }
  UAS.askConfirm = askConfirm;
  // تستبدله تهيئة الجلسة عند تفعيل مهلة الخمول.
  var recordSessionActivity = function () {};
  /* نافذة الإدخال. يبقى الرابط صالحاً للتنقل المباشر، ويتولى الخادم التحقق والحفظ. */
  if (window.HTMLDialogElement && HTMLDialogElement.prototype.showModal && window.fetch) {
    UAS.init("inline-editor", "[data-inline-editor]", function (link) {
      var fallback = document.getElementById(link.dataset.inlineEditor);
      if (!fallback || fallback.querySelector(".errorlist")) return;
      fallback.remove();
      link.hidden = false;
    });

    var editorHeaders = { "X-UAS-Editor": "1", "HX-Request": "true", "HX-Boosted": "true" };
    async function editorRequest(url, options) {
      var response = await fetch(url, options);
      if (response.ok && !response.redirected && !response.headers.has("HX-Redirect")) {
        recordSessionActivity();
      }
      return response;
    }
    function editorRedirect(response, form) {
      var redirect = response.headers.get("HX-Redirect") || (response.redirected && response.url);
      if (!redirect) return false;
      if (form) form.dataset.dirtySubmitted = "1";
      location.assign(redirect);
      return true;
    }
    function parsePage(text) {
      return new DOMParser().parseFromString(text, "text/html");
    }
    function editorFocus(trigger) {
      if (trigger.tagName === "FORM") trigger = trigger.querySelector("button[type=submit]");
      var target = trigger.closest(".uas-menu") || trigger;
      if (target !== trigger) {
        target.open = false;
        target = target.querySelector("summary");
      }
      target.focus({preventScroll: true});
    }
    var editorOrigin = null; // زر الفتح الأصلي؛ الرابط داخل نافذة العرض يستبدل محتواها ولا يغيّره
    function editorButton(label, variant) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "btn";
      button.setAttribute("data-variant", variant);
      button.textContent = label;
      return button;
    }
    // تذييل نافذة العرض: رجوع (لمحتوى فُتح من داخلها)، إغلاق، فتح في صفحة
    function viewBar(dlg, fragment, link) {
      var bar = fragment.querySelector(".uas-formbar");
      if (!bar) {
        bar = document.createElement("div");
        bar.className = "uas-formbar";
        fragment.append(bar);
      }
      if (link !== editorOrigin) {
        var back = editorButton(dlg.dataset.back, "outline");
        back.onclick = function () { loadEditor(editorOrigin); };
        bar.append(back);
      }
      var close = editorButton(dlg.dataset.close, "outline");
      bar.append(close);
      if (!fragment.querySelector("[data-editor-private]")) {
        var page = document.createElement("a");
        page.className = "btn";
        page.setAttribute("data-variant", "ghost");
        page.href = link.href;
        page.textContent = dlg.dataset.page;
        bar.append(page);
      }
      return close;
    }
    function showEditor(dlg, trigger, fragment, invalid) {
      var body = dlg.querySelector("[data-editor-body]");
      var form = fragment.querySelector("form");
      var title = fragment.querySelector("h1,h2");
      if (!title || (form && (form.getAttribute("method") !== "post" || new URL(form.action).origin !== location.origin))) {
        throw new Error("editor");
      }
      if (!dlg.open) editorOrigin = trigger;
      dlg.querySelector("#editor-title").textContent = title.textContent.trim();
      (title.closest(".uas-head,header") || title).remove();
      var sub = fragment.querySelector("[data-editor-sub]"), subtitle = dlg.querySelector(".uas-confirm__sub");
      subtitle.replaceChildren.apply(subtitle, sub ? Array.from(sub.childNodes) : []);
      subtitle.hidden = !sub;
      if (sub) sub.remove();
      if (invalid) form.dataset.editorInvalid = "1";
      var cancel;
      if (!form) cancel = viewBar(dlg, fragment, trigger);
      else {
        cancel = form.querySelector(".uas-formbar a,[data-editor-cancel]");
        if (!cancel) {
          cancel = editorButton(dlg.dataset.cancel, "outline");
          form.querySelector(".uas-formbar").append(cancel);
        }
      }
      if (trigger.hasAttribute("data-repeat")) {
        var another = editorButton(dlg.dataset.another, "outline");
        another.type = "submit";
        another.dataset.addAnother = "";
        cancel.before(another);
      }
      body.replaceChildren(fragment);
      dlg.dataset.size = editorOrigin.dataset.editor;
      dlg.querySelector("[data-editor-error]").hidden = true;
      UAS.run(body);
      if (!dlg.open) dlg.showModal();
      body.scrollTop = 0;
      var first = form ? form.querySelector('[aria-invalid="true"], .field:has(.errorlist) :is(input,select,textarea)') ||
        form.querySelector("input:not([type=hidden]):not([disabled]),select,textarea") : cancel;
      if (first) first.focus({preventScroll: !form});
      function close() {
        dlg.close();
        body.replaceChildren();
        editorFocus(editorOrigin);
      }
      function dismiss(event) {
        event.preventDefault();
        if (dlg.hasAttribute("aria-busy")) return;
        if (!UAS.hasUnsavedChanges(dlg)) return close();
        askConfirm({message: document.body.dataset.leaveMsg, okLabel: document.body.dataset.leaveGo,
          cancelLabel: document.body.dataset.leaveStay, onOk: close});
      }
      dlg.oncancel = dismiss;
      var closeButton = dlg.querySelector("[data-editor-close]");
      if (closeButton) closeButton.onclick = dismiss;
      cancel.onclick = dismiss;
      if (!form) return;
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        event.stopPropagation();
        delete form.dataset.dirtySubmitted;
        if (dlg.hasAttribute("aria-busy")) return;
        var repeat = event.submitter === another && !!another;
        dlg.setAttribute("aria-busy", "true");
        var data = new FormData(form);
        form.inert = true;
        var completed = false, leaving = false;
        function showError(text) {
          var alert = dlg.querySelector("[data-editor-error]");
          alert.textContent = text;
          alert.hidden = false;
        }
        try {
          var response = await editorRequest(form.action, {method: "POST", body: data, headers: editorHeaders});
          leaving = editorRedirect(response, form);
          if (leaving) return;
          if (!response.ok) throw new Error("post");
          if ((response.headers.get("Content-Type") || "").includes("application/json")) {
            var result = await response.json();
            if (result.error) { showError(result.error); return; }
            if (!result.saved) throw new Error("response");
            completed = true;
            form.dataset.dirtySubmitted = "1";
            if (trigger.hasAttribute("data-go")) { leaving = true; location.assign(result.saved); return; }
            await refreshEditorPage(dlg, trigger, result.saved, repeat);
          } else if ((response.headers.get("Content-Type") || "").includes("application/pdf")) {
            // ملف ناتج عن النموذج: يُنزَّل باسمه وتُغلق النافذة، ولا شيء في الصفحة تغيّر
            var link = document.createElement("a");
            link.href = URL.createObjectURL(await response.blob());
            // واسم غير لاتيني يصل بصيغة filename*= وحدها
            link.download = (/filename="([^"]+)"/.exec(response.headers.get("Content-Disposition")) || [])[1] || "document.pdf";
            link.click();
            setTimeout(function () { URL.revokeObjectURL(link.href); }, 60000);
            close();
          } else {
            showEditor(dlg, trigger, parsePage(await response.text()).querySelector("[data-editor-content]"), true);
          }
        } catch (err) {
          if (completed) { location.reload(); return; }
          showError(dlg.dataset.failed);
        } finally {
          if (leaving) return; // تبقى النافذة مشغولة حتى تُستبدل الصفحة، فلا يُعاد الإرسال
          form.inert = false;
          dlg.removeAttribute("aria-busy");
        }
      });
    }
    async function refreshEditorPage(dlg, trigger, savedUrl, repeat) {
      var old = document.getElementById("main");
      var response = await editorRequest(location.href, {
        cache: "no-store", headers: {"HX-Request": "true", "HX-Boosted": "true"}
      });
      if (editorRedirect(response)) return;
      var page = parsePage(await response.text());
      var main = page.querySelector("#shell #main");
      if (!response.ok || !main) throw new Error("refresh");
      if (!old.contains(dlg)) return;
      var x = window.scrollX, y = window.scrollY;
      var href = trigger.href;
      var notice = main.querySelector("[data-toast]");
      if (!notice) {
        notice = document.createElement("div");
        notice.className = "uas-toast alert alert-success";
        notice.setAttribute("role", "status");
        notice.setAttribute("data-toast", "");
        notice.textContent = dlg.dataset.saved;
        main.prepend(notice);
      }
      var savedLink = document.createElement("a");
      savedLink.href = savedUrl;
      savedLink.dataset.savedLink = "";
      savedLink.className = "linklike";
      savedLink.textContent = dlg.dataset.open;
      if (savedLink.pathname !== location.pathname) notice.append(" ", savedLink);
      dlg.close();
      // لا تُستعاد المسودات المستقلة إلا إذا ظل الخادم يعرضها للمستخدم.
      old.querySelectorAll("[data-editor-preserve][id]").forEach(function (draft) {
        var target = main.querySelector("#" + CSS.escape(draft.id) + "[data-editor-preserve]");
        if (target) target.replaceWith(draft);
      });
      old.replaceWith(main);
      document.title = page.title;
      if (window.htmx) window.htmx.process(main);
      UAS.run(main);
      window.scrollTo(x, y);
      var next = Array.from(main.querySelectorAll("a[data-editor]")).find(function (a) { return a.href === href; });
      if (next) {
        editorFocus(next);
        if (repeat) await loadEditor(next);
      } else {
        var heading = main.querySelector("h1");
        heading.tabIndex = -1;
        heading.focus({preventScroll: true});
      }
    }
    async function loadEditor(trigger, post) {
      var dlg = document.getElementById("uas-editor");
      if (!dlg || dlg.dataset.loading || (dlg.open && trigger !== editorOrigin && !dlg.contains(trigger))) return;
      dlg.dataset.loading = "1";
      trigger.setAttribute("aria-busy", "true");
      var url = post ? trigger.action : (trigger.dataset.inlineEditor ? location.href : trigger.href);
      try {
        var options = {headers: editorHeaders, cache: "no-store"};
        if (post) { options.method = "POST"; options.body = new FormData(trigger); }
        var response = await editorRequest(url, options);
        if (!trigger.isConnected || editorRedirect(response)) return;
        var fragment = parsePage(await response.text()).querySelector("[data-editor-content]");
        if (!trigger.isConnected) return;
        if (!response.ok || !fragment) throw new Error("editor");
        showEditor(dlg, trigger, fragment, false);
      } catch (err) {
        if (!trigger.isConnected) return;
        if (post) {
          var error = document.createElement("p");
          error.setAttribute("role", "alert");
          error.textContent = dlg.dataset.failed;
          trigger.after(error);
        } else location.assign(url);
      } finally {
        delete dlg.dataset.loading;
        trigger.removeAttribute("aria-busy");
      }
    }
    UAS.openPostEditor = function (form) { loadEditor(form, true); };
    document.addEventListener("click", function (event) {
      var link = event.target.closest("a[data-editor]");
      if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey ||
          event.shiftKey || event.altKey || !document.getElementById("uas-editor")) return;
      event.preventDefault();
      loadEditor(link);
    });
  }
  function confirmBack() {
    var dlg = document.getElementById("uas-confirm");
    return dlg && dlg.getAttribute("data-back");
  }
  function openConfirm(form, submitter) {
    var button = submitter || form.querySelector("button[type=submit],button:not([type])");
    askConfirm({
      message: form.getAttribute("data-confirm"),
      okLabel: button && button.textContent.trim(),
      cancelLabel: confirmBack(),
      tone: button && button.getAttribute("data-variant") === "destructive" ? "destructive" : "primary",
      onOk: function () {
        form.dataset.confirmed = "1";
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
      }
    });
  }
  document.addEventListener("click", function (e) {
    var confirmDlg = document.getElementById("uas-confirm");
    if (!confirmDlg || !confirmDlg.contains(e.target)) return;
    var action = e.target.closest("[data-confirm-ok],[data-confirm-cancel]");
    if (!action) return;
    var onOk = pendingConfirm;
    pendingConfirm = null;
    if (confirmDlg.close) confirmDlg.close(); else confirmDlg.removeAttribute("open");
    resetConfirmLabels(confirmDlg);
    if (action.hasAttribute("data-confirm-ok") && onOk) onOk();
  });
  document.addEventListener("close", function (e) {
    if (e.target && e.target.id === "uas-confirm" && !e.target.open) pendingConfirm = null;
  }, true);

  /* التنبيه اللحظي لقارئ الشاشة (و-09): التنبيه المرسوم مع الصفحة لا تعلنه المنطقة الحية، فيُنسخ نصه إلى #uas-live (بعد إعلان عنوان
     الصفحة في التنقل المعزَّز)، ويُضاف زر إغلاق، ولا ينقضي التنبيه غير الخطأ أثناء مرور المؤشر أو التركيز عليه (WCAG 2.2.1). */
  var liveQueue = [], liveTimer = null;
  function announce(text) {
    var live = document.getElementById("uas-live");
    if (!live || !text) return;
    liveQueue.push(text);
    if (liveTimer) return;
    liveTimer = setTimeout(function () {
      liveTimer = null;
      var cur = live.textContent || "";
      live.textContent = (cur && cur === document.title ? cur + " " : "") + liveQueue.join(" ");
      liveQueue = [];
    }, 150);
  }
  UAS.init("toast-a11y", "[data-toast]", function (t) {
    announce((t.textContent || "").trim());
    var close = document.createElement("button");
    close.setAttribute("type", "button");
    close.className = "uas-toast__close";
    var label = document.body.getAttribute("data-toast-close");
    if (label) close.setAttribute("aria-label", label);
    var mark = document.createElement("span");
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = "\u00d7";
    close.appendChild(mark);
    close.addEventListener("click", function () { t.remove(); });
    t.appendChild(close);
  });
  UAS.init("toast-expire", "[data-toast]:not(.alert-error):not(.alert-danger)", function (t) {
    var timer = null, hovered = false, focused = false;
    var arm = function () {
      clearTimeout(timer);
      if (!hovered && !focused) timer = setTimeout(function () { t.remove(); }, 8000);
    };
    t.addEventListener("mouseenter", function () { hovered = true; clearTimeout(timer); });
    t.addEventListener("mouseleave", function () { hovered = false; arm(); });
    t.addEventListener("focusin", function () { focused = true; clearTimeout(timer); });
    t.addEventListener("focusout", function () { focused = false; arm(); });
    arm();
  });

  UAS.init("focus-error", "[data-focus-error]", function (errBox) { errBox.focus(); });

  function capsHint(e) {
    var t = e.target;
    if (!t || t.type !== "password") return;
    var field = t.closest(".field");
    var hint = field && field.querySelector(".uas-caps");
    if (!hint) return;
    var on = e.getModifierState && e.getModifierState("CapsLock");
    hint.hidden = !on;
  }
  document.addEventListener("keydown", capsHint);
  document.addEventListener("keyup", capsHint);

  function setPasswordVisible(btn, show) {
    var input = btn.parentElement.querySelector("input");
    if (!input) return;
    input.type = show ? "text" : "password";
    btn.setAttribute("aria-pressed", show ? "true" : "false");
    var label = show ? btn.getAttribute("data-label-hide") : btn.getAttribute("data-label-show");
    if (label) btn.setAttribute("aria-label", label);
  }
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-pw-toggle]");
    if (!btn) return;
    var input = btn.parentElement.querySelector("input");
    if (!input) return;
    setPasswordVisible(btn, input.type === "password");
  });
  /* كلمة المرور المكشوفة تعود مخفية عند الإرسال وعند مغادرة الصفحة (pagehide) فلا تبقى مكشوفة في لقطة bfcache أو بعد الإرسال */
  function hideAllPasswords() {
    [].forEach.call(document.querySelectorAll("[data-pw-toggle][aria-pressed=true]"), function (btn) { setPasswordVisible(btn, false); });
  }
  window.addEventListener("pagehide", hideAllPasswords);
  document.addEventListener("submit", hideAllPasswords, true);

  /* نافذة تفسير رقم الإصدار في تذييل صفحات المصادقة */
  var verBtn = document.querySelector("[data-ver-toggle]"), verPop = document.getElementById("ver-pop");
  if (verBtn && verPop) {
    var verSet = function (open) {
      verPop.hidden = !open;
      verBtn.setAttribute("aria-expanded", open ? "true" : "false");
    };
    verBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      verSet(verPop.hidden);
    });
    document.addEventListener("click", function (e) {
      if (!verPop.contains(e.target)) verSet(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") verSet(false);
    });
  }

  /* زر البحث المصغّر على الشاشات الصغيرة: يفتح حقل البحث وينقله إليه */
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-search-focus]");
    if (!btn) return;
    var input = btn.parentElement.querySelector("input[name=q]");
    if (input) input.focus();
  });

  /* عدّاد أحرف للحقول النصية الطويلة (04): يُنشأ تلقائياً في النماذج الموسومة data-char-count */
  UAS.init("char-count", "form[data-char-count] textarea, form[data-char-count] input[type=text], form[data-char-count] input[type=url]", function (input) {
    var counter = document.createElement("p");
    counter.className = "uas-char-count";
    counter.setAttribute("aria-live", "polite");
    var update = function () {
      var max = input.getAttribute("maxlength");
      counter.textContent = input.value.length + (max ? " / " + max : "");
    };
    input.addEventListener("input", update);
    if (input.form) input.form.addEventListener("reset", function () { setTimeout(update, 0); });
    input.insertAdjacentElement("afterend", counter);
    update();
  });

  /* نموذج طلب الصلاحية: يُظهر حقل الدور أو الصلاحية بحسب نوع الطلب (كان <script> مضمَّناً لا يعمل بعد التنقل المعزَّز) */
  UAS.init("access-request-fields", "select[name=request_type]", function (typeField) {
    var form = typeField.form;
    if (!form) return;
    var roleField = form.querySelector("select[name=target_role]");
    var permField = form.querySelector("select[name=target_permission]");
    if (!roleField || !permField) return;
    function toggle(field, visible) {
      if (!field) return;
      field.closest(".field").hidden = !visible;
      field.disabled = !visible;
    }
    var sync = function () {
      var t = typeField.value;
      toggle(roleField, t === "change_role" || t === "create_account");
      toggle(permField, t === "grant_permission" || t === "revoke_permission");
      ["target_email", "target_division", "target_entity"].forEach(function (name) {
        toggle(form.elements.namedItem(name), t === "create_account");
      });
    };
    typeField.addEventListener("change", sync);
    sync();
  });

  /* حقل يتبع قيمة حقل آخر: data-shown-for="party_type=internal". يبقى نصه مرسلاً، ولا يُخفى وعليه خطأ */
  UAS.init("shown-for", "[data-shown-for]", function (control) {
    var rule = control.dataset.shownFor.split("="), box = control.closest(".field");
    var source = control.form && control.form.elements.namedItem(rule[0]);
    if (!source || !box) return;
    var hint = box.querySelector(".uas-hint");
    var sync = function () {
      var matches = source.value === rule[1];
      box.hidden = !matches && !box.querySelector(".errorlist");
      if (!hint) return;
      hint.hidden = matches; /* التلميح يذكر الشرط، ولا حاجة إليه حين يتحقق؛ فلا يُرى ولا يُقرأ */
      var ids = (control.getAttribute("aria-describedby") || "").split(" ").filter(function (id) { return id && id !== hint.id; });
      if (!matches) ids.unshift(hint.id);
      if (ids.length) control.setAttribute("aria-describedby", ids.join(" "));
      else control.removeAttribute("aria-describedby");
    };
    source.addEventListener("change", sync);
    sync();
  });

  /* رابط يفتح <details> بعيداً عنه (نموذج صف خارج الجدول) ويخفيه حين يُغلق؛ وبلا JS يبقى زر <details> ظاهراً */
  UAS.init("discloses", "a[data-discloses]", function (link) {
    var panel = document.getElementById(link.hash.slice(1));
    if (!panel) return;
    var sync = function () {
      var focused = panel.contains(document.activeElement);
      link.setAttribute("aria-expanded", String(panel.open));
      panel.hidden = !panel.open;
      if (panel.hidden && focused) link.focus();
    };
    panel.addEventListener("toggle", sync);
    link.addEventListener("click", function (event) {
      event.preventDefault();
      panel.open = !panel.open;
      sync();
      if (panel.open) panel.querySelector("input:not([type=hidden]),select,textarea").focus();
    });
    sync();
  });

  /* مؤشر قوة كلمة المرور (04): يقرأ سياسة POL-IS02 من الخادم عبر data-* على <body> — الواجهة إرشادية والتحقق الخادمي هو المرجع */
  (function () {
    var LEVELS = (document.body.getAttribute("data-pw-labels") || "ضعيفة جداً,ضعيفة,متوسطة,قوية,قوية جداً").split(",");
    var MIN = parseInt(document.body.getAttribute("data-pw-min") || "12", 10);
    var CLASSES = (document.body.getAttribute("data-pw-classes") || "").split(",").filter(Boolean);
    var COND_LABELS = {
      length: document.body.getAttribute("data-pw-cond-length") || "",
      upper: document.body.getAttribute("data-pw-cond-upper") || "",
      lower: document.body.getAttribute("data-pw-cond-lower") || "",
      digit: document.body.getAttribute("data-pw-cond-digit") || "",
      special: document.body.getAttribute("data-pw-cond-special") || "",
    };
    var classCheck = { upper: /[A-Z]/, lower: /[a-z]/, digit: /[0-9]/, special: /[^A-Za-z0-9]/ };
    function conditions(value) {
      var list = [{ key: "length", ok: value.length >= MIN }];
      CLASSES.forEach(function (c) {
        if (COND_LABELS[c] && classCheck[c]) list.push({ key: c, ok: classCheck[c].test(value) });
      });
      return list;
    }
    UAS.init("pw-meter", "input[type=password]", function (input) {
      if (!/(^|_)password1$|^new_password$/.test(input.name || "")) return;
      var meter = document.createElement("div");
      meter.className = "uas-pw-meter";
      meter.setAttribute("aria-hidden", "true");
      meter.innerHTML = "<span></span><span></span><span></span><span></span>";
      var label = document.createElement("p");
      label.className = "uas-pw-meter__label";
      var checklist = document.createElement("ul");
      checklist.className = "uas-pw-checklist";
      var items = {};
      var form = input.closest(".field") || input.parentElement;
      form.appendChild(meter);
      form.appendChild(label);
      form.appendChild(checklist);
      var update = function () {
        var conds = conditions(input.value);
        conds.forEach(function (cond) {
          var li = items[cond.key];
          if (!li) {
            li = document.createElement("li");
            li.setAttribute("data-cond", cond.key);
            li.textContent = COND_LABELS[cond.key];
            checklist.appendChild(li);
            items[cond.key] = li;
          }
          li.classList.toggle("is-ok", cond.ok);
        });
        var met = conds.filter(function (c) { return c.ok; }).length;
        var level = input.value ? Math.min(4, Math.round((met / conds.length) * 4)) : 0;
        meter.setAttribute("data-level", String(level));
        label.textContent = input.value ? LEVELS[level] : "";
      };
      input.addEventListener("input", update);
      update();
    });
  })();

  /* معاينة المستندات داخل النظام (tasks/plan-document-preview.md): زر [data-preview-url] يفتح #uas-preview ويحمّل المستند في <img> أو <iframe>
     من أصل النظام نفسه؛ التضمين مسموح لاستجابة المعاينة وحدها (SAMEORIGIN). يُفرَّغ المحتوى عند الإغلاق فلا يبقى تحميل في الخلفية، ويعود التركيز إلى الزر. */
  (function () {
    var opener = null;
    function dialog() { return document.getElementById("uas-preview"); }
    function clear(dlg) { var body = dlg.querySelector("[data-preview-body]"); if (body) body.textContent = ""; }
    function wire(dlg) {
      /* علامة الربط على عنصر النافذة نفسه لا متغيراً عاماً: التنقل المعزَّز يستبدل #main (والنافذة داخله) فتحتاج النافذة الجديدة مستمعيها */
      if (dlg.hasAttribute("data-preview-wired")) return;
      dlg.setAttribute("data-preview-wired", "1");
      dlg.addEventListener("close", function () {
        clear(dlg);
        if (opener && document.contains(opener)) opener.focus();
        opener = null;
      });
      dlg.addEventListener("click", function (e) { if (e.target === dlg) { dlg.close(); clear(dlg); } }); /* النقر على التعتيم يغلق */
    }
    function show(btn) {
      var dlg = dialog();
      if (!dlg || !dlg.showModal) return;
      wire(dlg);
      opener = btn;
      var name = btn.getAttribute("data-preview-name") || "", kind = btn.getAttribute("data-preview-kind"), url = btn.getAttribute("data-preview-url");
      var title = dlg.querySelector("#uas-preview-title");
      title.replaceChildren(btn.querySelector("template").content.cloneNode(true)); /* الاسم معزول الاتجاه من الخادم (file_name) */
      title.setAttribute("title", name);
      dlg.querySelector("[data-preview-download-link]").setAttribute("href", btn.getAttribute("data-preview-download") || "#");
      var body = dlg.querySelector("[data-preview-body]");
      clear(dlg);
      var el;
      if (kind === "image") {
        el = document.createElement("img");
        el.alt = name;
        el.addEventListener("error", function () { body.textContent = dlg.getAttribute("data-error") || ""; });
      } else {
        el = document.createElement("iframe");
        el.title = name;
      }
      el.setAttribute("src", url);
      body.appendChild(el);
      dlg.showModal();
      dlg.querySelector("[data-preview-close]").focus();
    }
    document.addEventListener("click", function (e) {
      var open = e.target.closest("[data-preview-url]");
      if (open) { e.preventDefault(); show(open); return; }
      var close = e.target.closest("[data-preview-close]");
      if (close) { var dlg = dialog(); if (dlg && dlg.close) { dlg.close(); clear(dlg); } }
    });
  })();

  /* مؤشر تطابق كلمة المرور وتأكيدها (إرشادي فقط؛ الخادم هو الضابط): يظهر حين يُكتب في حقل التأكيد ويُحدَّث بتعديل أيٍّ من الحقلين */
  UAS.init("pw-match", "input[type=password]", function (input) {
    var name = input.name || "";
    if (!/(^|_)password2$/.test(name)) return;
    var form = input.form;
    var first = form && form.querySelector('input[name="' + name.replace(/2$/, "1") + '"]');
    if (!first) return;
    var field = input.closest(".field") || input.parentElement;
    var note = document.createElement("p");
    note.className = "uas-pw-match";
    note.setAttribute("aria-live", "polite");
    note.hidden = true;
    field.appendChild(note);
    var update = function () {
      if (!input.value) { note.hidden = true; note.textContent = ""; return; }
      var same = input.value === first.value;
      note.hidden = false;
      note.classList.toggle("is-ok", same);
      note.classList.toggle("is-bad", !same);
      note.textContent = document.body.getAttribute(same ? "data-pw-match" : "data-pw-mismatch") || "";
    };
    input.addEventListener("input", update);
    first.addEventListener("input", update);
  });

  /* حقل التاريخ المحلي yyyy/mm/dd (PRD F5): قناع وأرقام لاتينية وزر تقويم بصيغتنا لا بصيغة المتصفح. تحسين تدريجي فقط:
     الحقل النصي صالح بدون هذا الكود، والخادم هو الضابط (يقبل yyyy/mm/dd وISO ويرفض غيرهما). لا مكتبات ولا طلبات خارجية. */
  var uasEnhanceDates = (function () {
    var HINDI = "٠١٢٣٤٥٦٧٨٩", FARSI = "۰۱۲۳۴۵۶۷۸۹";
    var latin = function (text) {
      return String(text).replace(/[٠-٩۰-۹]/g, function (c) {
        var i = HINDI.indexOf(c);
        return String(i > -1 ? i : FARSI.indexOf(c));
      });
    };
    /* يحفظ بنية الأجزاء (سنة/شهر/يوم) كما كتبها المستخدم: لا يعيد توزيع الأرقام عبر الفواصل، فتصحيح الشهر وحده في تاريخ موجود لا يزحزح اليوم.
       الفائض يبدأ الجزء التالي فقط للجزء الأخير الجاري كتابته عند النهاية (2026 ثم 1 ← 2026/1). */
    var mask = function (raw) {
      var kept = latin(raw).replace(/[^0-9\/\-]/g, "").replace(/-/g, "/");
      var parts = kept.split("/").slice(0, 3);
      var limits = [4, 2, 2];
      for (var i = 0; i < parts.length; i++) {
        if (parts[i].length <= limits[i]) continue;
        var over = parts[i].slice(limits[i]);
        parts[i] = parts[i].slice(0, limits[i]);
        if (i === parts.length - 1 && i < 2) parts.push(over.slice(0, limits[i + 1]));
      }
      return parts.join("/");
    };
    var enhance = function (input) {
      if (input.getAttribute("data-date-ready")) return;
      input.setAttribute("data-date-ready", "1");
      input.addEventListener("input", function () {
        var masked = mask(input.value);
        if (masked === input.value) return; /* لا تغيير: يبقى المؤشر حيث هو */
        var caret = input.selectionStart;
        var atEnd = caret === null || caret >= input.value.length;
        var target = atEnd ? masked.length : mask(input.value.slice(0, caret)).length; /* المؤشر بعد الأحرف المحفوظة نفسها قبله */
        input.value = masked;
        try { input.setSelectionRange(target, target); } catch (err) { /* بعض أنواع الإدخال لا تدعمه */ }
      });
      var native = document.createElement("input");
      native.type = "date";
      if (typeof native.showPicker !== "function") return; /* بلا تقويم: يبقى الحقل النصي بالقناع */
      var wrap = document.createElement("span");
      wrap.className = "uas-date";
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      var button = document.createElement("button");
      button.type = "button";
      button.className = "btn uas-date__btn";
      button.setAttribute("data-variant", "ghost");
      button.setAttribute("data-size", "sm");
      button.setAttribute("aria-label", input.getAttribute("data-date-label") || "");
      button.innerHTML = '<svg class="uas-icon" aria-hidden="true"><use href="#i-calendar-days"/></svg>';
      native.className = "uas-date__native";
      native.tabIndex = -1;
      native.setAttribute("aria-hidden", "true");
      wrap.appendChild(button);
      wrap.appendChild(native);
      button.addEventListener("click", function () {
        var m = /^(\d{4})\/(\d{2})\/(\d{2})$/.exec(input.value);
        native.value = m ? m[1] + "-" + m[2] + "-" + m[3] : "";
        try { native.showPicker(); } catch (err) { input.focus(); }
      });
      native.addEventListener("change", function () {
        if (!native.value) return;
        input.value = native.value.replace(/-/g, "/");
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        input.focus();
      });
    };
    return enhance;
  })();
  UAS.init("date", "input[data-date]", uasEnhanceDates);

  /* نسخ إلى الحافظة (data-copy="#id"): Clipboard API في السياق الآمن، وإلا يُحدَّد النص ليُنسخ يدوياً. بلا execCommand ولا طلبات ولا تخزين.
     الزر مخفي حتى يعمل هذا الكود (تحسين تدريجي). المصدر قائمة li (رموز الاسترداد) أو نص (مفتاح الإعداد، وdata-copy-text على الزر يتقدّم). */
  UAS.init("copy", "[data-copy]", function (btn) {
    var target = document.querySelector(btn.getAttribute("data-copy"));
    if (!target) return;
    btn.hidden = false;
    var status = btn.parentNode.querySelector("[data-copy-status]");
    var say = function (attr) { if (status) status.textContent = btn.getAttribute(attr) || ""; };
    var select = function () {
      var range = document.createRange();
      range.selectNodeContents(target);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      say("data-copy-select");
    };
    btn.addEventListener("click", function () {
      var items = target.querySelectorAll("li");
      var text = btn.getAttribute("data-copy-text") ||
        (items.length ? Array.prototype.map.call(items, function (li) { return li.textContent.trim(); }).join("\n") : target.textContent.trim());
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { say("data-copy-done"); }, select);
      } else {
        select();
      }
    });
  });
  UAS.init("print", "[data-print]", function (btn) {
    btn.hidden = false;
    btn.addEventListener("click", function () { window.print(); });
  });
  /* بوابة «حفظتها»: رابط المتابعة معطَّل حتى تُحدَّد الخانة (تحقق عرضي فقط؛ بدون JS يبقى الرابط عاملاً) */
  UAS.init("ack-gate", "[data-ack-gate]", function (gate) {
    var box = gate.querySelector("input[type=checkbox]");
    var go = gate.querySelector("[data-ack-target]");
    if (!box || !go) return;
    var sync = function () {
      go.setAttribute("aria-disabled", box.checked ? "false" : "true");
      go.tabIndex = box.checked ? 0 : -1;
    };
    go.addEventListener("click", function (event) { if (!box.checked) event.preventDefault(); });
    box.addEventListener("change", sync);
    sync();
  });

  UAS.init("otp", "[data-otp]", function (otpGroup) {
    otpGroup.hidden = false;
    var otpBoxes = Array.prototype.slice.call(otpGroup.querySelectorAll("[data-otp-box]"));
    var otpValue = otpGroup.querySelector("input[type=hidden]");
    var otpForm = otpGroup.closest("form");
    /* اهتزاز خفيف عند رفض الرمز (04): يُعطَّل تحت reduced-motion ويبقى الخطأ نصياً واضحاً */
    if (otpForm && otpForm.querySelector(".errorlist, [role=alert]")) {
      otpGroup.classList.add("uas-otp-shake");
    }
    var otpMarkOk = function () {
      if (otpBoxes.every(function (b) { return b.value; })) otpGroup.classList.add("uas-otp--ok");
      else otpGroup.classList.remove("uas-otp--ok");
    };
    var otpSubmitted = false;
    var otpChars = function (text) {
      var s = String(text || "").toUpperCase();
      return otpGroup.hasAttribute("data-otp-letters") ? s.replace(/[^0-9A-Z]/g, "") : s.replace(/\D/g, "");
    };
    var otpSync = function () {
      if (!otpValue) return;
      var v = otpBoxes.map(function (b) { return b.value; }).join("");
      if (otpGroup.hasAttribute("data-otp-hyphen") && v.length > 4) v = v.slice(0, 4) + "-" + v.slice(4);
      otpValue.value = v;
    };
    var otpSubmit = function () {
      if (otpSubmitted || !otpForm || otpBoxes.some(function (b) { return !b.value; })) return;
      otpSubmitted = true;
      if (otpForm.requestSubmit) otpForm.requestSubmit();
      else otpForm.submit();
    };
    var otpFill = function (text, skipSubmit, focusLast) {
      var chars = otpChars(text).slice(0, otpBoxes.length);
      otpBoxes.forEach(function (b, i) { b.value = chars[i] || ""; });
      if (focusLast !== false) {
        var last = Math.min(chars.length, otpBoxes.length) - 1;
        otpBoxes[last < 0 ? 0 : last].focus();
      }
      otpSync();
      otpMarkOk();
      if (!skipSubmit) otpSubmit();
    };
    otpBoxes.forEach(function (box, idx) {
      box.addEventListener("input", function () {
        var v = otpChars(box.value);
        box.value = v.slice(-1);
        if (box.value && idx < otpBoxes.length - 1) otpBoxes[idx + 1].focus();
        otpSync();
      otpMarkOk();
        otpSubmit();
      });
      box.addEventListener("keydown", function (e) {
        if (e.key === "-" && otpGroup.hasAttribute("data-otp-hyphen") && idx < otpBoxes.length - 1) {
          e.preventDefault();
          otpBoxes[idx + 1].focus();
        } else if (e.key === "Backspace" && !box.value && idx > 0) {
          e.preventDefault();
          otpBoxes[idx - 1].focus();
          otpBoxes[idx - 1].value = "";
          otpSync();
      otpMarkOk();
        } else if (e.key === "ArrowLeft" && idx > 0) {
          e.preventDefault();
          otpBoxes[idx - 1].focus();
        } else if (e.key === "ArrowRight" && idx < otpBoxes.length - 1) {
          e.preventDefault();
          otpBoxes[idx + 1].focus();
        }
      });
      box.addEventListener("paste", function (e) {
        var text = e.clipboardData && e.clipboardData.getData ? e.clipboardData.getData("text") : "";
        if (!text || !/[0-9a-z]/i.test(text)) return;
        e.preventDefault();
        otpFill(text);
      });
    });
    if (otpValue && otpValue.value) otpFill(otpValue.value, true, false);
    var otpLabel = otpValue && document.querySelector('label[for="' + otpValue.id + '"]');
    if (otpLabel) otpLabel.addEventListener("click", function () { otpBoxes[0].focus(); });
  });

  /* التصفية الحية (P3-د): الحقول النصية في نماذج {% filters %} تُطبَّق بعد 300ms من آخر كتابة بلا مغادرة الحقل. لا eval (allowEval=false)
     فلا مرشحات hx-trigger: مؤقّت يستدعي submit النموذج نفسه (يعالجه htmx بـhx-sync=replace فيُلغي الأقدم). التاريخ لا يُرسَل إلا فارغاً أو
     مكتملاً yyyy/mm/dd (الناقص يثير خطأ تحقق)، والتركيب (IME) لا يُرسَل أثناءه. وchange الناتج عن مغادرة حقل لم تتغير قيمته عمّا أُرسل يُبتلع. */
  UAS.init("live-filters", "form.uas-filters[hx-get]", function (form) {
    var DATE_FULL = /^\d{4}\/\d{2}\/\d{2}$/, timer = null, composing = false;
    var serialize = function () { try { return new URLSearchParams(new FormData(form)).toString(); } catch (e) { return ""; } };
    var lastSent = serialize();
    var textual = function (el) {
      return !!(el && el.matches && el.matches("input, textarea") &&
        !el.matches("[type=hidden],[type=checkbox],[type=radio],[type=submit],[type=button],[type=reset],[type=file],[type=range],[type=color],[type=date]")); /* [type=date]: حقل التقويم الأصلي بلا name ومعالجه ينسخ القيمة إلى الحقل المسمّى، فلا يُبتلع change فيه */
    };
    var ready = function (el) {
      if (!textual(el)) return false;
      if (el.hasAttribute("data-date")) { var v = (el.value || "").trim(); return v === "" || DATE_FULL.test(v); }
      return true;
    };
    var formReady = function () {
      var dates = form.querySelectorAll("input[data-date]");
      for (var i = 0; i < dates.length; i++) if (!ready(dates[i])) return false;
      return true;
    };
    var cancel = function () { clearTimeout(timer); timer = null; };
    var fire = function () {
      timer = null;
      if (!form.isConnected || composing || !formReady()) return; /* يُعاد الفحص لحظة الإرسال: الحالة قد تغيّرت منذ الجدولة */
      if (form.requestSubmit) form.requestSubmit();
      else form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    };
    var schedule = function () { cancel(); timer = setTimeout(fire, 300); };
    form.addEventListener("compositionstart", function () { composing = true; cancel(); });
    form.addEventListener("compositionend", function (e) { composing = false; if (ready(e.target)) schedule(); });
    form.addEventListener("input", function (e) {
      if (composing || e.isComposing) { cancel(); return; }
      if (!ready(e.target)) { cancel(); return; } /* صار الإدخال ناقصاً (تاريخ بعد حذف رقم): لا إرسال معلّقاً */
      schedule();
    });
    form.addEventListener("submit", cancel);
    /* آخر قيمة أُرسلت تُسجَّل عند أي طلب فعلي للنموذج (submit أو change أو أي مصدر) لا عند submit وحده */
    form.addEventListener("htmx:beforeRequest", function (e) { if (e.target === form) lastSent = serialize(); });
    form.addEventListener("change", function (e) {
      if (!textual(e.target)) return;
      cancel(); /* change يعالجه htmx بنفسه */
      if (serialize() === lastSent) e.stopImmediatePropagation(); /* لا طلب مكرر لقيمة أُرسلت */
    }, true);
  });

  /* لوحة الأوامر (Ctrl/⌘+K) وحوار الاختصارات (?): عناصر اللوحة تأتي من الخادم (نفس عناصر القائمة المصفّاة بالصلاحيات)؛ العميل يصفّي النص ويتنقل
     فقط. لا اختصار أثناء الكتابة في حقل، ولا فتح فوق نافذة مفتوحة. التنقل من اللوحة ينقر الرابط نفسه فيمر بالتعزيز وحارس البيانات. */
  var uasTyping = function (t) {
    return !!(t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable));
  };
  (function () {
    var palette = document.getElementById("uas-palette"), help = document.getElementById("uas-shortcuts");
    var input = document.getElementById("uas-palette-input"), list = document.getElementById("uas-palette-list");
    var canModal = function (d) { return d && typeof d.showModal === "function"; };
    var anyDialogOpen = function () { return !!document.querySelector("dialog[open]"); };
    var active = -1;
    var options = function () {
      return Array.prototype.slice.call(list ? list.querySelectorAll("li:not([hidden]) [role=option]") : []);
    };
    var setActive = function (i) {
      var opts = options();
      Array.prototype.forEach.call(list ? list.querySelectorAll("[role=option]") : [], function (o) { o.setAttribute("aria-selected", "false"); });
      if (!opts.length) { active = -1; input.removeAttribute("aria-activedescendant"); return; }
      active = (i + opts.length) % opts.length;
      opts[active].setAttribute("aria-selected", "true");
      input.setAttribute("aria-activedescendant", opts[active].id);
      if (opts[active].scrollIntoView) opts[active].scrollIntoView({ block: "nearest" });
    };
    var render = function () {
      var raw = input.value.trim(), q = raw.toLowerCase();
      Array.prototype.forEach.call(list.querySelectorAll("a.uas-palette__item"), function (a) {
        a.parentNode.hidden = !!q && (a.getAttribute("data-label") || "").toLowerCase().indexOf(q) === -1;
      });
      var searchLi = list.querySelector("[data-palette-search]");
      var searchUrl = palette.getAttribute("data-search-url");
      if (searchLi && searchUrl) {
        var link = searchLi.querySelector("a");
        searchLi.hidden = !raw;
        if (raw) {
          link.setAttribute("href", searchUrl + "?q=" + encodeURIComponent(raw));
          link.querySelector("span").textContent = (link.getAttribute("data-search-label") || "") + " " + raw;
          /* htmx يلتقط href الرابط المعزَّز عند التهيئة فقط؛ تغيّر الخاصية يعيد تهيئة العقدة بالمسار الجديد */
          if (window.htmx && window.htmx.process) window.htmx.process(link);
        }
      }
      var matches = list.querySelectorAll("li:not([hidden]) a.uas-palette__item").length;
      var empty = palette.querySelector(".uas-palette__empty");
      if (empty) empty.hidden = matches > 0;
      setActive(0);
    };
    var openPalette = function () {
      if (!canModal(palette) || !input || !list || palette.open || anyDialogOpen()) return;
      input.value = "";
      render();
      palette.showModal();
      input.focus();
    };
    if (canModal(palette) && input && list) {
      input.addEventListener("input", render);
      input.addEventListener("keydown", function (e) {
        if (e.key === "ArrowDown") { e.preventDefault(); setActive(active + 1); }
        else if (e.key === "ArrowUp") { e.preventDefault(); setActive(active - 1); }
        else if (e.key === "Home") { e.preventDefault(); setActive(0); }
        else if (e.key === "End") { e.preventDefault(); setActive(options().length - 1); }
        else if (e.key === "Enter") {
          var opts = options();
          if (active < 0 || !opts[active]) return;
          e.preventDefault();
          var target = opts[active];
          palette.close();
          target.click();
        }
      });
      palette.addEventListener("click", function (e) {
        if (e.target === palette || (e.target.closest && e.target.closest("a"))) palette.close();
      });
      list.addEventListener("mousemove", function (e) {
        var opt = e.target.closest ? e.target.closest("[role=option]") : null;
        var i = options().indexOf(opt);
        if (i > -1 && i !== active) setActive(i);
      });
    }
    if (canModal(help)) {
      help.addEventListener("click", function (e) {
        if (e.target === help || (e.target.closest && e.target.closest("[data-shortcuts-close]"))) help.close();
      });
    }
    document.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest("#palette-open")) openPalette();
    });
    document.addEventListener("keydown", function (e) {
      /* e.code يطابق موضع المفتاح فيعمل الاختصار بلوحة المفاتيح العربية أيضاً (و-15): K تعطي «ن» و? تعطي «؟» و/ تعطي «ظ» */
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (e.key === "k" || e.key === "K" || e.code === "KeyK")) {
        if (!canModal(palette)) return;
        if (palette.open) { e.preventDefault(); palette.close(); return; } /* من حقل اللوحة نفسها يُغلقها */
        if (uasTyping(e.target)) return; /* أثناء تحرير حقل: لا نعترض الاختصار (وظيفته الأصلية في الحقل تبقى) */
        e.preventDefault();
        openPalette();
        return;
      }
      var question = e.key === "?" || e.key === "\u061f" || (e.code === "Slash" && e.shiftKey);
      if (question && !e.ctrlKey && !e.metaKey && !e.altKey && canModal(help)) {
        if (uasTyping(e.target) || anyDialogOpen()) return;
        e.preventDefault();
        help.showModal();
      }
    });
  })();

  /* اختصار لوحة المفاتيح: زر "/" ينقل التركيز إلى حقل البحث الشامل */
  document.addEventListener("keydown", function (e) {
    var slash = e.key === "/" || (e.code === "Slash" && !e.shiftKey);
    if (!slash || e.ctrlKey || e.metaKey || e.altKey) return;
    if (uasTyping(e.target) || document.querySelector("dialog[open]")) return;
    var search = document.querySelector(".uas-search input[name='q']");
    if (search) {
      e.preventDefault();
      search.focus();
    }
  });

  /* يتجدد العدّاد مع نجاح طلبات HTMX والنافذة والتمديد اليدوي فقط. */
  (function () {
    var idleMinutes = parseInt(document.body.getAttribute("data-idle-minutes") || "0", 10);
    if (!idleMinutes) return;
    var keepaliveUrl = document.body.getAttribute("data-session-keepalive");
    var loginUrl = document.body.getAttribute("data-login-url");
    var banner = document.getElementById("uas-session-banner");
    var bannerText = document.getElementById("uas-session-banner-text");
    var extendBtn = document.getElementById("uas-session-extend");
    var warnText = document.body.getAttribute("data-session-warn") || "";
    var expiredText = document.body.getAttribute("data-session-expired") || "";
    var idleLimit = idleMinutes * 60000;
    var warnAfter = Math.max(idleLimit - 120000, idleLimit / 2);
    var startedAt = Date.now();
    var done = false;
    var showBanner = function (text, allowExtend) {
      if (!banner || !bannerText) return;
      bannerText.textContent = text;
      if (extendBtn) extendBtn.hidden = !allowExtend;
      banner.hidden = false;
    };
    var goLogin = function () {
      done = true;
      showBanner(expiredText, false);
      window.location.href = loginUrl;
    };
    recordSessionActivity = function () {
      if (done) return;
      startedAt = Date.now();
      if (banner) banner.hidden = true;
    };
    document.addEventListener("htmx:afterRequest", function (event) {
      var xhr = event.detail && event.detail.xhr;
      if (xhr && xhr.status >= 200 && xhr.status < 300 && !xhr.getResponseHeader("HX-Redirect")) {
        recordSessionActivity();
      }
    });
    if (extendBtn) {
      extendBtn.addEventListener("click", function () {
        fetch(keepaliveUrl, { headers: { "Accept": "application/json" } }).then(function (response) {
          if (response.redirected || response.status === 401 || response.status === 403) {
            goLogin();
            return;
          }
          if (response.ok) recordSessionActivity();
        }).catch(function () {
          showBanner(expiredText, false);
        });
      });
    }
    setInterval(function () {
      if (done) return;
      var idle = Date.now() - startedAt;
      if (idle >= idleLimit) {
        goLogin();
      } else if (idle >= warnAfter) {
        showBanner(warnText, true);
      }
    }, 15000);
  })();

  /* حارس البيانات غير المحفوظة: النماذج الموسومة data-dirty-guard تحذّر قبل مغادرة
     الصفحة وتُبرز حقولها المعدّلة حتى يُحفظ (لا يعمل داخل طلبات HTMX الجزئية) */
  UAS.init("uas-menu", ".uas-menu", function (menu) {
    menu.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    });
    menu.addEventListener("toggle", function () {
      // تنفتح اللوحة نحو بداية السطر؛ إن خرجت عن مساحة العمل تُحاذى ببداية الزر
      menu.classList.remove("uas-menu--start");
      if (!menu.open) return;
      var panel = menu.querySelector("div").getBoundingClientRect(), area = (menu.closest("main") || document.body).getBoundingClientRect();
      menu.classList.toggle("uas-menu--start", panel.left < area.left || panel.right > area.right);
    });
    menu.addEventListener("focusout", function (event) {
      // النقر داخل اللوحة على ما لا يقبل التركيز يعطي relatedTarget فارغاً؛ الإغلاق حينها للنقر خارجها أدناه
      if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
    });
  });
  document.addEventListener("click", function (event) {
    document.querySelectorAll(".uas-menu[open]").forEach(function (menu) {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  UAS.init("finance-dialog", "[data-finance-dialog]", function (dialog) {
    if (!dialog.showModal) return;
    dialog.removeAttribute("open");
    dialog.showModal();
    var field = dialog.querySelector('[aria-invalid="true"], .errorlist + input') ||
      dialog.querySelector("select, input:not([type=hidden])");
    if (field) field.focus();
    dialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      dialog.querySelector("[data-finance-cancel]").click();
    });
  });
  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-finance-cancel]")) {
      sessionStorage.setItem("financeReturn", event.target.closest("a").pathname);
    }
  });
  UAS.init("finance-return", "#register-add", function (trigger) {
    if (!document.querySelector("[data-finance-dialog]") &&
        sessionStorage.getItem("financeReturn") === location.pathname) {
      sessionStorage.removeItem("financeReturn");
      requestAnimationFrame(function () { trigger.focus(); });
    }
  });

  UAS.init("dirty-guard", "form[data-dirty-guard]", function (form) {
    form.addEventListener("submit", function () { form.dataset.dirtySubmitted = "1"; });
    form.addEventListener("input", function (e) {
      var field = e.target;
      if (!field.name || field.type === "hidden") return;
      if (field.type === "checkbox" || field.type === "radio") {
        field.closest("label,form") && field.closest("label,form").classList.add("uas-dirty");
        return;
      }
      field.classList.add("uas-dirty");
    });
    form.addEventListener("change", function (e) {
      var field = e.target;
      if (!field.name || field.type === "hidden") return;
      field.classList.add("uas-dirty");
    });
  });
  /* هل في الصفحة الحالية نموذج محروس معدَّل ولم يُرسَل؟ يُفحص الحي من DOM الحالي (لا مستمعات يتيمة لنماذج استُبدلت) */
  UAS.hasUnsavedChanges = function (scope) {
    var forms = (scope || document).querySelectorAll("form[data-dirty-guard]");
    for (var f = 0; f < forms.length; f++) {
      var form = forms[f];
      if (form.dataset.dirtySubmitted) continue;
      if (form.dataset.editorInvalid) return true;
      var controls = form.querySelectorAll("input:not([type=hidden]):not([type=submit]),select,textarea");
      for (var i = 0; i < controls.length; i++) {
        var c = controls[i];
        if (c.type === "checkbox" || c.type === "radio") {
          if (c.defaultChecked !== c.checked) return true;
        } else if (c.tagName === "SELECT") {
          if (c.multiple) {
            for (var j = 0; j < c.options.length; j++) {
              if (c.options[j].defaultSelected !== c.options[j].selected) return true;
            }
          } else if (c.options.length) {
            /* قائمة منسدلة مفردة بلا option محدّد صراحةً: يختار المتصفح أول خياراتها (والأخير إن تعدّد المحدَّد)،
               فمقارنة defaultSelected بالخيار الأول تُعدّها معدَّلة بلا لمس (إنذار كاذب) */
            var want = 0;
            for (var k = 0; k < c.options.length; k++) { if (c.options[k].defaultSelected) want = k; }
            if (c.selectedIndex !== want) return true;
          }
        } else if (c.defaultValue !== c.value) {
          return true;
        }
      }
    }
    return false;
  };
  window.addEventListener("beforeunload", function (e) {
    if (UAS.hasUnsavedChanges()) { e.preventDefault(); e.returnValue = ""; }
  });

  /* الشريط العائم للإجراءات الجماعية (08) وتكديس التحديد المتعدد (10): تحديد بالنقر وShift
     لنطاق وCtrl/Cmd لمتفرق، عدّاد مباشر aria-live polite، رقاقات متراكبة بتدرج زمني،
     Esc لإلغاء التحديد، حد أقصى 100 عنصر، ومزامنة بعد تبديلات HTMX */
  var BULK_MAX = 100;
  var lastChecked = {};
  var bulkBoxes = function (formId) {
    return Array.prototype.slice.call(document.querySelectorAll('input[type="checkbox"][name="ids"][form="' + formId + '"]'));
  };
  var bulkFormOf = function (box) {
    var fid = box.getAttribute("form");
    return fid ? document.getElementById(fid) : null;
  };
  var bulkCountText = function (form, n) {
    if (n === 0) return form.getAttribute("data-count-zero") || "";
    if (n === 1) return form.getAttribute("data-count-one") || "";
    if (n === 2) return form.getAttribute("data-count-two") || "";
    if (n <= 10) return (form.getAttribute("data-count-few") || "%n").replace("%n", n);
    return (form.getAttribute("data-count-many") || "%n").replace("%n", n);
  };
  var bulkChips = function (form, checked) {
    var wrap = form.querySelector("[data-bulk-chips]");
    if (!wrap) return;
    wrap.innerHTML = "";
    checked.slice(0, 3).forEach(function (box, i) {
      var chip = document.createElement("span");
      chip.className = "uas-chip";
      chip.style.setProperty("--i", i);
      chip.textContent = box.getAttribute("data-label") || "";
      wrap.appendChild(chip);
    });
    if (checked.length > 3) {
      var more = document.createElement("span");
      more.className = "uas-chip uas-chip--more";
      more.style.setProperty("--i", 3);
      more.textContent = "+" + (checked.length - 3);
      wrap.appendChild(more);
    }
    wrap.hidden = checked.length === 0;
  };
  var bulkRefresh = function (form) {
    if (!form || !form.hasAttribute("data-bulk-js")) return;
    var boxes = bulkBoxes(form.id);
    var checked = boxes.filter(function (b) { return b.checked; });
    var over = checked.length > BULK_MAX;
    var open = checked.length > 0;
    form.classList.toggle("is-open", open);
    form.setAttribute("aria-hidden", open ? "false" : "true");
    document.body.classList.toggle("uas-has-toolbar", open);
    var count = form.querySelector("[data-bulk-count]");
    if (count) count.textContent = bulkCountText(form, checked.length);
    var submit = form.querySelector("[data-bulk-submit]");
    if (submit) submit.disabled = !open || over;
    var limit = form.querySelector("[data-bulk-limit]");
    if (limit) limit.hidden = !over;
    bulkChips(form, checked);
    var all = document.querySelector('input[type="checkbox"][data-bulk-all][form="' + form.id + '"]');
    if (all) {
      all.checked = boxes.length > 0 && checked.length === boxes.length;
      all.indeterminate = checked.length > 0 && checked.length < boxes.length;
    }
  };
  var bulkClear = function (form) {
    if (!form) return;
    bulkBoxes(form.id).forEach(function (b) { b.checked = false; });
    var all = document.querySelector('input[type="checkbox"][data-bulk-all][form="' + form.id + '"]');
    if (all) { all.checked = false; all.indeterminate = false; }
    bulkRefresh(form);
  };
  UAS.init("bulk-toolbar", "[data-bulk-toolbar]", function (form) {
    form.removeAttribute("hidden");
    form.setAttribute("aria-hidden", "true");
    form.setAttribute("data-bulk-js", "");
    var submit = form.querySelector("[data-bulk-submit]");
    if (submit) submit.disabled = true;
  });
  document.addEventListener("change", function (e) {
    var box = e.target;
    if (!box.matches) return;
    if (box.matches('input[type="checkbox"][data-bulk-all]')) {
      var formAll = bulkFormOf(box);
      if (!formAll) return;
      bulkBoxes(formAll.id).forEach(function (b) { b.checked = box.checked; });
      bulkRefresh(formAll);
      return;
    }
    if (box.matches('input[type="checkbox"][name="ids"]')) {
      var fid = box.getAttribute("form");
      if (fid) lastChecked[fid] = box;
      bulkRefresh(bulkFormOf(box));
    }
  });
  document.addEventListener("click", function (e) {
    var el = e.target;
    if (!el.matches) return;
    if (el.matches("[data-bulk-clear]")) {
      bulkClear(el.closest("[data-bulk-toolbar]"));
      return;
    }
    if (!el.matches('input[type="checkbox"][name="ids"]')) return;
    var fid = el.getAttribute("form");
    if (!fid) return;
    if (e.shiftKey && lastChecked[fid]) {
      var boxes = bulkBoxes(fid);
      var from = boxes.indexOf(lastChecked[fid]);
      var to = boxes.indexOf(el);
      if (from > -1 && to > -1 && from !== to) {
        var lo = Math.min(from, to);
        var hi = Math.max(from, to);
        for (var i = lo; i <= hi; i++) boxes[i].checked = true;
      }
    }
    lastChecked[fid] = el;
    bulkRefresh(bulkFormOf(el));
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    var form = e.target && e.target.closest ? e.target.closest("[data-bulk-toolbar]") : null;
    if (!form) form = document.querySelector("[data-bulk-toolbar].is-open");
    if (form) bulkClear(form);
  });
  document.body.addEventListener("htmx:afterSwap", function () {
    document.querySelectorAll("[data-bulk-toolbar]").forEach(bulkRefresh);
  });

  /* الارتداد المرن (05): مقيَّد باللوحات الطويلة والنوافذ المنبثقة على أجهزة اللمس حصراً،
     وبتحويل transform خفيف عند الحافة يعود بمنحنى نابض؛ يُعطَّل كلياً تحت reduced-motion */
  if (!reduceMotion && window.matchMedia && window.matchMedia("(pointer: coarse)").matches) {
    UAS.init("elastic", ".uas-tablewrap--sticky,.uas-confirm__body", function (el) {
      var raf = null, pulling = false, startY = 0, startTop = 0;
      el.classList.add("uas-elastic");
      var release = function () {
        pulling = false;
        el.style.transition = "transform var(--motion-slow) var(--ease-spring)";
        el.style.transform = "none";
      };
      el.addEventListener("touchstart", function (e) {
        if (e.touches.length !== 1) return;
        pulling = true;
        startY = e.touches[0].clientY;
        startTop = el.scrollTop;
        el.style.transition = "none";
      }, { passive: true });
      el.addEventListener("touchmove", function (e) {
        if (!pulling || e.touches.length !== 1) return;
        var dy = e.touches[0].clientY - startY;
        var atTop = startTop <= 0 && dy > 0;
        var atBottom = startTop + el.clientHeight >= el.scrollHeight && dy < 0;
        if (!atTop && !atBottom) { if (raf) { cancelAnimationFrame(raf); raf = null; } return; }
        if (raf) cancelAnimationFrame(raf);
        raf = requestAnimationFrame(function () {
          el.style.transform = "translateY(" + Math.max(-8, Math.min(8, dy / 4)) + "px)";
        });
      }, { passive: true });
      el.addEventListener("touchend", release, { passive: true });
      el.addEventListener("touchcancel", release, { passive: true });
    });
  }

  /* السحب على الصفوف (06): أجهزة اللمس فقط وفي وضع البطاقات؛ عتبة حركة قبل البدء، تتبّع
     لحظي بالإصبع، اتجاه معكوس صحيح في RTL، والسحب يفتح رابط الصفف الأول — الإسناد وتغيير
     الحالة يبقيان ظاهرين كأزرار دائمة على البطاقة فلا حاجة لكشفها بالسحب، ولا عملية
     مدمّرة تُنفَّذ بالسحب إطلاقاً */
  if (window.matchMedia && window.matchMedia("(pointer: coarse)").matches) {
    var SWIPE_THRESHOLD = 64;
    var SWIPE_START = 12;
    var swipeState = null;
    document.addEventListener("touchstart", function (e) {
      var row = e.target.closest ? e.target.closest("[data-swipe]") : null;
      if (!row) return;
      if (e.target.closest("input,button,a,select,textarea,form")) return;
      if (getComputedStyle(row).display === "table-row") return;
      var link = row.querySelector("a[href]");
      if (!link) return;
      swipeState = { row: row, link: link, x: e.touches[0].clientX, y: e.touches[0].clientY, active: false, dx: 0 };
    }, { passive: true });
    document.addEventListener("touchmove", function (e) {
      if (!swipeState || e.touches.length !== 1) return;
      var dx = e.touches[0].clientX - swipeState.x;
      var dy = e.touches[0].clientY - swipeState.y;
      if (!swipeState.active) {
        if (Math.abs(dx) < SWIPE_START || Math.abs(dx) < Math.abs(dy) * 1.5) return;
        swipeState.active = true;
      }
      swipeState.dx = dx;
      e.preventDefault();
      swipeState.row.style.transform = "translateX(" + dx / 3 + "px)";
    }, { passive: false });
    document.addEventListener("touchend", function () {
      if (!swipeState) return;
      var st = swipeState;
      swipeState = null;
      if (!st.active) return;
      var forward = document.documentElement.dir === "rtl" ? st.dx < -SWIPE_THRESHOLD : st.dx > SWIPE_THRESHOLD;
      if (forward && !reduceMotion) {
        window.location.assign(st.link.href);
        return;
      }
      st.row.style.transition = "transform var(--motion-fast) var(--ease-out)";
      st.row.style.transform = "none";
      setTimeout(function () { st.row.style.transition = ""; st.row.style.transform = ""; }, 200);
    }, { passive: true });
  }
})();

/* سلوك الواجهة المشتركة: طيّ الشريط الجانبي وحفظ حالته، تبديل المظهر، إخفاء التنبيه اللحظي، ومنع الإرسال المزدوج. بلا اعتماديات خارجية. */
(function () {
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

  var shell = document.getElementById("shell"), btn = document.getElementById("nav-toggle");
  if (shell && btn) {
    try { if (localStorage.getItem("uas-nav") === "mini") shell.classList.add("is-mini"); } catch (e) {}
    btn.addEventListener("click", function () {
      var mini = shell.classList.toggle("is-mini");
      btn.setAttribute("aria-expanded", mini ? "false" : "true");
      try { localStorage.setItem("uas-nav", mini ? "mini" : "full"); } catch (e) {}
    });
  }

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
    var themeAnimTimer = null;
    applyTheme(themeMode);
    themeBtn.addEventListener("click", function () {
      themeMode = THEME_ORDER[(THEME_ORDER.indexOf(themeMode) + 1) % THEME_ORDER.length];
      try { localStorage.setItem("uas-theme", themeMode); } catch (e) {}
      if (!reduceMotion) {
        rootEl.classList.add("uas-theme-anim");
        clearTimeout(themeAnimTimer);
        themeAnimTimer = setTimeout(function () { rootEl.classList.remove("uas-theme-anim"); }, 260);
      }
      applyTheme(themeMode);
    });
    if (systemDark && systemDark.addEventListener) {
      systemDark.addEventListener("change", function () {
        if (themeMode === "auto") applyTheme("auto");
      });
    }
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.tagName || form.tagName !== "FORM" || (form.method || "").toLowerCase() !== "post") return;
    if (form.hasAttribute("data-confirm")) {
      if (form.dataset.confirmed === "1") {
        form.dataset.confirmed = "";
      } else {
        e.preventDefault();
        openConfirm(form);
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

  var confirmDlg = document.getElementById("uas-confirm"), pendingConfirm = null;
  function openConfirm(form) {
    if (!confirmDlg) { form.dataset.confirmed = "1"; form.submit(); return; }
    pendingConfirm = form;
    confirmDlg.querySelector("#uas-confirm-text").textContent = form.getAttribute("data-confirm");
    if (confirmDlg.showModal) confirmDlg.showModal(); else confirmDlg.setAttribute("open", "");
  }
  if (confirmDlg) {
    confirmDlg.addEventListener("click", function (e) {
      var action = e.target.closest("[data-confirm-ok],[data-confirm-cancel]");
      if (!action) return;
      if (action.hasAttribute("data-confirm-ok") && pendingConfirm) {
        pendingConfirm.dataset.confirmed = "1";
        if (pendingConfirm.requestSubmit) pendingConfirm.requestSubmit(); else pendingConfirm.submit();
      }
      pendingConfirm = null;
      if (confirmDlg.close) confirmDlg.close(); else confirmDlg.removeAttribute("open");
    });
  }

  document.querySelectorAll("[data-toast]:not(.alert-error):not(.alert-danger)").forEach(function (t) {
    setTimeout(function () { t.remove(); }, 5000);
  });

  var errBox = document.querySelector("[data-focus-error]");
  if (errBox) errBox.focus();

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

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-pw-toggle]");
    if (!btn) return;
    var input = btn.parentElement.querySelector("input");
    if (!input) return;
    var show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.setAttribute("aria-pressed", show ? "true" : "false");
    var label = show ? btn.getAttribute("data-label-hide") : btn.getAttribute("data-label-show");
    if (label) btn.setAttribute("aria-label", label);
  });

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

  /* بعد مقايضة HTMX: نقل التركيز إلى الحاوية الموسومة data-swap-focus ليستعيد مستخدم لوحة المفاتيح موضعه */
  document.addEventListener("htmx:afterSwap", function (event) {
    var t = event.target;
    if (t && t.matches && t.matches("[data-swap-focus]")) t.focus();
  });

  /* مؤشر قوة كلمة المرور: يُنشأ تلقائيًا لحقول كلمات المرور الجديدة */
  (function () {
    var LEVELS = (document.body.getAttribute("data-pw-labels") || "ضعيفة جداً,ضعيفة,متوسطة,قوية,قوية جداً").split(",");
    function score(value) {
      var s = 0;
      if (value.length >= 8) s++;
      if (value.length >= 12) s++;
      if (/[a-z]/.test(value) && /[A-Z]/.test(value)) s++;
      if (/[0-9]/.test(value)) s++;
      if (/[^A-Za-z0-9]/.test(value)) s++;
      return Math.min(4, Math.max(0, s - (value.length >= 8 ? 1 : 4)));
    }
    Array.prototype.slice.call(document.querySelectorAll("input[type=password]")).forEach(function (input) {
      if (!/password1|new_password/.test(input.name || "")) return;
      var meter = document.createElement("div");
      meter.className = "uas-pw-meter";
      meter.setAttribute("aria-hidden", "true");
      meter.innerHTML = "<span></span><span></span><span></span><span></span>";
      var label = document.createElement("p");
      label.className = "uas-pw-meter__label";
      var form = input.closest(".field") || input.parentElement;
      form.appendChild(meter);
      form.appendChild(label);
      var update = function () {
        var level = score(input.value);
        meter.setAttribute("data-level", String(level));
        label.textContent = input.value ? LEVELS[level] : "";
      };
      input.addEventListener("input", update);
      update();
    });
  })();

  Array.prototype.slice.call(document.querySelectorAll("[data-otp]")).forEach(function (otpGroup) {
    otpGroup.hidden = false;
    var otpBoxes = Array.prototype.slice.call(otpGroup.querySelectorAll("[data-otp-box]"));
    var otpValue = otpGroup.querySelector("input[type=hidden]");
    var otpForm = otpGroup.closest("form");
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
      if (!skipSubmit) otpSubmit();
    };
    otpBoxes.forEach(function (box, idx) {
      box.addEventListener("input", function () {
        var v = otpChars(box.value);
        box.value = v.slice(-1);
        if (box.value && idx < otpBoxes.length - 1) otpBoxes[idx + 1].focus();
        otpSync();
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

  /* اختصار لوحة المفاتيح: زر "/" ينقل التركيز إلى حقل البحث الشامل */
  document.addEventListener("keydown", function (e) {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    var search = document.querySelector(".uas-search input[name='q']");
    if (search) {
      e.preventDefault();
      search.focus();
    }
  });

  /* تنبيه انتهاء الجلسة الخاملة: العدّاد يطابق خمول الخادم (آخر طلب) — يُعاد ضبطه مع كل طلب HTMX ناجح، والتمديد يُصدر طلبًا فعليًا */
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
    document.addEventListener("htmx:afterRequest", function (event) {
      if (done) return;
      var xhr = event.detail && event.detail.xhr;
      if (!xhr || xhr.status >= 400) return;
      startedAt = Date.now();
      if (banner) banner.hidden = true;
    });
    if (extendBtn) {
      extendBtn.addEventListener("click", function () {
        fetch(keepaliveUrl, { headers: { "Accept": "application/json" } }).then(function (response) {
          if (response.redirected || response.status === 401 || response.status === 403) {
            goLogin();
            return;
          }
          startedAt = Date.now();
          if (banner) banner.hidden = true;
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
  Array.prototype.slice.call(document.querySelectorAll("form[data-dirty-guard]")).forEach(function (form) {
    var submitted = false;
    form.addEventListener("submit", function () { submitted = true; });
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
    window.addEventListener("beforeunload", function (e) {
      if (submitted) return;
      var controls = form.querySelectorAll("input:not([type=hidden]):not([type=submit]),select,textarea");
      for (var i = 0; i < controls.length; i++) {
        var c = controls[i];
        if (c.type === "checkbox" || c.type === "radio") {
          if (c.defaultChecked !== c.checked) { e.preventDefault(); e.returnValue = ""; return; }
        } else if (c.tagName === "SELECT") {
          for (var j = 0; j < c.options.length; j++) {
            if (c.options[j].defaultSelected !== c.options[j].selected) { e.preventDefault(); e.returnValue = ""; return; }
          }
        } else if (c.defaultValue !== c.value) {
          e.preventDefault(); e.returnValue = ""; return;
        }
      }
    });
  });
})();

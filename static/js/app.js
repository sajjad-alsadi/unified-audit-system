/* سلوك الواجهة المشتركة: طيّ الشريط الجانبي وحفظ حالته، تبديل المظهر، إخفاء التنبيه اللحظي، ومنع الإرسال المزدوج. بلا اعتماديات خارجية. */
(function () {
  var shell = document.getElementById("shell"), btn = document.getElementById("nav-toggle");
  if (shell && btn) {
    try { if (localStorage.getItem("uas-nav") === "mini") shell.classList.add("is-mini"); } catch (e) {}
    btn.addEventListener("click", function () {
      var mini = shell.classList.toggle("is-mini");
      btn.setAttribute("aria-expanded", mini ? "false" : "true");
      try { localStorage.setItem("uas-nav", mini ? "mini" : "full"); } catch (e) {}
    });
  }

  var themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var root = document.documentElement, dark = root.getAttribute("data-theme") === "dark";
      if (dark) {
        root.removeAttribute("data-theme");
        root.classList.remove("dark");
        try { localStorage.setItem("uas-theme", "light"); } catch (e) {}
      } else {
        root.setAttribute("data-theme", "dark");
        root.classList.add("dark");
        try { localStorage.setItem("uas-theme", "dark"); } catch (e) {}
      }
    });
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

  var otpGroup = document.querySelector("[data-otp]");
  if (otpGroup) {
    otpGroup.hidden = false;
    var otpBoxes = Array.prototype.slice.call(otpGroup.querySelectorAll("[data-otp-box]"));
    var otpValue = otpGroup.querySelector("input[type=hidden]");
    var otpSync = function () {
      if (otpValue) otpValue.value = otpBoxes.map(function (b) { return b.value; }).join("");
    };
    var otpFill = function (text) {
      var digits = String(text || "").replace(/\D/g, "").slice(0, otpBoxes.length);
      otpBoxes.forEach(function (b, i) { b.value = digits[i] || ""; });
      var last = Math.min(digits.length, otpBoxes.length) - 1;
      otpBoxes[last < 0 ? 0 : last].focus();
      otpSync();
    };
    otpBoxes.forEach(function (box, idx) {
      box.addEventListener("input", function () {
        var v = box.value.replace(/\D/g, "");
        box.value = v.slice(-1);
        if (box.value && idx < otpBoxes.length - 1) otpBoxes[idx + 1].focus();
        otpSync();
      });
      box.addEventListener("keydown", function (e) {
        if (e.key === "Backspace" && !box.value && idx > 0) {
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
        if (!text || !/\d/.test(text)) return;
        e.preventDefault();
        otpFill(text);
      });
    });
    if (otpValue && otpValue.value) otpFill(otpValue.value);
    else otpBoxes[0].focus();
    var otpLabel = otpValue && document.querySelector('label[for="' + otpValue.id + '"]');
    if (otpLabel) otpLabel.addEventListener("click", function () { otpBoxes[0].focus(); });
  }
})();

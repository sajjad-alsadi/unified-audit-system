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
    form.querySelectorAll("button[type=submit],input[type=submit]").forEach(function (b) {
      if (!b.name) b.disabled = true;
    });
  });

  document.querySelectorAll("[data-toast]:not(.alert-error):not(.alert-danger)").forEach(function (t) {
    setTimeout(function () { t.remove(); }, 5000);
  });
})();

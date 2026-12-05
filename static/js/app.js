/* سلوك الواجهة المشترك: طي الشريط الجانبي وحفظ حالته. بلا اعتماديات خارجية. */
(function () {
  var shell = document.getElementById("shell"), btn = document.getElementById("nav-toggle");
  if (!shell || !btn) return;
  try { if (localStorage.getItem("uas-nav") === "mini") shell.classList.add("is-mini"); } catch (e) {}
  btn.addEventListener("click", function () {
    var mini = shell.classList.toggle("is-mini");
    btn.setAttribute("aria-expanded", mini ? "false" : "true");
    try { localStorage.setItem("uas-nav", mini ? "mini" : "full"); } catch (e) {}
  });
})();

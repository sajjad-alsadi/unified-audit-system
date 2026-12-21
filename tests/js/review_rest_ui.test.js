/* اختبارات سلوكية لإصلاحات مراجعة الواجهة (و-01 إلى و-15) على static/js/app.js بلا متصفح: DOM زائف خفيف بلا اعتماديات.
   التشغيل: node tests/js/review_rest_ui.test.js [معرّف السيناريو] — تُستدعى من tests.test_review_rest_ui لكل ملاحظة على حدة. */
"use strict";

function FakeNode(opts) {
  opts = opts || {};
  this.tag = opts.tag || "div";
  this.attrs = opts.attrs || {};
  this.classes = new Set(opts.classes || []);
  this.listeners = {};
  this.qs = {};
  this.qsa = {};
  this.children = [];
  this.parent = null;
  this.hidden = false;
  this.checked = false;
  this.disabled = false;
  this.value = opts.value || "";
  this.textContent = "";
  var self = this;
  this.style = { setProperty: function () {} };
  this.classList = {
    add: function (c) { self.classes.add(c); },
    remove: function () {
      for (var i = 0; i < arguments.length; i++) self.classes.delete(arguments[i]);
    },
    toggle: function (c, force) {
      var has = self.classes.has(c);
      var next = force === undefined ? !has : force;
      if (next) self.classes.add(c); else self.classes.delete(c);
      return next;
    },
    contains: function (c) { return self.classes.has(c); },
  };
}
FakeNode.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
FakeNode.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
FakeNode.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
FakeNode.prototype.hasAttribute = function (k) { return k in this.attrs; };
FakeNode.prototype.addEventListener = function (t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); };
FakeNode.prototype.querySelector = function (sel) { return this.qs[sel] || null; };
FakeNode.prototype.querySelectorAll = function (sel) { return this.qsa[sel] || []; };
FakeNode.prototype.appendChild = function (c) { c.parent = this; this.children.push(c); return c; };
FakeNode.prototype.focus = function () {};
FakeNode.prototype._match = function (sel) { return (this.matchTags || []).indexOf(sel) > -1; };
Object.defineProperty(FakeNode.prototype, "id", { get: function () { return this.attrs.id || ""; } });
FakeNode.prototype.matches = function (sel) { return this._match(sel); };
FakeNode.prototype.closest = function (sel) {
  var node = this;
  while (node) {
    if (node._match(sel)) return node;
    node = node.parent;
  }
  return null;
};
Object.defineProperty(FakeNode.prototype, "innerHTML", {
  set: function () { this.children = []; },
  get: function () { return ""; },
});
FakeNode.prototype.insertBefore = function (c) { c.parent = this; this.children.unshift(c); return c; };
FakeNode.prototype.insertAdjacentElement = function (pos, c) { c.parent = this.parent; (this.siblings = this.siblings || []).push(c); return c; };
FakeNode.prototype.remove = function () { this.removed = true; if (this.parent) this.parent.children = this.parent.children.filter((n) => n !== this); };
FakeNode.prototype.dispatch = function (type, ev) {
  ev = ev || {};
  ev.type = type;
  ev.target = ev.target || this;
  ev.preventDefault = ev.preventDefault || function () { ev.defaultPrevented = true; };
  ev.stopPropagation = ev.stopPropagation || function () {};
  (this.listeners[type] || []).slice().forEach(function (fn) { fn(ev); });
  return ev;
};

function makeDocument(lang) {
  var doc = {
    listeners: {},
    byId: {},
    qs: {},
    qsa: {},
    body: new FakeNode({ tag: "body" }),
    documentElement: new FakeNode({ tag: "html", attrs: { lang: lang || "ar" } }),
    createElement: function (tag) { return new FakeNode({ tag: tag }); },
    addEventListener: function (t, fn) { (doc.listeners[t] = doc.listeners[t] || []).push(fn); },
    getElementById: function (id) { return doc.byId[id] || null; },
    querySelector: function (sel) { return doc.qs[sel] || null; },
    querySelectorAll: function (sel) { return doc.qsa[sel] || []; },
    dispatch: function (type, ev) {
      ev = ev || {};
      ev.type = type;
      ev.preventDefault = ev.preventDefault || function () { ev.defaultPrevented = true; };
      ev.stopPropagation = ev.stopPropagation || function () {};
      (doc.listeners[type] || []).slice().forEach(function (fn) { fn(ev); });
      return ev;
    },
  };
  Object.defineProperty(doc.documentElement, "lang", { get: function () { return this.attrs.lang || ""; } });
  doc.body.parent = doc.documentElement;
  return doc;
}

function makeStorage() {
  var map = {};
  return {
    getItem: function (k) { return k in map ? map[k] : null; },
    setItem: function (k, v) { map[k] = String(v); },
    removeItem: function (k) { delete map[k]; },
  };
}

function loadApp(doc, extraWindow) {
  var fs = require("fs");
  var path = require("path");
  var src = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "app.js"), "utf-8");
  var window = {
    matchMedia: function () { return { matches: false, addEventListener: function () {} }; },
    addEventListener: function () {},
    location: { href: "http://testserver/x/", assign: function (u) { window.assigned = u; }, reload: function () { window.reloaded = true; } },
    Intl: Intl,
  };
  Object.assign(window, extraWindow || {});
  var fn = new Function("window", "document", "localStorage", "XMLHttpRequest", "DOMParser", "FormData", src);
  fn(window, doc, makeStorage(), window.XMLHttpRequest, window.DOMParser, function FakeFormData(form) { this.form = form; });
  return window;
}

var scenarios = {};
function scenario(id, fn) { scenarios[id] = fn; }

/* و-06: العد التنازلي لا يستعمل «و» العربية في الواجهة الإنكليزية، وصيغ الجمع من Intl.PluralRules للغة الصفحة */
function deadlineEl(doc, ms) {
  var el = new FakeNode({ tag: "span", attrs: {
    "data-deadline": new Date(Date.now() + ms).toISOString(),
    "data-prefix": "Remaining", "data-day-one": "1 day", "data-day-two": "2 days", "data-day-few": "days", "data-day-many": "days",
    "data-hour-one": "1 hour", "data-hour-two": "2 hours", "data-hour-few": "hours", "data-hour-many": "hours",
  } });
  doc.qsa[".uas-deadline[data-deadline]"] = [el];
  return el;
}
scenario("w06", function (check) {
  var H = 3600000, slack = 5 * 60000;
  var doc = makeDocument("en");
  doc.body.setAttribute("data-list-pair", "{a} and {b}");
  var el = deadlineEl(doc, 3 * 24 * H + 5 * H + slack);
  loadApp(doc);
  check("w06 english countdown joins with the translated pair, no Arabic waw", el.textContent === "Remaining 3 days and 5 hours");

  var doc2 = makeDocument("en");
  var el2 = deadlineEl(doc2, 1 * 24 * H + 2 * H + slack);
  loadApp(doc2);
  check("w06 english without the pair attribute never uses the Arabic waw", el2.textContent.indexOf("و") === -1 && /1 day.*2 hours/.test(el2.textContent));

  var doc3 = makeDocument("ar");
  doc3.body.setAttribute("data-list-pair", "{a} و{b}");
  var el3 = new FakeNode({ tag: "span", attrs: {
    "data-deadline": new Date(Date.now() + 101 * 24 * H + slack).toISOString(),
    "data-prefix": "متبقٍ", "data-day-one": "يوم واحد", "data-day-two": "يومان", "data-day-few": "أيام", "data-day-many": "يوماً", "data-day-other": "يوم",
  } });
  doc3.qsa[".uas-deadline[data-deadline]"] = [el3];
  loadApp(doc3);
  check("w06 arabic 101 uses the plural 'other' form", el3.textContent === "متبقٍ 101 يوم");
});

/* و-01: رفع الأدلة عبر XHR يقرأ رسائل الاستجابة: الرفض يظهر في الصفحة، والنجاح ينتقل ثم يُعرض تنبيهه */
function FakeXHR() { FakeXHR.last = this; this.listeners = {}; this.headers = {}; this.respHeaders = {}; var self = this;
  this.upload = { addEventListener: function () {} }; this.status = 0; this.responseURL = ""; this.responseText = "";
  this.addEventListener = function (t, fn) { (self.listeners[t] = self.listeners[t] || []).push(fn); }; }
FakeXHR.prototype.open = function (m, u) { this.method = m; this.url = u; };
FakeXHR.prototype.setRequestHeader = function (k, v) { this.headers[k] = v; };
FakeXHR.prototype.getResponseHeader = function (k) { return this.respHeaders[k.toLowerCase()] || null; };
FakeXHR.prototype.send = function () { this.sent = true; };
FakeXHR.prototype.abort = function () {};
FakeXHR.prototype.respond = function (status, url, type, body) {
  this.status = status; this.responseURL = url; this.respHeaders["content-type"] = type; this.responseText = body;
  (this.listeners.load || []).forEach(function (fn) { fn({}); });
};
function FakeDOMParser() {}
FakeDOMParser.prototype.parseFromString = function (html) {
  var nodes = [], re = /<div class="([^"]*)"[^>]*data-toast[^>]*>([^<]*)<\/div>/g, m;
  while ((m = re.exec(html))) nodes.push(new FakeNode({ attrs: { "class": m[1] } })), nodes[nodes.length - 1].textContent = m[2];
  return { querySelectorAll: function (sel) { return sel === "[data-toast]" ? nodes : []; } };
};
function uploadSetup(storage, href) {
  var doc = makeDocument("ar");
  doc.createElement = function (tag) {
    var n = new FakeNode({ tag: tag });
    n.qs = { "span": new FakeNode(), ".uas-upload-progress__text": new FakeNode(), "[data-upload-cancel]": new FakeNode() };
    return n;
  };
  var form = new FakeNode({ tag: "form", attrs: { action: "/wp/1/evidence/", "data-error-label": "GENERIC" } });
  var input = new FakeNode({ tag: "input" });
  input.files = [{ size: 10 }];
  form.qs = { 'input[type="file"]': input, "[name=csrfmiddlewaretoken]": new FakeNode({ value: "tok" }) };
  doc.qsa["form[data-upload-progress]"] = [form];
  var win = loadApp(doc, { XMLHttpRequest: FakeXHR, DOMParser: FakeDOMParser, sessionStorage: storage, URL: URL,
    location: { href: href || "http://testserver/wp/1/", assign: function (u) { win.assigned = u; } } });
  form.dispatch("submit");
  var err = form.children.filter(function (c) { return c.getAttribute("role") === "alert"; })[0];
  return { win: win, form: form, err: err, xhr: FakeXHR.last, input: input };
}
var HTML = "text/html; charset=utf-8";
scenario("w01", function (check) {
  var storage = makeStorage();
  var a = uploadSetup(storage);
  check("w01 XHR marks itself as asynchronous", a.xhr.headers["X-Requested-With"] === "XMLHttpRequest");
  a.xhr.respond(200, "http://testserver/wp/1/", HTML,
    '<main id="main"><div class="uas-toast alert alert-error" role="alert" data-toast>رُفض رفع الدليل لمخالفة قواعد الرفع.</div></main>');
  check("w01 rejection message shown in the page", a.err && !a.err.hidden && a.err.textContent === "رُفض رفع الدليل لمخالفة قواعد الرفع.");
  check("w01 rejection does not navigate away", a.win.assigned === undefined);
  check("w01 rejection clears the chosen file", a.input.value === "");

  var b = uploadSetup(storage);
  b.xhr.respond(200, "http://testserver/wp/1/", HTML,
    '<div class="uas-toast alert alert-success" role="status" aria-live="polite" data-toast>تم رفع الدليل.</div>');
  check("w01 success navigates to the redirect target", b.win.assigned === "http://testserver/wp/1/");
  check("w01 success message kept for the next page", (storage.getItem("uas-flash") || "").indexOf("تم رفع الدليل.") !== -1);

  var doc = makeDocument("ar");
  var main = new FakeNode({ tag: "main", attrs: { id: "main" } });
  doc.byId.main = main;
  loadApp(doc, { sessionStorage: storage, location: { href: "http://testserver/wp/1/#ev", assign: function () {} } });
  var toast = main.children[0];
  check("w01 kept success message rendered as a toast after navigation",
    !!toast && toast.textContent === "تم رفع الدليل." && /alert-success/.test(toast.className) && toast.hasAttribute("data-toast"));
  check("w01 kept message is consumed once", storage.getItem("uas-flash") === null);

  var c = uploadSetup(storage);
  c.xhr.respond(200, "http://testserver/wp/1/", HTML, '<div class="uas-toast alert alert-success" data-toast><b>x</b></div>');
  var doc2 = makeDocument("ar");
  var main2 = new FakeNode({ tag: "main", attrs: { id: "main" } });
  doc2.byId.main = main2;
  loadApp(doc2, { sessionStorage: storage, location: { href: "http://testserver/other/", assign: function () {} } });
  check("w01 kept message is not shown on another page", main2.children.length === 0);

  var d = uploadSetup(makeStorage());
  d.xhr.respond(400, "http://testserver/wp/1/evidence/", "application/json",
    JSON.stringify({ messages: [{ level: "error", text: "رقم بطاقة دفع في الملف" }] }));
  check("w01 JSON rejection messages shown", !d.err.hidden && d.err.textContent === "رقم بطاقة دفع في الملف");

  var js = makeStorage(), f = uploadSetup(js);
  f.xhr.respond(200, "http://testserver/wp/1/evidence/", "application/json",
    JSON.stringify({ messages: [{ level: "success", text: "تم" }], redirect: "/wp/1/" }));
  check("w01 JSON success follows the same-origin redirect", f.win.assigned === "http://testserver/wp/1/" &&
    JSON.parse(js.getItem("uas-flash")).u === "http://testserver/wp/1/");
  var g = uploadSetup(makeStorage());
  g.xhr.respond(200, "http://testserver/wp/1/evidence/", "application/json", JSON.stringify({ redirect: "//evil.example/" }));
  check("w01 JSON redirect to another origin is ignored", g.win.assigned === "http://testserver/wp/1/evidence/");

  var e = uploadSetup(makeStorage());
  e.xhr.respond(500, "http://testserver/wp/1/evidence/", HTML, "<h1>Server Error</h1>");
  check("w01 response without messages keeps the generic error", !e.err.hidden && e.err.textContent === "GENERIC");
});

/* و-03: الضغط المطوّل له بديل يعمل بقارئ الشاشة والتحكم الصوتي (نقرة بلا مؤشر تفتح #uas-confirm)، ويبقى الضغط المطوّل للمؤشر */
function holdSetup() {
  global.requestAnimationFrame = function () { return 1; };
  global.cancelAnimationFrame = function () {};
  var doc = makeDocument("ar");
  var form = new FakeNode({ tag: "form", attrs: { "data-hold-confirm": "هل تريد سحب هذا الدليل؟" } });
  form.dataset = {};
  form.requestSubmit = function () { form.submitted = (form.submitted || 0) + 1; };
  var btn = new FakeNode({ tag: "button", attrs: { type: "submit" } });
  form.qs = { "button[type=submit]": btn };
  doc.qsa["form[data-hold-confirm]"] = [form];
  var dlg = new FakeNode({ tag: "dialog", attrs: { id: "uas-confirm" } });
  var ok = new FakeNode({ attrs: { "data-confirm-ok": "" } }), cancel = new FakeNode({ attrs: { "data-confirm-cancel": "" } });
  var text = new FakeNode();
  [ok, cancel].forEach(function (b) { b.matchTags = ["[data-confirm-ok],[data-confirm-cancel]"]; b.parent = dlg; });
  dlg.qs = { "[data-confirm-ok]": ok, "[data-confirm-cancel]": cancel, "#uas-confirm-text": text };
  dlg.contains = function (n) { return n === ok || n === cancel; };
  dlg.showModal = function () { dlg.opened = (dlg.opened || 0) + 1; };
  dlg.close = function () { dlg.closed = true; };
  doc.byId["uas-confirm"] = dlg;
  loadApp(doc);
  return { doc: doc, form: form, btn: btn, dlg: dlg, ok: ok, cancel: cancel, text: text };
}
scenario("w03", function (check) {
  var a = holdSetup();
  var ev = a.btn.dispatch("click", { detail: 0 });
  check("w03 click without a pointer opens the confirm dialog", a.dlg.opened === 1 && a.text.textContent === "هل تريد سحب هذا الدليل؟");
  check("w03 that click does not submit by itself", ev.defaultPrevented === true && !a.form.submitted);
  a.doc.dispatch("click", { target: a.ok });
  check("w03 confirming in the dialog submits the form once", a.form.submitted === 1 && a.form.dataset.confirmed === "1");
  var after = a.form.dispatch("submit");
  check("w03 confirmed submit is not blocked", after.defaultPrevented !== true);

  var b = holdSetup();
  b.btn.dispatch("click", { detail: 0 });
  b.doc.dispatch("click", { target: b.cancel });
  check("w03 cancelling the dialog does not submit", !b.form.submitted && b.form.dataset.confirmed === undefined);

  var c = holdSetup();
  c.btn.dispatch("pointerdown", { pointerType: "mouse" });
  c.btn.dispatch("pointerup", { pointerType: "mouse" });
  var tap = c.btn.dispatch("click", { detail: 1 });
  check("w03 a short pointer press still requires the hold (no dialog)", !c.dlg.opened && tap.defaultPrevented === true && !c.form.submitted);
  var blocked = c.form.dispatch("submit");
  check("w03 unconfirmed submit stays blocked", blocked.defaultPrevented === true);
});

/* و-09: التنبيه المؤقت يُنسخ إلى المنطقة الحية، وله زر إغلاق، ولا يختفي أثناء مرور المؤشر أو التركيز عليه */
function fakeTimers() {
  var queue = [], now = 0, id = 0;
  return {
    setTimeout: function (fn, ms) { queue.push({ id: ++id, at: now + (ms || 0), fn: fn }); return id; },
    clearTimeout: function (t) { queue = queue.filter(function (q) { return q.id !== t; }); },
    advance: function (ms) {
      now += ms;
      var due = queue.filter(function (q) { return q.at <= now; });
      queue = queue.filter(function (q) { return q.at > now; });
      due.forEach(function (q) { q.fn(); });
    },
  };
}
scenario("w09", function (check) {
  var timers = fakeTimers(), realSet = global.setTimeout, realClear = global.clearTimeout;
  global.setTimeout = timers.setTimeout; global.clearTimeout = timers.clearTimeout;
  try {
    var doc = makeDocument("ar");
    doc.body.setAttribute("data-toast-close", "إغلاق");
    var live = new FakeNode({ attrs: { id: "uas-live" } });
    doc.byId["uas-live"] = live;
    var main = new FakeNode({ tag: "main", attrs: { id: "main" } });
    var toast = new FakeNode({ attrs: { "data-toast": "", role: "status" }, classes: ["uas-toast", "alert", "alert-success"] });
    toast.textContent = "تم حفظ الملاحظة.";
    main.appendChild(toast);
    var err = new FakeNode({ attrs: { "data-toast": "", role: "alert" }, classes: ["uas-toast", "alert", "alert-error"] });
    err.textContent = "تعذّر الحفظ.";
    main.appendChild(err);
    doc.qsa["[data-toast]"] = [toast, err];
    doc.qsa["[data-toast]:not(.alert-error):not(.alert-danger)"] = [toast];
    loadApp(doc);
    timers.advance(300);
    check("w09 toast text copied to the live region", live.textContent.indexOf("تم حفظ الملاحظة.") !== -1);
    check("w09 error toast text copied to the live region", live.textContent.indexOf("تعذّر الحفظ.") !== -1);
    var close = toast.children.filter(function (c) { return c.tag === "button"; })[0];
    check("w09 toast has a labelled close button", !!close && close.getAttribute("aria-label") === "إغلاق" && close.getAttribute("type") === "button");
    var errClose = err.children.filter(function (c) { return c.tag === "button"; })[0];
    check("w09 error toast also has a close button", !!errClose);
    toast.dispatch("mouseenter");
    timers.advance(20000);
    check("w09 toast stays while hovered", !toast.removed);
    toast.dispatch("mouseleave");
    timers.advance(20000);
    check("w09 toast expires after the pointer leaves", toast.removed === true);
    errClose.dispatch("click");
    check("w09 close button removes the toast", err.removed === true);
  } finally {
    global.setTimeout = realSet; global.clearTimeout = realClear;
  }
});

/* و-14: طلب HTMX جزئي (تصفية) تعود له صفحة كاملة بلا هيكل التطبيق (صفحة الدخول بعد انتهاء الجلسة) يتحول إلى تنقل كامل */
function swapEvent(boosted, status, url, body) {
  return { detail: { boosted: boosted, shouldSwap: true, xhr: { status: status, responseURL: url, responseText: body,
    getResponseHeader: function (k) { return k === "Content-Type" ? "text/html; charset=utf-8" : null; } } } };
}
scenario("w14", function (check) {
  var doc = makeDocument("ar");
  var win = loadApp(doc);
  var login = swapEvent(false, 200, "http://testserver/login/?next=/audit-log/",
    '<!DOCTYPE html>\n<html lang="ar"><head></head><body><main id="main" class="uas-auth"><form></form></main></body></html>');
  doc.dispatch("htmx:beforeSwap", login);
  check("w14 login page is not swapped into the results region", login.detail.shouldSwap === false);
  check("w14 full navigation to the login page instead", win.assigned === "http://testserver/login/?next=/audit-log/");

  var doc2 = makeDocument("ar");
  var win2 = loadApp(doc2);
  var frag = swapEvent(false, 200, "http://testserver/audit-log/?q=x", '<table class="table"><tr><td>1</td></tr></table>');
  doc2.dispatch("htmx:beforeSwap", frag);
  check("w14 ordinary fragment is swapped as before", frag.detail.shouldSwap === true && win2.assigned === undefined);
});

/* و-15: الاختصارات تعمل بلوحة المفاتيح العربية (e.code لا e.key وحده) */
function shortcutsSetup() {
  var doc = makeDocument("ar");
  var palette = new FakeNode({ tag: "dialog" });
  palette.showModal = function () { palette.opened = true; };
  var help = new FakeNode({ tag: "dialog" });
  help.showModal = function () { help.opened = true; };
  doc.byId["uas-palette"] = palette; doc.byId["uas-shortcuts"] = help;
  doc.byId["uas-palette-input"] = new FakeNode({ tag: "input" });
  doc.byId["uas-palette-list"] = new FakeNode({ tag: "ul" });
  var search = new FakeNode({ tag: "input" });
  search.focus = function () { search.focused = true; };
  doc.qs[".uas-search input[name='q']"] = search;
  loadApp(doc);
  var key = function (opts) { opts.target = doc.body; return doc.dispatch("keydown", opts); };
  return { palette: palette, help: help, search: search, key: key };
}
scenario("w15", function (check) {
  var a = shortcutsSetup();
  a.key({ key: "ن", code: "KeyK", ctrlKey: true });
  check("w15 Ctrl+K opens the palette on the Arabic layout", a.palette.opened === true);
  var b = shortcutsSetup();
  b.key({ key: "؟", code: "Slash", shiftKey: true });
  check("w15 Shift+/ (Arabic ؟) opens the shortcuts help", b.help.opened === true);
  var c = shortcutsSetup();
  c.key({ key: "ظ", code: "Slash" });
  check("w15 the / key focuses search on the Arabic layout", c.search.focused === true);
  var d = shortcutsSetup();
  d.key({ key: "k", code: "KeyK", ctrlKey: true });
  d.key({ key: "/", code: "Slash" });
  check("w15 Latin layout keeps working", d.palette.opened === true);
  var e = shortcutsSetup();
  e.key({ key: "ن", code: "KeyK" });
  check("w15 a plain letter does not open the palette", !e.palette.opened);
});

/* @@SCENARIOS@@ */

/* RUNNER */
(async function () {
  var only = process.argv[2];
  var ids = Object.keys(scenarios).filter(function (id) { return !only || id === only; });
  if (only && !ids.length) { console.error("unknown scenario: " + only); process.exit(2); }
  var failures = [], passed = 0;
  var check = function (name, cond) { if (cond) passed++; else failures.push(name); };
  for (var i = 0; i < ids.length; i++) {
    try { await scenarios[ids[i]](check); } catch (err) { failures.push(ids[i] + " threw: " + (err && err.stack || err)); }
  }
  console.log("passed: " + passed + ", failed: " + failures.length);
  failures.forEach(function (f) { console.error("FAIL: " + f); });
  process.exit(failures.length ? 1 : 0);
})();

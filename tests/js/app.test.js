/* اختبارات سلوكية لوحدة static/js/app.js بلا متصفح: DOM زائف خفيف بلا اعتماديات.
   التشغيل: node tests/js/app.test.js — تُستدعى تلقائياً من tests.test_ui_microinteractions */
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

function makeDocument() {
  var doc = {
    listeners: {},
    byId: {},
    qs: {},
    qsa: {},
    body: new FakeNode({ tag: "body" }),
    documentElement: new FakeNode({ tag: "html" }),
    createElement: function (tag) { return new FakeNode({ tag: tag }); },
    addEventListener: function (t, fn) { (doc.listeners[t] = doc.listeners[t] || []).push(fn); },
    getElementById: function (id) { return doc.byId[id] || null; },
    querySelector: function (sel) { return doc.qs[sel] || null; },
    querySelectorAll: function (sel) { return doc.qsa[sel] || []; },
  };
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

function loadApp(doc, storage, mediaMatches) {
  var fs = require("fs");
  var path = require("path");
  var src = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "app.js"), "utf-8");
  var window = {
    matchMedia: function () { return { matches: !!mediaMatches, addEventListener: function () {} }; },
    addEventListener: function () {},
    location: { assign: function () {} },
  };
  var fn = new Function("window", "document", "localStorage", src);
  fn(window, doc, storage);
  return window;
}

(async function () {
var failures = [];
var passed = 0;
function check(name, cond) {
  if (cond) { passed++; return; }
  failures.push(name);
}

/* 1) OTP: اهتزاز عند وجود رسالة خطأ، ولا اهتزاز بلا خطأ، ولا انهيار بلا نموذج */
function otpScenario(withError, withForm) {
  var doc = makeDocument();
  var group = new FakeNode({ tag: "div", attrs: { "data-otp": "" } });
  doc.qsa["[data-otp]"] = [group];
  var boxes = [];
  for (var i = 0; i < 6; i++) {
    var box = new FakeNode({ tag: "input" });
    box.matchTags = ['input[type="checkbox"][name="ids"]'];
    group.qsa["[data-otp-box]"] = group.qsa["[data-otp-box]"] || [];
    group.qsa["[data-otp-box]"].push(box);
    boxes.push(box);
  }
  group.qs["input[type=hidden]"] = new FakeNode({ tag: "input", attrs: { type: "hidden", id: "code" } });
  if (withForm) {
    var form = new FakeNode({ tag: "form" });
    form.matchTags = ["form"];
    group.parent = form;
    if (withError) form.qs[".errorlist, [role=alert]"] = new FakeNode({ tag: "ul" });
  }
  loadApp(doc, makeStorage(), false);
  return group;
}
var g1 = otpScenario(true, true);
check("otp shakes on error", g1.classes.has("uas-otp-shake"));
var g2 = otpScenario(false, true);
check("otp calm without error", !g2.classes.has("uas-otp-shake"));
var g3 = otpScenario(true, false);
check("otp without form does not crash nor shake", !g3.classes.has("uas-otp-shake"));

/* 1-ب) سجل التهيئة UAS.init: يهيّئ العنصر مرة واحدة حتى لو أُعيد التشغيل، ويهيّئ الجديد عند UAS.run */
(function () {
  var doc = makeDocument();
  var win = loadApp(doc, makeStorage(), false);
  check("UAS registry is exposed", !!(win.UAS && typeof win.UAS.init === "function" && typeof win.UAS.run === "function"));
  var first = new FakeNode({ tag: "i" });
  doc.qsa["[data-probe]"] = [first];
  var calls = 0;
  win.UAS.init("probe", "[data-probe]", function () { calls++; });
  win.UAS.run(doc);
  win.UAS.run(doc);
  check("UAS.init initializes an element exactly once", calls === 1);
  doc.qsa["[data-probe]"] = [first, new FakeNode({ tag: "i" })];
  win.UAS.run(doc);
  check("UAS.run initializes only the new element", calls === 2);
  check("no unsaved changes without guarded forms", win.UAS.hasUnsavedChanges() === false);
})();

/* 2) مؤشر التقدم: بنية أحداث HTMX الفعلية (detail.xhr) — تزامن بترتيب انتهاء معكوس،
   إجهاض وفشل إرسال، منع الخصم المكرر للطلب نفسه، والإلغاء قبل الإرسال لا يزيد العداد */
function makeXhr() { return { id: "xhr-" + Math.random() }; }
async function progressScenario() {
  var doc = makeDocument();
  var bar = new FakeNode({ tag: "div", attrs: { id: "uas-progress" } });
  doc.byId["uas-progress"] = bar;
  loadApp(doc, makeStorage(), false);
  var fire = function (type, xhr) {
    (doc.body.listeners[type] || []).forEach(function (fn) {
      fn({ type: type, detail: { target: new FakeNode(), xhr: xhr }, preventDefault: function () {} });
    });
  };
  return { bar: bar, fire: fire };
}
var p = await progressScenario();
var xhrA = makeXhr(), xhrB = makeXhr();
p.fire("htmx:beforeSend", xhrA);
p.fire("htmx:beforeSend", xhrB);
await new Promise(function (r) { setTimeout(r, 250); });
check("progress visible with two concurrent requests", p.bar.classes.has("is-active"));
p.fire("htmx:afterRequest", xhrB);
check("progress stays visible after second request finishes first", p.bar.classes.has("is-active") && !p.bar.classes.has("is-done"));
p.fire("htmx:afterRequest", xhrA);
check("progress completes after last request finishes", p.bar.classes.has("is-done"));

/* إلغاء قبل الإرسال: beforeRequest وحده (preventDefault في htmx) لا يزيد العداد ولا يظهر المؤشر */
var pk = await progressScenario();
pk.fire("htmx:beforeRequest", makeXhr());
await new Promise(function (r) { setTimeout(r, 300); });
check("cancelled before send never shows the bar (counter untouched)", !pk.bar.classes.has("is-active") && !pk.bar.classes.has("is-done"));

/* إنهاء بمعرّف غير معروف: لا يغيّر عداد الطلبات النشطة */
var pu = await progressScenario();
var xu = makeXhr();
pu.fire("htmx:beforeSend", xu);
await new Promise(function (r) { setTimeout(r, 250); });
pu.fire("htmx:afterRequest", makeXhr());
check("unknown xhr finish does not change the active counter", pu.bar.classes.has("is-active") && !pu.bar.classes.has("is-done"));
pu.fire("htmx:afterRequest", xu);
await new Promise(function (r) { setTimeout(r, 300); });
check("counter still balances after unknown finish was ignored", !pu.bar.classes.has("is-active") && !pu.bar.classes.has("is-done"));

/* إنهاء مكرر للطلب نفسه: afterRequest ثم sendError بنفس ترتيب htmx 1.9.12 — الخصم مرة واحدة */
var pd = await progressScenario();
var x1 = makeXhr(), x2 = makeXhr();
pd.fire("htmx:beforeSend", x1);
pd.fire("htmx:beforeSend", x2);
await new Promise(function (r) { setTimeout(r, 250); });
pd.fire("htmx:afterRequest", x1);
pd.fire("htmx:sendError", x1); /* إنهاء مكرر للطلب نفسه: لا خصم إضافي */
check("second request still active after duplicate finish of the first", pd.bar.classes.has("is-active") && !pd.bar.classes.has("is-done"));
pd.fire("htmx:afterRequest", x2);
check("progress completes only after the real last request", pd.bar.classes.has("is-done"));
await new Promise(function (r) { setTimeout(r, 300); });
check("bar fully hidden after duplicate finish sequence", !pd.bar.classes.has("is-active") && !pd.bar.classes.has("is-done"));

var pa = await progressScenario();
var xh = makeXhr();
pa.fire("htmx:beforeSend", xh);
await new Promise(function (r) { setTimeout(r, 250); });
check("single request shows the bar", pa.bar.classes.has("is-active"));
pa.fire("htmx:afterRequest", xh); /* htmx 1.9.12: onabort يطلق afterRequest ثم sendAbort */
pa.fire("htmx:sendAbort", xh);
check("aborted request completes and hides the bar", pa.bar.classes.has("is-done"));

var pe = await progressScenario();
var xe = makeXhr();
pe.fire("htmx:beforeSend", xe);
pe.fire("htmx:afterRequest", xe); /* htmx 1.9.12: onerror يطلق afterRequest ثم sendError */
pe.fire("htmx:sendError", xe);
await new Promise(function (r) { setTimeout(r, 300); });
check("send error keeps the counter balanced (dedup per xhr)", !pe.bar.classes.has("is-active") && !pe.bar.classes.has("is-done"));

/* طلب جديد أثناء نافذة الإخفاء 250ms: يُلغى مؤقت الإخفاء وتُزال is-done فوراً ويبقى الشريط نشطاً */
var pr = await progressScenario();
var xr1 = makeXhr(), xr2 = makeXhr();
pr.fire("htmx:beforeSend", xr1);
await new Promise(function (r) { setTimeout(r, 250); });
pr.fire("htmx:afterRequest", xr1);
check("first request completes (is-done during hide window)", pr.bar.classes.has("is-done"));
pr.fire("htmx:beforeSend", xr2);
check("new request during hide window removes is-done immediately", !pr.bar.classes.has("is-done"));
check("new request during hide window keeps the bar active", pr.bar.classes.has("is-active"));
await new Promise(function (r) { setTimeout(r, 300); });
check("hide timer was cancelled: bar stays active past the hide window", pr.bar.classes.has("is-active") && !pr.bar.classes.has("is-done"));
pr.fire("htmx:afterRequest", xr2);
check("second request completes normally", pr.bar.classes.has("is-done"));
await new Promise(function (r) { setTimeout(r, 300); });
check("bar hides naturally after second request", !pr.bar.classes.has("is-active") && !pr.bar.classes.has("is-done"));

var pc = await progressScenario();
var xz = makeXhr();
pc.fire("htmx:beforeSend", xz);
pc.fire("htmx:afterRequest", xz);
await new Promise(function (r) { setTimeout(r, 300); });
check("counter balanced to zero after full cycle", !pc.bar.classes.has("is-active") && !pc.bar.classes.has("is-done"));
var xz2 = makeXhr();
pc.fire("htmx:beforeSend", xz2);
await new Promise(function (r) { setTimeout(r, 250); });
check("bar works again after full cycle (no negative drift)", pc.bar.classes.has("is-active"));

/* 3) التحديد الجماعي: تجاوز 100 يعطّل الزر ويُظهر حدّاً، و2 يعمل، وEsc يُلغي */
function bulkScenario(count) {
  var doc = makeDocument();
  var form = new FakeNode({ tag: "form", attrs: { id: "uas-bulk-start", method: "post" } });
  form.matchTags = ["[data-bulk-toolbar]"];
  doc.byId["uas-bulk-start"] = form;
  doc.qsa["[data-bulk-toolbar]"] = [form];
  doc.qs["[data-bulk-toolbar].is-open"] = form;
  var chips = new FakeNode();
  var counter = new FakeNode();
  var submit = new FakeNode({ tag: "button" });
  var limit = new FakeNode();
  form.qs["[data-bulk-chips]"] = chips;
  form.qs["[data-bulk-count]"] = counter;
  form.qs["[data-bulk-submit]"] = submit;
  form.qs["[data-bulk-limit]"] = limit;
  var boxes = [];
  for (var i = 0; i < count; i++) {
    var box = new FakeNode({ tag: "input", attrs: { type: "checkbox", name: "ids", form: "uas-bulk-start", "data-label": "مهمة " + i } });
    box.matchTags = ['input[type="checkbox"][name="ids"]'];
    box.checked = true;
    boxes.push(box);
  }
  doc.qsa['input[type="checkbox"][name="ids"][form="uas-bulk-start"]'] = boxes;
  doc.qs['input[type="checkbox"][data-bulk-all][form="uas-bulk-start"]'] = new FakeNode({ tag: "input" });
  loadApp(doc, makeStorage(), false);
  var fireChange = function (target) {
    (doc.listeners.change || []).forEach(function (fn) {
      try { fn({ target: target }); } catch (e) { failures.push("bulk change handler: " + e.message); }
    });
  };
  var fireKey = function (key) {
    (doc.listeners.keydown || []).forEach(function (fn) {
      try { fn({ key: key, target: doc.body, preventDefault: function () {} }); } catch (e) { failures.push("keydown handler: " + e.message); }
    });
  };
  return { form: form, counter: counter, submit: submit, limit: limit, boxes: boxes, fireChange: fireChange, fireKey: fireKey };
}
var b101 = bulkScenario(101);
b101.fireChange(b101.boxes[0]);
check("over 100 disables bulk submit", b101.submit.disabled === true);
check("over 100 shows the limit message", b101.limit.hidden === false);
var b2 = bulkScenario(2);
b2.fireChange(b2.boxes[0]);
check("2 selected keeps submit enabled", b2.submit.disabled === false);
check("2 selected hides the limit message", b2.limit.hidden === true);
b2.fireKey("Escape");
check("Escape clears the selection", b2.counter.textContent === "" && b2.boxes.every(function (b) { return !b.checked; }));

/* 4) السمة: فاتح ← داكن ← تلقائي مع حفظ الاختيار واتباع إعداد النظام في التلقائي */
function themeScenario() {
  var doc = makeDocument();
  var btn = new FakeNode({ tag: "button", attrs: { id: "theme-toggle", "data-label-light": "فاتح", "data-label-dark": "داكن", "data-label-auto": "تلقائي" } });
  doc.byId["theme-toggle"] = btn;
  var storage = makeStorage();
  loadApp(doc, storage, false);
  return {
    root: doc.documentElement,
    storage: storage,
    click: function () {
      (btn.listeners.click || []).forEach(function (fn) {
        try { fn({}); } catch (e) { failures.push("theme click handler: " + e.message); }
      });
    },
  };
}
var t = themeScenario();
check("initial state is auto (system light)", t.root.getAttribute("data-theme-state") === "auto" && !t.root.hasAttribute("data-theme"));
t.click();
check("first click goes explicit light (auto -> light)", t.root.getAttribute("data-theme-state") === "light" && !t.root.hasAttribute("data-theme"));
t.click();
check("second click goes dark", t.root.getAttribute("data-theme-state") === "dark" && t.root.getAttribute("data-theme") === "dark");
t.click();
check("third click returns to auto (follows system)", t.root.getAttribute("data-theme-state") === "auto" && !t.root.hasAttribute("data-theme"));
check("theme preference persisted", t.storage.getItem("uas-theme") === "auto");

console.log("passed: " + passed + ", failed: " + failures.length);
if (failures.length) {
  failures.forEach(function (f) { console.error("FAIL: " + f); });
  process.exit(1);
}

})();

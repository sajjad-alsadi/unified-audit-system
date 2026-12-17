// فاحص صفحة الواجهة (حاجز G4، tasks/plan-ui-reimagine.md §1.3). يُمرَّر كدالة إلى page.evaluate(opts).
// يعيد { check: [وصف...] }؛ المفاتيح الغائبة = لا مخالفة. لا يعدّل الصفحة إلا مؤقتاً (مسبار العناصر العائمة).
// هوامش العتبات (فيض 4px، تراكب 8px، اقتطاع 6px، لمس 43px، جدول 6px) أوسع من فارق عرض الخط بين Chromium المحلي وCI؛
// عتبات ضيقة (2-4px) قلبت نتائج الـratchet بين البيئتين فأفشلت ui-audit مرتين. الانزلاقات الأصغر تُراجَع بشرياً (G7).
(opts) => {
  const mobile = !!(opts && opts.mobile);
  const out = {};
  const add = (k, v) => { (out[k] = out[k] || []).push(v); };
  const visible = (e) => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05;
  };
  const inClosedDetails = (e) => { const d = e.closest('details'); return !!d && !d.open && !e.closest('summary'); };
  const decorative = (e) => !!e.closest('[aria-hidden="true"], svg');
  const desc = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/)[0] : '') +
    ':' + ((e.value || e.textContent || '').trim().slice(0, 16));
  const main = document.querySelector('main') || document.body;
  const els = [...main.querySelectorAll('*')].filter((e) => visible(e) && !inClosedDetails(e) && !decorative(e));

  // 1) فيض أفقي للصفحة
  if (document.documentElement.scrollWidth > innerWidth + 4) add('page_overflow_x', `${document.documentElement.scrollWidth}>${innerWidth}`);

  // 2) تراكب عناصر متجاورة (ورقية) — يستثني العناصر العائمة والثابتة والمخفية والمغلقة
  const floating = (e) => { for (let n = e; n && n !== document.body; n = n.parentElement) { const p = getComputedStyle(n).position; if (p === 'fixed' || p === 'sticky') return true; } return false; };
  const leaves = els.filter((e) => !floating(e) && (![...e.children].some((c) => visible(c)) || ['INPUT', 'SELECT', 'BUTTON', 'A', 'TEXTAREA', 'IMG'].includes(e.tagName))).slice(0, 600);
  // مستطيل العنصر مقصوصاً بحاويات التمرير/الإخفاء المحيطة؛ فالصف المقصوص داخل جدول بتمرير ليس متراكباً مع ما خارجه
  const visibleRect = (e) => {
    let r = e.getBoundingClientRect(); let left = r.left, top = r.top, right = r.right, bottom = r.bottom;
    for (let p = e.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (['visible'].includes(cs.overflowX) && ['visible'].includes(cs.overflowY)) continue;
      const c = p.getBoundingClientRect();
      left = Math.max(left, c.left); top = Math.max(top, c.top); right = Math.min(right, c.right); bottom = Math.min(bottom, c.bottom);
      if (right <= left || bottom <= top) return null;
    }
    return { left, top, right, bottom };
  };

  for (let i = 0; i < leaves.length; i++) for (let j = i + 1; j < leaves.length; j++) {
    const a = leaves[i], b = leaves[j]; if (a.contains(b) || b.contains(a)) continue;
    const r1 = visibleRect(a), r2 = visibleRect(b); if (!r1 || !r2) continue;
    const w = Math.min(r1.right, r2.right) - Math.max(r1.left, r2.left), h = Math.min(r1.bottom, r2.bottom) - Math.max(r1.top, r2.top);
    if (w > 8 && h > 8) add('overlap', `${desc(a)} ⨯ ${desc(b)} (${Math.round(w)}x${Math.round(h)})`);
  }

  // 3) نص مقتطع بلا تلميح
  for (const e of els) {
    const s = getComputedStyle(e);
    if (['INPUT', 'SELECT', 'TEXTAREA', 'HTML', 'BODY', 'TABLE'].includes(e.tagName)) continue;
    if (s.overflowX === 'auto' || s.overflowX === 'scroll' || s.overflowX === 'visible') continue;
    if (e.scrollWidth > e.clientWidth + 6 && (e.textContent || '').trim() && !e.title) add('clipped_text', desc(e));
  }

  // 4) عناصر ثابتة ظاهرة خارج الإطار الأفقي
  for (const e of document.querySelectorAll('body *')) {
    if (getComputedStyle(e).position !== 'fixed' || !visible(e)) continue;
    const r = e.getBoundingClientRect();
    if (r.left < -1 || r.right > innerWidth + 1) add('fixed_outside_viewport', `${desc(e)} [${Math.round(r.left)},${Math.round(r.right)}]/${innerWidth}`);
  }

  // 5) مسبار العناصر العائمة: التوست وتنبيه الخمول يُعرضان مؤقتاً لقياس موضعهما الحقيقي
  const probes = [];
  const toast = document.createElement('div'); toast.className = 'uas-toast alert alert-success'; toast.setAttribute('role', 'status'); toast.textContent = 'اختبار'; toast.dataset.auditProbe = '1';
  document.body.appendChild(toast); probes.push([toast, null]);
  const banner = document.getElementById('uas-session-banner');
  if (banner) { probes.push([banner, banner.hidden]); banner.hidden = false; }
  for (const [e] of probes) {
    const r = e.getBoundingClientRect();
    if (r.left < -1 || r.right > innerWidth + 1) add('floating_probe_outside_viewport', `${desc(e)} [${Math.round(r.left)},${Math.round(r.right)}]/${innerWidth}`);
  }
  toast.remove(); if (banner) banner.hidden = probes.find((p) => p[0] === banner)[1];

  // 6) أهداف اللمس (الجوال): عناصر تفاعلية رئيسية أصغر من 44px
  if (mobile) {
    for (const e of els.filter((x) => x.matches('.btn, button, select, input:not([type=hidden]):not([type=checkbox]):not([type=radio]), .uas-nav__link, .uas-topbar__btn'))) {
      const r = e.getBoundingClientRect(); if (Math.min(r.width, r.height) < 43) add('touch_target_small', `${desc(e)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  }

  // 7) حقول أقصر من ارتفاع التحكم المدمج
  for (const e of els.filter((x) => x.matches('select, input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=file])'))) {
    const h = e.getBoundingClientRect().height; if (h < 30) add('control_too_short', `${desc(e)} h=${Math.round(h)}`);
  }

  // 7ج) ارتفاع التحكمات على سلّم الأحجام (--control-h 40 · --control-h-sm 32 · --touch-min 44) خارج خلايا الجداول وOTP؛ الخلايا لـ cell-control (P1-ج)
  for (const e of els.filter((x) => x.matches('.btn, select, input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=file]):not([type=range]):not([type=color])'))) {
    if (e.closest('td, th, .uas-otp')) continue;
    const h = e.getBoundingClientRect().height;
    if (![32, 40, 44].some((size) => Math.abs(h - size) <= 1.5)) add('control_height_off_scale', `${desc(e)} h=${Math.round(h)}`);
  }

  // 7ب) حقل ممتد بعرض الصفحة: الحد من رموز عرض الحقول (--field-w 32rem، --field-w-sm 12rem، --field-w-wide 48rem) مع هامش
  // (خارج الفلاتر والخلايا وOTP والحوارات)
  for (const e of els.filter((x) => x.matches('select, textarea, input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]):not([type=image])'))) {
    if (e.closest('.uas-filters, td, th, .uas-otp, dialog')) continue;
    const w = e.getBoundingClientRect().width;
    const short = ['number', 'date', 'time', 'datetime-local'].includes(e.type);
    const limit = e.tagName === 'TEXTAREA' ? 776 : short ? 220 : 520;
    if (w > limit) add('field_too_wide', `${desc(e)} w=${Math.round(w)}>${limit}`);
  }

  // 7د) مواضع الأزرار (Q8): الهدّام لا يجاور الرئيسي (أقل من 16px على الصف نفسه)، والرئيسي أول مجموعة إجراءات النموذج عند بداية السطر
  const rtl = getComputedStyle(document.documentElement).direction === 'rtl';
  const btns = els.filter((e) => e.matches('.btn')).map((e) => ({ e, r: e.getBoundingClientRect(), v: e.getAttribute('data-variant') }));
  for (let i = 0; i < btns.length; i++) for (let j = i + 1; j < btns.length; j++) {
    const [a, b] = [btns[i], btns[j]]; if (!((a.v === 'primary' && b.v === 'destructive') || (a.v === 'destructive' && b.v === 'primary'))) continue;
    const sameRow = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top) > 4;
    const gap = Math.max(a.r.left, b.r.left) - Math.min(a.r.right, b.r.right);
    if (sameRow && gap < 16) add('destructive_next_to_primary', `${desc(a.e)} ↔ ${desc(b.e)} gap=${Math.round(gap)}`);
  }
  for (const f of main.querySelectorAll('form')) {
    if (f.closest('.uas-filters') || f.matches('.uas-filters, .uas-command-form') || inClosedDetails(f)) continue;
    const mine = btns.filter((x) => f.contains(x.e));
    for (const p of mine.filter((x) => x.v === 'primary')) {
      const row = mine.filter((x) => x !== p && Math.min(x.r.bottom, p.r.bottom) - Math.max(x.r.top, p.r.top) > 4);
      const earlier = row.some((x) => (rtl ? x.r.right > p.r.right : x.r.left < p.r.left));
      if (earlier) add('primary_not_first', `${desc(p.e)}`);
    }
  }

  // 8) أكثر من زر بمظهر رئيسي في الشاشة
  const primary = getComputedStyle(document.documentElement).getPropertyValue('--color-primary').trim();
  const probeColor = (() => { const t = document.createElement('i'); t.style.color = primary; document.body.appendChild(t); const c = getComputedStyle(t).color; t.remove(); return c; })();
  const solids = els.filter((e) => e.matches('.btn, button, a.btn') && getComputedStyle(e).backgroundColor === probeColor);
  if (solids.length > 1) add('multiple_primary_buttons', `${solids.length} أزرار بمظهر رئيسي`);

  // 9) الجداول: مقصوصة (تمرير أفقي) وأعمدة ممتدة
  for (const t of main.querySelectorAll('table')) {
    if (!visible(t) || inClosedDetails(t)) continue;
    const wrap = t.closest('.uas-tablewrap') || t.parentElement;
    if (wrap.scrollWidth > wrap.clientWidth + 6) add('table_cut', `${Math.round(t.getBoundingClientRect().width)}>${wrap.clientWidth}`);
    const ths = [...t.querySelectorAll('thead th')]; const rows = [...t.querySelectorAll('tbody tr')].slice(0, 40);
    const stretched = ths.filter((th, i) => {
      let mx = 0; rows.forEach((r) => { const td = r.children[i]; if (!td) return; const rg = document.createRange(); rg.selectNodeContents(td); mx = Math.max(mx, rg.getBoundingClientRect().width); });
      const hr = document.createRange(); hr.selectNodeContents(th); mx = Math.max(mx, hr.getBoundingClientRect().width); // نص الرأس يحدد حدّ العرض الأدنى أيضاً
      const w = th.getBoundingClientRect().width;
      // منطقة عازلة 25px: فارق عرض الخط بين Chromium المحلي وCI (بضعة بكسلات) كان يقلب النتيجة عند حدّ العتبة
      // فيفشل الـratchet في بيئة دون أخرى؛ لا يُحسب العمود ممتداً إلا بتجاوز واضح للعتبة.
      return w > 2 * mx + 80 + 25 && w > 140;
    }).length;
    if (stretched) add('table_stretched_columns', `${stretched} من ${ths.length}`);
  }
  return out;
}

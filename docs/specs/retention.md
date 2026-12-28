# مواصفة وحدة سجل الاحتفاظ — `retention`

> المرجع الحاكم: PRD الحاكم §8.1/§8.2/§8.5 (قرار س8.5) ومصفوفة 9.2، وخارطة الطريق M6 §M6-03a/b، وسجل القرارات `tasks/decisions-m6-m8.md` D-04..D-07 (مغلقة 2026-12-16).
> **النطاق الحالي: M6-03a (PR 6) + M6-03b (PR 7) — منفّذة.** سير الإتلاف (طلب ← اعتماد ← رفض/تنفيذ) وسجل الإتلاف الإلحاقي append-only منفّذان في M6-03b (PR 7) وفق D-18..D-21.

## 1. الغرض والنطاق
- مركزية سياسة الاحتفاظ بالسجلات: فئات، مدد، نقاط بدء، سياسة إتلاف — مأخوذة حرفيًا من PRD §8.5.
- اكتشاف مرشحي الإتلاف **قراءة فقط**: لا أي حذف، لا أمر إتلاف، لا مسار حذف، ولا حذف تلقائي إطلاقًا في هذه المرحلة.
- الإتلاف الفعلي يستثني قاعدة «حذف منطقي فقط» بنص PRD D11 ويصطدم بـ `on_delete=PROTECT` — له مسار مخصص في M6-03b خارج نطاق هذه المواصفة.

## 2. رسم العلاقات (إلزامي)
```
Engagement → WorkProgram → WorkProgramProcedure → Workpaper → EvidenceFile
Engagement → Finding → Recommendation → FollowupRound
Finding → ManagementResponse → ResponseAttachment
Engagement → PeriodicReport → ReportVersion
```
- الاكتشاف يبدأ من `Engagement` المكتملة (`status=completed` و`completed_at` محدث وغير ملغاة منطقيًا) ويجلب كل السجلات التابعة عبر سلاسل FK أعلاه.
- الفئات ذات `destruction_allowed=False` (`audit_log`، `reports`، `destruction_register`) لا تولّد مرشحين أبدًا — تُعرض في جدول الفئات فقط.

## 3. مصفوفة الفئات (D-04 — PRD §8.5)
| الفئة (code) | المدة | نقطة البدء (D-05) | السياسة |
|---|---|---|---|
| `audit_log` — حدث النظام (سجل التدقيق) | دائم | — | إلحاق فقط، لا إتلاف (D-07) |
| `findings_responses` — الملاحظات والردود | 10 سنوات | إقفال المهمة | إتلاف مسموح بعد انتهاء المدة (03b) |
| `workpapers_evidence` — أوراق العمل والأدلة والمرفقات | 10 سنوات | إقفال المهمة | إتلاف مسموح بعد انتهاء المدة (03b)، مستثنى ما عليه حجز رقابي §8.2 |
| `reports` — التقارير وإصداراتها | 10 سنوات | تاريخ الصدور | **دون إتلاف** (D15 — الثوابت محفوظة بالإصدارات) |
| `destruction_register` — سجل الإتلاف | دائم | — | إلحاق فقط (يُبنى في 03b) |

- الفئات تُبذر بترحيل بيانات (`0002_seed_categories`) من القيم المعتمدة أعلاه.
- نماذج المرشحين لكل فئة: `findings_responses` = `Finding` + `Recommendation` + `FollowupRound` + `ManagementResponse` + `ResponseAttachment`؛ `workpapers_evidence` = `Workpaper` + `EvidenceFile`.

## 4. القاعدة المحافظة — الحجز الرقابي (§8.2)
- يُعد الحجز «فعّالًا» إذا `regulatory_hold=True` و`regulatory_hold_lifted_at` فارغ.
- لا يُقترح للإتلاف **أي سجل** داخل مهمة فيها ملاحظة ذات حجز رقابي فعّال، ولا أي سجل يرتبط بها (برنامج عمل، أوراق، أدلة، ردود، مرفقات، تقارير) — حتى لو انقضت المدة.
- رفع الحجز (`regulatory_hold_lifted_at` محدث بقرار مسجَّل من مدير القسم) يُعيد احتساب الأهلية من نقطة البدء.
- السجلات الملغاة منطقيًا (`is_deleted=True`) تُستبعد من المرشحين؛ الحجز الفعّال يُحتسب حتى على الملاحظات الملغاة منطقيًا (محافظة).

## 5. آلية الاكتشاف (قراءة فقط)
- `apps/retention/service.py::build_candidates(now=None)`:
  - يجلب المهم المكتملة غير الملغاة بـ `completed_at` محدث.
  - لكل فئة مسموح إتلافها: `eligible_at = نقطة البدء + (365 × retention_years) أيام`؛ لا يُعرض سجل قبل `eligible_at`.
  - المهمة ذات حجز فعّال مستحقة تُدرج في قسم «حجوزات رقابية فعّالة» ولا يُدرج أي من سجلاتها كمرشح.
  - لا تُعدّل أي صف ولا تُنشئ أي سجل ولا تُسجّل حدث تدقيق (قراءة محضة).

## 6. الشاشة والصلاحيات
- `GET /retention/register/` (`retention:register`) — بجدولين/ثلاثة: الفئات والمدد، مرشحو الإتلاف (الفئة/العنصر/المهمة/بدء الاحتفاظ/الأهلية)، والحجوزات الرقابية المستثناة.
- **الصلاحية: `retention.review`** (D-04..D-07 قرار المالك 2026-12-16 — دون صلاحية جديدة) وفق مصفوفة PRD 9.2: `head` كاملًا، `supervisor` و`auditor` قراءة، و`viewer`/`sysadmin`/`auditee` ممنوعون (403)، والمجهول يُحوَّل للدخول.
- رابط تنقل «سجل الاحتفاظ» في قسم «الإدارة والرقابة» مشروط بالصلاحية.
- `retention.approve_destruction` صلاحية اعتماد الإتلاف لـ `head` فقط — مُنفّذة ومُزرَعة في PR 7 (D-18).

## 7. سير عمل الإتلاف (M6-03b — PR 7)

### 7.1 نموذج البيانات
- `DestructionRequest`: طلب دفعة كاملة لكل مهمة (D-19) — `engagement` (PROTECT)، `engagement_number`، `requested_by`/`approver`/`executor` (PROTECT)، `status` (`requested`/`approved`/`rejected`/`executed`)، `approved_at`/`rejected_at`/`rejection_reason`/`executed_at`/`method`. قيد جزئي فريد: طلب نشط واحد فقط (`requested`/`approved`) لكل مهمة. انتقالات الحالة مقيدة بـ `clean()`.
- `DestructionRequestItem`: لقطة بنود الطلب — `category` (PROTECT)، `kind`، `content_type` + `object_id` (GenericFK)، `object_ref`؛ فريد لكل (طلب، نوع كائن، معرّف).
- `DestructionRecord`: سجل الإتلاف الدائم — `category_code`/`data_type`/`kind`/`object_ref`/`engagement_number`/`method`/`destroyed_at` + `requested_by`/`approver`/`executor`؛ **إلحاق فقط**: `save()` يمنع التعديل و`delete()` يمنع الحذف دائمًا، ومحفّز PostgreSQL (`0004_destruction_append_only`) يفرض ذلك على مستوى قاعدة البيانات.

### 7.2 الخدمة وعمليات سير العمل (`apps/retention/destruction.py`)
- **الطالب** (D-18): أي حامل `retention.review` غير المشمول بدور آخر — `create_batch_request(engagement, requested_by)`: تحقق (مهمة مكتملة، بلا طلب نشط، بلا حجز رقابي فعال، وجود بنود مؤهلة) ثم إنشاء الطلب ولقطته بمعاملة واحدة + حدث تدقيق `destruction.request`.
- **المعتمد**: `head` عبر `retention.approve_destruction` — `approve_request(request, approver)`: فصل مهام (طالب ≠ معتمد ≠ منفّذ)، إعادة تحقق كاملة لكل بند، ثم قفل الحالة `approved` + حدث `destruction.approve`.
- **الرفض**: سبب إلزامي؛ يقفل الطلب بحالة `rejected` + حدث `destruction.reject`.
- **المنفّذ**: حامل `retention.review` بلا صلاحية جديدة (D-18) — `execute_request(request, executor)`: فصل مهام ثلاثي + إعادة تحقق + معاملة واحدة: إنشاء `DestructionRecord` لكل بند ← حذف صلب للبنود عبر queryset بترتيب الأبناء أولًا (attachments ← responses ← followups ← recommendations ← روابط الملاحظات بضوابط RCM ← findings ← evidence ← workpapers، متجاوزًا `delete()` الملغاة على مستوى الكائن وPROTECT) ← قفل الطلب `executed`؛ ثم حذف الملفات الفيزيائية بعد إتمام المعاملة (`transaction.on_commit`) بـ `method="hard_delete_db_and_media"` (D-20) + حدث `destruction.execute`. أي فشل داخل المعاملة يتراجع عن كل شيء بما في ذلك السجلات.

### 7.3 الشاشات والمسارات (7 مسارات، كلها تحت `retention.review` إلا الاعتماد/الرفض)
| المسار | الاسم | الصلاحية | الفعل |
|---|---|---|---|
| `GET /retention/register/` | `register` | `retention.review` | سجل الاحتفاظ + زر طلب إتلاف لكل مهمة مؤهلة |
| `GET /retention/requests/` | `requests` | `retention.review` | جدول الطلبات وحالتها وأزرار الأفعال حسب الدور |
| `POST /retention/requests/create/<num>/` | `request_create` | `retention.review` | إنشاء طلب دفعة كاملة |
| `POST /retention/requests/<pk>/approve/` | `request_approve` | `retention.approve_destruction` (head) | اعتماد |
| `POST /retention/requests/<pk>/reject/` | `request_reject` | `retention.approve_destruction` (head) | رفض بسبب إلزامي |
| `POST /retention/requests/<pk>/execute/` | `request_execute` | `retention.review` | تنفيذ الإتلاف |
| `GET /retention/records/` | `records` | `retention.review` | سجل الإتلاف الإلحاقي الدائم |

### 7.4 مصفوفة فصل المهام الثلاثي (D-18)
| الدور | الصلاحية | القيد |
|---|---|---|
| الطالب | `retention.review` (head/supervisor/auditor) | لا يعتمد ولا ينفّذ طلبه؛ لا يرى زرّي الاعتماد/التنفيذ |
| المعتمد | `retention.approve_destruction` (head فقط — الإجمالي 35) | لا يطلب ولا ينفّذ |
| المنفّذ | `retention.review` (بلا صلاحية جديدة) | لا يطلب ولا يعتمد؛ يختفي عنده زر التنفيذ إن كان هو الطالب أو المعتمد |

## 8. الأثر على النسخ الاحتياطية (D-21 — توثيق فقط)
- النسخ الاحتياطية تحتفظ بالبيانات المتلفة حتى تداولها — ينظر إلى ذلك كضمانة استرجاع لا كسرًا للإتلاف؛ الوثيقة التشغيلية `docs/deployment.md` توثّق هذا الحد.

## 9. معايير القبول (03b)
1. طلب واحد فقط نشط لكل مهمة (قيد جزئي + فحص خدمة).
2. الاعتماد لـ head فقط عبر `retention.approve_destruction`؛ الطالب لا يعتمد طلبه؛ فصل المهام ثلاثي مفروض في الاعتماد والتنفيذ.
3. حجز رقابي فعال (مباشر) بعد إنشاء الطلب يمنع الاعتماد (إعادة التحقق).
4. التنفيذ ينشئ سجلًا لكل بند ثم يحذف صلبًا كل البنود داخل معاملة واحدة؛ فشل أي خطوة يتراجع عن كل شيء.
5. الملفات الفيزيائية للأدلة والمرافق تُحذف بعد إتمام المعاملة، والمهمة نفسها تبقى.
6. سجل الإتلاف إلحاق فقط: أي تعديل أو حذف يُرفض على مستوى الكائن وعلى مستوى قاعدة البيانات (PostgreSQL).
7. الشاشات: head/supervisor/auditor = 200 (ar/en) لشاشتي الطلبات والسجل، والبقية 403، والمجهول 302؛ sysadmin/auditee/viewer محرومون حتى من الاعتماد.

## 10. قرارات مغلقة يبني عليها 03b
- **D-06:** الجهة الموافقة = مدير القسم عبر مسار اعتماد POL-IS05 بفصل المهام الثلاثي: الطالب ≠ المعتمد ≠ المنفِّذ.
- **D-07:** لا مسار حذف لحدث النظام (`audit_log`) إطلاقًا؛ سياسة إتلافه منفصلة بقرار المالك.
- **أثر النسخ الاحتياطية:** النسخ تحتفظ بالبيانات المتلفة حتى تدويرها — يُوثَّق ذلك ومسار الإتلاف المخصص (PROTECT والملفات الفعلية) في مواصفة 03b و`docs/deployment.md`.

## 11. معايير القبول (03a)
1. الفئات الخمس مبذورة بقيم PRD §8.5 تمامًا (ترحيل بيانات idempotent).
2. حجز مباشر (ملاحظة محجوزة) يمنع اقتراح ملاحظتها وكل روابطها.
3. حجز غير مباشر: أوراق العمل والأدلة والتقارير لمهمة محجوزة مستبعدة كلها.
4. رفع الحجز يُعيد الأهلية.
5. علاقات تابعة تُجلب بروابط صحيحة عبر السلاسل في §2.
6. اختلاف الفئات: الملاحظات من الإقفال والتقارير من الصدور؛ `reports`/`audit_log`/`destruction_register` لا تولّد مرشحين أبدًا.
7. لا حذف تلقائي: الاكتشاف قراءة محضة، ولا مسارات حذف في التطبيق (نمط `urlpatterns` واحد فقط).
8. الصلاحيات: head/supervisor/auditor = 200 (ar/en)، البقية 403، المجهول 302؛ ومصفوفات seed_roles والاختبارات الثابتة متطابقة.

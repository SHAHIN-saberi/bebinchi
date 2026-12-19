# ارزیابی نهایی انطباق بی‌بین‌چی با نسخهٔ V1

- **تاریخ ارزیابی:** ۲۰۲۶-۱۲-۱۸ (UTC)
- **نسخهٔ بررسی‌شده:** commit `26c8925b39ce191b5bbfa7292a567c2c21f7aea7`، `VERSION = 0.1.0`
- **مبنای انطباق:** `PROJECT_SPEC.md` (به‌ویژه §16)، `طرح_نهایی_V1_فارسی_برای_تأیید.md`، فرم پیشنهاد دانشگاهی (DOCX/PDF/PNG)، راهنمای داده‌ها و وضعیت پروژه در `google_drive/`
- **مرز دامنه:** V1 فقط محلی/محدود با Docker Compose است. هیچ ارزیابی استقرار تولیدی، میزبانی ابری یا CI از راه دور در این گزارش فرض نشده است.
- **روش:** بررسی کد و اسناد، اجرای آزمون‌ها، اجرای واقعی importer، و بازتولید چند نقص با داده/محدودیت موقت. این گزارش **اصلاح کد** نیست و هیچ فایل منبعی تغییر نکرده است.

---

## خلاصهٔ اجرایی

مخزن یک اسکلِت نسبتاً گسترده و آزمون‌دار از V1 است: بک‌اند Django/DRF، فرانت‌اند React/Vite، مدل‌های SQLite، مسیرهای گراف، اسکریپت‌های واردات/آموزش، و زیرساخت Compose/supervisor وجود دارد و آزمون‌های واحد/قراردادی زیادی با موفقیت اجرا می‌شوند. اما **این وضعیت با «سامانهٔ توصیه‌گر کامل و آمادهٔ دفاع V1» یکی نیست**:

1. مسیر اصلی V1 یعنی **LightFM → LightGCN ناهمگن سفارشی** پیاده‌سازی نشده است؛ مرحلهٔ دوم در کد، رگرسیون لجستیک روی چهار ویژگی است.
2. با دادهٔ واقعی ارسال‌شده، شناسهٔ آثار QID است در حالی که API و مدل نظر UUID می‌خواهند؛ بنابراین آثار واردشده از طریق API قابل بازشدن/نظردادن نیستند (نقص بازتولیدشده).
3. loader و repository گراف از نظر برچسب/نوع رابطه ناسازگارند و loader برچسب نوع رسانه را به‌اشتباه به همهٔ آثار می‌چسباند.
4. چند نقص حریم خصوصی/عملیاتی (حذف نظر تأییدشده با حذف حساب، throttle اشتباه IP، بازیابی ناقص گراف، CLIهای بایگانی Broken) بازتولید یا از کد قطعی شده‌اند.
5. Docker، Neo4j واقعی، LightFM واقعی و E2E مرورگر در این محیط در دسترس نبودند؛ بنابراین ادعای استقرار/کیفیت مدل قابل اثبات نیست.

**نتیجهٔ کلی:** V1 هنوز «feature-complete و defense-ready» نیست. تأیید طراحی و سبز بودن آزمون‌های mock‌شده، شواهد کافی برای ادعای توصیه‌گر مستقر یا مدل ارزیابی‌شده نیست.

---

## الف) طراحی مستند‌شده (آنچه در اسناد آمده است)

1. **محصول و مرز:** وب‌اپ فارسی/RTL برای فیلم، سریال و انیمیشن؛ دامنهٔ V1 محلی/محدود با یک کانتینر Compose و بدون میزبانی/ persistence تولیدی. OPEN-001 (branding)، OPEN-005 (persistence تولیدی) و OPEN-028 (hosting/remote CI) به‌صورت post-V1 به تعویق افتاده‌اند.
2. **معماری:** React + TypeScript + Vite + Tailwind، Django/DRF، SQLite برای حساب/نشست/رضایت/نظر، Neo4j برای گراف محتوا و تعامل کاربر، و یک تصویر/کانتینر با supervisor.
3. **مدل توصیه:** در سند V1 و فرم نهایی دانشگاهی، **آبشار** است: LightFM نامزد/امتیاز اولیه می‌دهد و LightGCN ناهمگن سفارشی درون همان pool بازچینش می‌کند؛ ترکیب وزنی دو مدل مستقل، مدل طراحی نهایی نیست (فقط یکی از پنج پیکربندی ارزیابی است).
4. **داده و حریم خصوصی:** شناسهٔ داخلی UUID برای Title/Person/User؛ نام‌نamespace برای alias خارجی؛ تعامل MovieLens/anime فقط training-only و جدا از کاربران واقعی؛ حذف/بی‌نام‌سازی حساب با ارزیابی ریسک و نگهداری مشروط؛ بایگانی موقت یک‌ساعته و audit چهارمی‌درصدی ۹۰ روزه.
5. **ارزیابی و تحویل:** تقسیم زمانی سراسری، Recall/NDCG@10، پنج baseline، bootstrap، `scripts/evaluate.py` + `docs/evaluation.md`، مستندات معماری/داده/حریم خصوصی، پایان‌نامه و اسلاید.
6. **اسناد دانشگاهی:** PDF/DOCX/PNG پیشنهاد نهایی، متن قابل‌خواندنی آبشار LightFM → LightGCN و پنج پیکربندی سنجش را تأیید می‌کنند. قالب ۴۸صفحه‌ای/راهنمای نگارش پایان‌نامه فقط الزامات مستندسازی می‌دهند و شواهد پیاده‌سازی نیستند.
7. **تضاد اسناد قدیم:** `google_drive/گزارش_وضعیت_پروژه_توصیه‌گر.md` و `پژوهش_ایده‌های_سامانه_توصیه‌گر.md` (۱۹ اکتبر ۲۰۲۶) «ترکیب وزنی امتیازها» و وضعیت «هنوز پیاده‌سازی نشده» را توصیف می‌کنند؛ این‌ها تاریخ قدیم/طراح قدیم‌اند و با V1 نهایی جایگزین شده‌اند. نباید به‌عنوان شواهد وضع موجود خوانده شوند.
8. **تضاد شمارش داده:** §16 و راهنمای داده، snapshot را ۱٬۷۸۴ اثر و ۱۶ سطر چندنوعی می‌نامند؛ فایل واقعی checkout شمارش دیگری دارد (بخش ج).

---

## ب) کد پیاده‌سازی‌شده (وجود کد؛ نه اثبات درست‌کاری)

وجود موارد زیر در HEAD تأیید شد:

- `apps/api/`: حساب/رضایت/عکس، فهرست و جزئیات کاتالوگ، رویداد/امتیاز، نظر و moderation، پیشنهاد، management/audit/archive، تنظیمات Django و WhiteNoise.
- `apps/web/`: RTL فارسی، catalog، profile، login/register، recommendation feed، preview modal، comment thread، management panel.
- `scripts/`: `import_catalogue.py`، `load_catalogue.py`، `prepare_movielens.py`، `train_stage1.py`، `train_stage2.py`، `build_models.py`، wizards و archive CLI.
- `apps/api/ml/`: loader runtime، `stage2_rerank.py` (logistic head)، `user_features.py`.
- `infra/`: Dockerfile، Compose، requirements، supervisor و healthcheck.
- `tests/`: API/scripts/infra و frontend unit/component.
- `datasets/raw/wikidata/`: فقط `catalog_seed.csv` و `entity_labels.csv`.

نکات مثبت کد/اجرا:

- آزمون‌ها با CSRF واقعی و تنظیمات تولیدی اجرا می‌شوند؛ گراف و engine در بیشتر آزمون‌ها fake هستند.
- خط‌مشی محلی حفظ شده است: هیچ deployment ابری/حملهٔ remote به دامنهٔ V1 اضافه نشده است.
- مسیر static production با collectstatic + WhiteNoise در شبیه‌سازی Django test-client کار کرد (بخش ج)؛ بنابراین ادعای «font/assets همیشه شکسته» درست نیست.

---

## ج) راستی‌آزمایی اجرایی‌شده

### ج.۱ اجرای آزمون‌ها و build (تازه در همین ارزیابی)

| بررسی | نتیجه |
|---|---|
| `pytest -q` کل | **327 passed, 1 skipped** |
| frontend `tests/web/run.sh` | **54 unit + 20 component passed** |
| `npm run typecheck` | passed |
| `npm run build` (Vite production) | passed |
| `manage.py check` | no issues |
| `makemigrations --check --dry-run` | No changes detected |
| `compileall` | OK |

**قید مهم محیط:** بک‌اند با Python 3.11 و subset سازگار از dependencies اجرا شد، نه دقیقاً Python 3.12.16 و pins تولیدی (`numpy==2.5.4` و … تحت 3.11 نصب نشد). بنابراین این نتایج، اثبات runtime تصویر نهایی نیستند. یک آزمون skip‌شده به LightFM وابسته است.

### ج.۲ اجرای واقعی importer و loader dry-run

- `catalog_seed.csv`: **1,783** ردیف، همه snapshot `2026-12-13`، همه QID یکتا.
- `entity_labels.csv`: **15,728** ردیف.
- واردات واقعی به مسیر موقت: **1,783 عنوان** → 793 animation، 591 film، 399 series؛ 878 با genre، 1,397 با cast+voice، 1,321 با runtime، **همهٔ 1,783 بدون age band**.
- loader `--dry-run`: 1,234 genre link، **0 mood link**، 1,996 director link، 22,019 cast link.
- در خروجی واقعی: `title_fa` برای همه null؛ هیچ intensity غیر-null؛ هیچ mood.

### ج.۳ بازتولیدهای اجرایی‌شده (خروجی‌های کلیدی)

1. **QID در برابر UUID:**
   ```text
   first imported title id: Q1004318
   /api/titles/Q1004318/       -> api_not_found
   /api/titles/<uuid>/         -> title-detail
   Comment.title_id rejects QID: "Q1004318" یک UUID معتبر نیست.
   ```
2. **حذف حساب:**
   ```text
   DELETE_ACCOUNT: user_exists=False, comment_exists=False, comment_count=0
   ```
   برای یک نظر `approved`؛ در حالی که UIpromise می‌گوید نظر تأییدشده به‌صورت «کاربر» باقی می‌ماند.
3. **throttle login:**
   ```text
   16 ایمیل متفاوت از یک IP -> [400 x15, 429]
   ```
   با وجود `THROTTLE_LOGIN_PER_IP = 60`.
4. **kill switch پیشنهاد:**
   ```text
   RECOMMENDER_ENABLED=False -> HTTP 200، build_for_user فراخوانی شد
   ```
5. **CLI بایگانی:**
   ```text
   scripts/export_archive.py -> ModuleNotFoundError: No module named 'apps'
   scripts/restore_archive.py -> همان خطا
   ```
   و در مسیر مستقیم `_dump_graph`، وقتی `neo4j-admin` موجود نباشد:
   ```text
   FileNotFoundError: .../graph/GRAPH_DUMP_SKIPPED.txt
   ```
   (زیرا دایرکتوری `graph/` ساخته نشده است.)
6. **MovieLens scaling:** `stars * 2` با positive ≥6 / negative ≤4؛ پروب: 0.5★→-1، 2.5★→neutral، 3.0★→+1.
7. **static production simulation:** بدون collectstatic/WhiteNoise دارایی‌ها 404 بودند؛ با collectstatic (162 فایل کپی، 462 post-process) و WhiteNoise، root/CSS/JS/font با 200 پاسخ دادند. CSS built از `/static/fonts/...` استفاده می‌کند.
8. **JSDOM frontend:** recommendation feed بعد از تغییر `cards`، `/api/recommendations/`، سپس detail title، سپس دوباره `/api/recommendations/` درخواست داد (reload loop). **تأیید مرورگر واقعی هنوز انجام نشده است.**

---

## د) موارد ناقص یا تأییدنشده

1. **Docker build/up، Neo4j واقعی، LightFM واقعی، آموزش واقعی و E2E مرورگر Playwright اجرا نشدند.** در نتیجه readiness واقعی، dump/load گراف، سلامت کانتینر، و journey کامل کاربر اثبات نشده است.
2. **هیچ مدل trained، `models/registry.json`، evaluation result یا `docs/evaluation.md` در checkout وجود ندارد.** `apps/api/ml/eval/`, `stage1/`, `stage2/` فقط `__init__.py` خالی‌اند.
3. **داده‌های خام MovieLens/anime و CSVهای نرمال‌شدهٔ اعلام‌شده در Drive موجود نیستند.** فقط دو CSV Wikidata هست؛ `item_credits.csv`، `item_relations.csv`، `item_genre_presence.csv`، `datasets/genre_taxonomy.csv` و `datasets/README.md` غایب‌اند.
4. **مستندات لازم V1 غایب‌اند:** `docs/architecture.md`، `docs/data-dictionary.md`، `docs/privacy-assessment.md`، `docs/thesis/`، `docs/thesis/slides.pptx`، `scripts/evaluate.py`، `scripts/enrich_metadata.py`، `scripts/apply_enrichment.py`، `scripts/purge_audit.py`، `tests/run-e2e.mjs`.
5. **تأیید مرورگر JSDOM reload loop انجام نشده است**؛ همچنین رفتار واقعی گراف برای exposure/user ordering و constraints نیاز به Neo4j دارد.
6. **پین‌های تولیدی دقیقاً آزمون نشدند** (Python 3.12.16، NumPy/SciPy/scikit-learn/LightFM pin شده). نتایج pytest با محیط جایگزین است.

---

## جدول یافته‌های انطباق

سطح راستی‌آزمایی: **E** = بازتولید/اجرای واقعی در این ارزیابی؛ **C** = بررسی قطعی کد/مسیر بدون اجرا روی سرویس واقعی؛ **D** = بررسی سند/داده.

| # | اهمیت | یافته | مرجع | سطح |
|---|---|---|---|---|
| K1 | بحرانی | شناسهٔ Title در importer QID است، ولی detail/comments routes و `Comment.title_id` UUID می‌خواهند؛ کاتالوگ واردشده از API قابل استفاده نیست. | `scripts/import_catalogue.py:349-351`، `apps/api/catalog/urls.py:13`، `apps/api/comments/urls.py`، `apps/api/comments/models.py:33` | **E** |
| K2 | بحرانی | مرحلهٔ دوم مشخص‌شده LightGCN ناهمگن با propagation/BPR نیست؛ logistic regression چهار ویژگی است و `gcn_affinity` placeholder است. | `PROJECT_SPEC.md:1989-2003`، `apps/api/ml/stage2_rerank.py`، `apps/api/ml/runtime.py` | **C** |
| K3 | بحرانی | loader گراف با repository ناسازگار است: `:Taxonomy` در برابر `:Genre/:Subgenre`، `DIRECTED_BY/STARS` در برابر `DIRECTED/ACTED_IN/VOICE_ACTED_IN`؛ نقش actor/voice actor از دست می‌رود. | `scripts/load_catalogue.py:174-212`، `apps/api/catalog/repository.py:101-104,176-185` | **C** |
| K4 | بحرانی | queryهای type-label loader قبل از `WHERE` همهٔ برچسب‌ها را روی همهٔ Titleها ست می‌کنند؛ هر Title در نتیجه Film+Series+Animation می‌گیرد، برخلاف «exact one». | `scripts/load_catalogue.py:163-172,278-285` | **C** (queryهای نهایی ساخته و چاپ شدند) |
| K5 | بالا | حذف حساب با `on_delete=CASCADE` نظر تأییدشده را هم حذف می‌کند؛ re-key گراف فقط log است و عملیات placeholder/re-key پیاده نیست. | `apps/api/comments/models.py:36-40`، `apps/api/accounts/anonymize.py:53-93` | **E** |
| K6 | بالا | throttle login حد email (15) را برای scope IP هم به کار می‌برد؛ IP با 15 blocked می‌شود نه 60. | `apps/api/accounts/views.py:109-128`، `apps/api/accounts/throttles.py` | **E** |
| K7 | بالا | restore فقط SQLite/photos را swap می‌کند؛ graph load وجود ندارد، `BBCHI_RESTORE_DUMP` در supervisor استفاده نمی‌شود، counts self-consistency و restore_deleted_accounts عملاً enforced نیست. | `apps/api/management/restore.py`، `scripts/restore_archive.py:15-19`، `infra/runtime/supervisor.py:358-443`، `PROJECT_SPEC.md:1519-1521` | **C + E(CLI)** |
| K8 | بالا | export CLI با مسیر documented از ریشه اجرا نمی‌شود (`apps` import error)؛ در نبود `neo4j-admin` هم یا crash می‌کند یا archive بدون گراف را success گزارش می‌دهد. | `scripts/export_archive.py:38-48`، `apps/api/management/archive.py:89-108` | **E** |
| K9 | بالا | `BBCHI_RECOMMENDER_ENABLED=False` route را 503 نمی‌کند. | `apps/api/recommendations/views.py`، `apps/api/recommendations/snapshot.py:212-213` | **E** |
| K10 | بالا | importer چندنوعی بودن media را با precedence حل می‌کند نه review؛ 17 سطر چندنوعی واقعی؛ 80 عنوان animation هنوز genre «animation» دارند؛ title_fa/mood/intensity خالی. | `scripts/import_catalogue.py:216-243,350-370`، `PROJECT_SPEC.md:1714,1730` | **E** |
| K11 | متوسط | شمارش‌های spec/Drive با فایل واقعی differ: 1,784/16 در برابر 1,783/17؛ پوشش director/cast/voice/release هم differ. | `PROJECT_SPEC.md:1716`، `google_drive/راهنمای_تفصیلی_منابع_داده.md` | **E/D** |
| K12 | متوسط | MovieLens mapping helper با فرمول spec فرق دارد (`stars×2` در برابر `(r−0.5)×10/4.5`) و در main call می‌شود. | `scripts/prepare_movielens.py:28-40,177` | **E/C** |
| K13 | متوسط | contract رمز گراف: spec stdin/never argv می‌گوید، supervisor positional argv می‌دهد با rationale container-only؛ این تضاد است، نه اثبات leak log. | `PROJECT_SPEC.md:1499`، `infra/runtime/supervisor.py:229-235` | **C/D** |
| K14 | متوسط | snapshotها در locmem cache هستند نه `:RecommendationRun` گراف؛ `remember_shown` فقط اولین batch را ثبت می‌کند؛ exposure در `create_exposure` بدون بررسی نتیجه و بدون تضمین وجود `:User` قبلی برمی‌گردد. | `apps/api/recommendations/snapshot.py`، `apps/api/interactions/graph.py:81-112`، `apps/api/recommendations/views.py` | **C** |
| K15 | بالا | UI تعاملات اصلی را ندارد: فقط SHOWN ارسال می‌شود؛ کنترل rating/like/save/watch/skip، restore با تأیید تایپی، و اکشن‌های مدیریت عکس/نام/سن غایب‌اند. | `apps/web/src/features/recommendations/RecommendationsPage.tsx`، `apps/web/src/features/management/ManagementPage.tsx` | **C** |
| K16 | بالا | recommendations feed با dependencyهای `cards` دچار reload loop می‌شود (JSDOM)؛ همچنین hydrate با detail route، برای QIDها ناموفق و کارت‌ها skeleton می‌مانند. | `apps/web/src/features/recommendations/RecommendationsPage.tsx:44-58,84-100` | **E(JSDOM) + C** |
| K17 | متوسط | مستندات وضعیت/شمارش آزمون‌ها stale یا غیرواقعی‌اند: README ادعای LightGCN/e2e و counts قدیمی دارد؛ runbook restore را به supervisor نسبت می‌دهد در حالی که چنین logic نیست. | `README.md`، `docs/runbook.md:464-489` | **D/C** |
| K18 | متوسط | constraints در startup اجرا نمی‌شوند (`ensure_schema` فقط در load_catalogue)؛ اعتبارسنجی startup برای `BBCHI_NEO4J_PASSWORD` و session absolute 30 روزه و purge audit startup/daily طبق spec کامل نیست. | `apps/api/common/neo4j.py`، `apps/api/config/settings.py`، `apps/api/management/models.py:79-88`، `PROJECT_SPEC.md:1651-1676,1856` | **C** |
| K19 | متوسط | artifacts لازم ارزیابی/مستندات/E2E/داده خام غایب‌اند (بخش د). | tree inspection | **D** |
| K20 | پایین | برخی comments/docs در Dockerfile/runbook با فایل‌های فعلی همخوان نیستند (مثلاً اشاره به `compose.registry.yaml` در حالی که `compose.mirror.yaml` هست و کامنت «no RUN --mount» با RUNهای موجود تناقض دارد). | `infra/compose/Dockerfile` | **D/C** |

---

## اولویت پیشنهادی برای تصمیم بعدی (بدون انجام اصلاح در این گزارش)

1. ابتدا قرارداد شناسه و مسیر داده را یکپارچه کنید (UUID داخلی + alias QID) و سپس loader/repository گراف را با schema واحد همخوان کنید؛ تا آن زمان مسیر اصلی کاتالوگ/نظر/توصیه قابل اعتماد نیست.
2. مرحلهٔ دوم را یا واقعاً طبق LightGCN ناهمگن پیاده کنید یا تغییر دامنه را explicitly با کاربر/استاد ثبت کنید؛ logistic head فعلی را نباید «LightGCN» نامید.
3. حذف حساب، throttle IP، kill switch و archive/restore را با تست‌های integration روی SQLite + Neo4j واقعی بازآزمایی کنید.
4. سپس Docker/Neo4j/LightFM/E2E واقعی و evaluation protocol را اجرا و نتایج را در `docs/evaluation.md` ثبت کنید.

---

## جمع‌بندی نهایی

- **طراحی:** نسبتاً کامل و محلی‌محور مستند شده است.
- **کد:** بخش بزرگی از scaffold پیاده شده، اما چند بخش اصلی (به‌ویژه مدل دوم و مسیر داده واقعی) با spec ناسازگار یا ناقص‌اند.
- **اثبات اجرایی:** آزمون‌های واحد/قراردادی سبزند و چند نقص مهم با اجرا بازتولید شده‌اند؛ این‌ها با هم به معنای سامانهٔ کامل نیستند.
- **ناقص/تأییدنشده:** استقرار واقعی، گراف واقعی، مدل واقعی، ارزیابی کیفیت، E2E و مستندات تحویل دانشگاهی هنوز اثبات/موجود نیستند.

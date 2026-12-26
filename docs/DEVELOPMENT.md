<div dir="rtl">

# دليل تطوير DarLLM

هذا الدليل لمن يريد بناء DarLLM من الشيفرة المصدرية أو تعديله. أما التعريف بالتطبيق ففي [الصفحة الرئيسية](../README.md).

## محتويات المستودع

| المسار | المحتوى |
|---|---|
| `DarLLM_Core` | المحرك المكتوب بلغة Python: النماذج والأدوات والملفات والوكيل. تفاصيله في [ملفه](../DarLLM_Core/README.md) |
| `DarLLM_App/src` | الواجهة: React وTypeScript. مجلد `core` وحده يتواصل مع المحرك |
| `DarLLM_App/src-tauri` | النافذة: Rust وTauri 2. تشغّل المحرك وتحتفظ برمز الوصول إليه |
| `DarLLM_App/src-tauri/src/phone` | محرك نسخة الجوال، بلغة Rust |
| `DarLLM_App/src-tauri/gen/android` | مشروع Android |
| `DarLLM_App/dev` | وسيط لتجربة الواجهة في المتصفح أثناء التطوير فقط |
| `installer` | بناء ملف التثبيت وتجهيز ملفات الإصدار |

تنشأ على جهازك أثناء العمل مجلدات لا تدخل في Git: `Data` للمحادثات والإعدادات، و`Models` للنماذج، و`Engines` للمحركات، و`.venv` لمكتبات Python. وإذا نقلت مجلد المشروع فأعد إنشاء `.venv`، لأنه مرتبط بمكانه.

## التجهيز على Windows

يلزم Python من 3.11 إلى 3.14، وNode.js 22، وRust. ينشئ الأمر الأول `.venv` وينزّل محرك llama.cpp وقارئ المستندات الممسوحة ضوئيًا، ولا ينزّل أي نموذج. ويختبر الثاني الواجهة ويبنيها.

```powershell
powershell -ExecutionPolicy Bypass -File DarLLM_Core\scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File DarLLM_App\scripts\build.ps1
```

بعد ذلك شغّل `Start DarLLM.bat`. ولتشغيل نسخة التطوير نفّذ `npm run tauri dev` داخل `DarLLM_App`.

## الاختبارات

```powershell
cd DarLLM_Core
..\.venv\Scripts\python.exe -m pytest tests -n 4 --dist loadfile
cd ..\DarLLM_App
npm test
cd src-tauri
cargo test
cd ..\..
.venv\Scripts\python.exe -m pytest installer\tests
```

يتخطى الاختبار نفسه إذا نقصه شيء، مثل Docker أو FFmpeg، ويذكر السبب عند إضافة `-rs`.

أما اختبارات محرك الجوال الحقيقي فتُشغَّل يدويًا على Linux، وتحتاج إلى نسخة من llama.cpp للجهاز نفسه، فيها `llama-server` باسم `libllama-server.so`، وإلى نموذج صغير:

```sh
export DARLLM_TEST_ENGINE=/path/llama DARLLM_TEST_MODEL=/path/small.gguf DARLLM_TEST_LIBRARY=/path/llama/libllama.so
cargo test --manifest-path DarLLM_App/src-tauri/Cargo.toml --lib -- --ignored --nocapture
```

## النماذج

- قائمة النماذج المجرّبة في `DarLLM_Core/app/resources/model_catalog.json` مرتبة من الأقوى. ويمكن قراءتها من عنوان آخر بضبط `DARLLM_CATALOG_URL`.
- يعثر المحرك على ملفات GGUF في `Models\gguf`، وفي مجلد نماذج Ollama إن وُجد. وإذا كان للنموذج ملف `mmproj` لقراءة الصور فضعه إلى جانبه.
- لا يقرأ التطبيق مواصفات الجهاز إلا بإذن المستخدم، ولا ينزّل نموذجًا من تلقاء نفسه.
- في الجوال يُختار النموذج بحسب الذاكرة وسرعة قراءتها المقيسة، لا بحسب اسم المعالج. ويعمل على المعالج لا على وحدة الرسوميات.

## البحث في الإنترنت

البحث معطّل حتى يفعّله المستخدم، وتقدمه خدمة [Tavily](https://docs.tavily.com). لا يفتح التطبيق أي موقع بنفسه، ولا يستطيع النموذج تشغيل أداة بعد قراءة نص من الإنترنت في الرد نفسه، والتطبيق هو من يكتب روابط المصادر. القواعد في `DarLLM_Core/app/resources/web_search.json`، وتشترك فيها نسختا Windows وAndroid.

## إضافة GitHub

تحتاج إضافة GitHub إلى GitHub App بصلاحية القراءة فقط مع تفعيل Device Flow. ضع Client ID واسم التطبيق في `github_client_id` و`github_app_slug` داخل `DarLLM_Core/app/core/config.py`، وهما ليسا سريين. ولإضافة خدمة أخرى اكتب صنفًا يرث `Plugin` في `DarLLM_Core/app/plugins`، ثم أضفه إلى `PluginManager` في `orchestrator.py`، وأضف نصوصه في `DarLLM_App/src/Plugins.tsx`.

## مهارات المستخدم وDocker

تعمل المهارات التي يضيفها المستخدم داخل حاوية Docker معزولة، وصيغتها في [هذا الملف](../DarLLM_Core/USER_SKILLS.md). أعد بناء الصورة كلما تغيّرت شيفرة المحرك:

```powershell
cd DarLLM_Core
docker compose -f docker-compose.sandbox.yml build
```

## الواجهة

- **الشعار والألوان:** في `DarLLM_App/src/logo.json`، ومنه يرسم `python scripts/icons.py` جميع الأيقونات. في Android لكل لون `activity-alias`، ويجب أن يبقى الاسم `.MainActivity` للون الأول لأن اختصار الشاشة الرئيسية مرتبط به.
- **اقتراحات البداية:** في `src/suggestions.ts`، وتُختار على الجهاز من دون نموذج. لكل موضوع سبعة أسئلة، ولا تُضاف مواضيع خاصة كالصحة والمال والعائلة، لأن غير المستخدم قد يرى الشاشة.
- **الشروط والخصوصية:** في `src/terms.ts`. حدّثها مع كل ميزة تتصل بالإنترنت أو تحفظ شيئًا جديدًا، وارفع `TERMS_VERSION` إذا تغيّر المعنى حتى تُطلب الموافقة من جديد.
- **رخص المكتبات:** شغّل `python scripts/licenses.py` إذا تغيّرت المكتبات أو محتوى `DarLLM_Core/licenses`.

## ملف التثبيت

يبني `installer` ملفًا واحدًا يثبّت كل ما يلزم من دون صلاحيات المدير. يحتاج إلى Python 3.13 وNSIS، وإلى واجهة مبنية قبله:

```powershell
python installer\build.py DarLLM_App\bin\DarLLM.exe
```

| المكان على جهاز المستخدم | المحتوى |
|---|---|
| `%LOCALAPPDATA%\Programs\DarLLM` | البرنامج. يستبدله التحديث كاملًا |
| `%LOCALAPPDATA%\DarLLM` | المحادثات والنماذج. لا يمسها التحديث، ويسأل برنامج الإزالة قبل حذفها |

إذا وُجد `home.txt` بجانب البرنامج المثبّت فإنه يحدد مجلدًا آخر للبيانات والنماذج. وإذا تغيّرت مكتبات المحرك فحدّث `installer\requirements.txt`.

## Android

يلزم Android SDK 37 وNDK 29.0.14206865 وJDK 21، مع ضبط `ANDROID_HOME` و`NDK_HOME`. نفّذ الأوامر داخل `DarLLM_App`:

```sh
rustup target add aarch64-linux-android
python scripts/get_llama_cpp_android.py
npx tauri android build --apk --target aarch64
```

يحدد الملف `src-tauri/gen/android/keystore.properties` مفتاح التوقيع، ولا يدخل هو ولا المفتاح في Git:

```properties
storeFile=/path/release.jks
keyAlias=darllm
password=...
```

لا يقبل Android التحديث إلا بالمفتاح نفسه، فإذا ضاع اضطر المستخدمون إلى حذف التطبيق ومحادثاتهم ثم تثبيته من جديد.

## التحديثات والإصدارات

يتحقق التطبيق من آخر إصدار في الصفحة المكتوبة في `src-tauri/src/update_source.json` عند التشغيل وكل ست ساعات. ويحمل كل إصدار ملف `update.json` موقّعًا بـ minisign، وفيه رقم الإصدار والملاحظات وبصمة كل ملف. لا تقبل النسخة المثبتة إلا توقيع المفتاح المبني فيها، ولا تقبل إصدارًا أقدم. وإذا نشرت نسخة خاصة بك فغيّر العنوان والمفتاح معًا.

خطوات الإصدار:

1. ارفع رقم الإصدار نفسه في `tauri.conf.json` و`Cargo.toml` و`package.json` و`pyproject.toml` و`DarLLM_Core/app/__init__.py`. تتحقق الاختبارات من تطابقها.
2. ابنِ ملف التثبيت وملف APK من الشيفرة نفسها.
3. جهّز الملفات ووقّعها بـ `installer/release.py`، والشرح في أوله.
4. ارفع الملفات كلها إلى مسودة إصدار، ثم انشرها.

ولتجربة تحديث كامل قبل النشر، ابنِ النسخة القديمة مع `DARLLM_REHEARSAL_PAGE=http://<العنوان>/DarLLM` و`--features rehearsal`، وضع ملفات الإصدار الجديد تحت المسارات نفسها. هذه النسخة للتجربة فقط.

### قبل كل إصدار

لا تغطي الاختبارات النافذة الحقيقية ولا الجوال، فجرّب ما يلي يدويًا:

1. تشغيل `installer\check.py` على نسخة ثُبّتت من ملف التثبيت نفسه.
2. التثبيت فوق نسخة أقدم فيها محادثات، والتأكد من بقائها.
3. التحديث من داخل التطبيق، ثم إلغاؤه في مرة أخرى والتأكد من أن التطبيق يفتح.
4. تثبيت ملف APK على جوال فيه النسخة السابقة، وطرح سؤال من دون إنترنت.
5. تفعيل البحث في الإنترنت، والتأكد من أنه لم يكن يرسل شيئًا قبل ذلك.

</div>

<div dir="rtl">

<p align="center"><img src="docs/images/home.png" alt="الصفحة الرئيسية في تطبيق DarLLM" width="820"></p>

# دار (DarLLM)

تطبيق ذكاء اصطناعي عربي الواجهة يعمل على جهازك مباشرةً. تختار نموذجًا وتنزّله مرة واحدة، ثم تتحدث معه من دون اتصال بالإنترنت، وتبقى محادثاتك محفوظة على جهازك.

يتوفر التطبيق لنظامي Windows وAndroid.

**[تنزيل أحدث إصدار](https://github.com/TAXZR/DarLLM/releases/latest)** · [English](#english)

## المزايا

| الميزة | Windows | Android |
|---|:-:|:-:|
| المحادثة مع نماذج GGUF، والبحث عنها في Hugging Face | ✓ | ✓ |
| اقتراح النماذج المناسبة لمواصفات الجهاز | ✓ | ✓ |
| بحث اختياري في الإنترنت مع عرض المصادر أسفل الإجابة | ✓ | ✓ |
| استخدام نموذج الحاسوب من الجوال داخل شبكة المنزل، باتصال مشفّر | ✓ | ✓ |
| تحديثات موقّعة رقميًا من هذه الصفحة | ✓ | ✓ |
| قراءة ملفات PDF وWord وExcel والأكواد البرمجية والمستندات الممسوحة ضوئيًا والملفات المضغوطة | ✓ | |
| تعديل ملفات PDF والصور والفيديو والصوت | ✓ | |
| توليد الصور، وتحويل الصوت إلى نص والنص إلى صوت | ✓ | |
| الخرائط الذهنية، ووكيل (Agent) ينفّذ المهام خطوة بخطوة أمامك | ✓ | |
| قراءة مستودعات GitHub التي تأذن بها | ✓ | |

## التثبيت

| النظام | الملف | المتطلبات |
|---|---|---|
| Windows | `DarLLM-Setup-….exe` | Windows 10 أو 11 بمعمارية 64 بت. بطاقة الرسوميات تسرّع الأداء، لكنها ليست شرطًا |
| Android | `DarLLM-….apk` | Android 9 أو أحدث، ومعالج ARM بمعمارية 64 بت |

1. نزّل الملف المناسب لجهازك من [صفحة الإصدارات](https://github.com/TAXZR/DarLLM/releases/latest) ثم شغّله.
2. ملف Windows غير موقّع بشهادة تجارية، ولذلك قد يعرض SmartScreen تحذيرًا. تأكد من أنك نزّلته من هذه الصفحة، ثم اختر «مزيد من المعلومات» و«تشغيل على أي حال». وفي Android سيُطلب منك السماح بتثبيت التطبيقات من هذا المصدر.
3. افتح شاشة «المودلات» واختر نموذجًا. يقترح التطبيق ما يناسب جهازك إذا سمحت له بقراءة مواصفاته.

لا تأتي النماذج مع التطبيق، بل تُنزَّل بصورة مستقلة، ويبلغ حجم الواحد منها عادةً عدة غيغابايت.

## الخصوصية

لا يتطلب DarLLM إنشاء حساب، ولا يتتبع استخدامك، وليس له خادم يستقبل محادثاتك. ولا يخرج كلامك من جهازك إلا في أربع حالات، كلها باختيارك:

- **البحث في الإنترنت:** تُرسل كلمات البحث إلى خدمة [Tavily](https://www.tavily.com/privacy)، وقد تتضمن نص سؤالك.
- **نماذج Ollama السحابية:** تعمل على خوادم Ollama، فتصل إليها محادثتك مع النموذج.
- **نموذج حاسوبك من الجوال:** إذا ربطت الجوال بحاسوبك واخترت نموذجه، أُرسلت إليه محادثتك وذاكرتك مشفّرة داخل شبكتك المنزلية، ولا يحفظها الحاسوب في محادثاته.
- **البلاغات:** إذا أرسلت بلاغًا من داخل التطبيق، نُشر نصه مع إصدار التطبيق والنظام في صفحة البلاغات العامة، من دون محادثاتك أو ملفاتك. ويمر عبر [خدمة صغيرة](relay/README.md) تابعة للتطبيق على Cloudflare.

ويتصل التطبيق كذلك بـ Hugging Face وGitHub لتنزيل النماذج والمكوّنات والتحقق من التحديثات. يظهر النص الكامل للشروط والخصوصية عند أول تشغيل، وتجده لاحقًا في الإعدادات وفي [الشيفرة المصدرية](DarLLM_App/src/terms.ts).

## الإصدار الرسمي وإخلاء المسؤولية

هذه الصفحة، `github.com/TAXZR/DarLLM`، هي المصدر الرسمي الوحيد للتطبيق وتحديثاته. لا أتحمل مسؤولية أي نسخة أو تعديل أو ملف يُنشر في موقع أو حساب آخر. أما النماذج والخدمات التي تقدمها جهات أخرى فمسؤوليتها على أصحابها.

الإجابات من إنتاج الذكاء الاصطناعي وقد تكون خاطئة، فتحقق من المعلومات المهمة قبل الاعتماد عليها.

## للمطورين

كُتب المحرك بلغة Python، والواجهة بـ React وTypeScript ضمن إطار [Tauri](https://tauri.app)، ومحرك نسخة Android بلغة Rust. ويتولى [llama.cpp](https://github.com/ggml-org/llama.cpp) تشغيل النماذج. تجد خطوات البناء والاختبار في [دليل التطوير](docs/DEVELOPMENT.md).

للإبلاغ عن مشكلة، اضغط «بلغ عن مشكلة» داخل التطبيق، ولا يلزمك حساب. أو افتح بلاغًا في [صفحة البلاغات](https://github.com/TAXZR/DarLLM/issues) واذكر رقم الإصدار ونوع جهازك. الصفحة عامة، فلا تُدرج فيها محادثاتك أو معلوماتك الخاصة.

## الرخصة

الشيفرة المصدرية منشورة برخصة [GPL-3.0](LICENSE): يحق لك استخدامها وتعديلها، وإذا نشرت نسخة معدّلة وجب أن تتيح شيفرتها بالرخصة نفسها. وتُقدَّم من دون أي ضمان.

اسم DarLLM وشعاره ملك لطلال الشهري ولا تشملهما الرخصة، فعلى من ينشر نسخة معدّلة أن يغيّرهما. أما رخص البرامج المفتوحة المصدر المستخدمة ففي [هذا الملف](DarLLM_App/src/licenses.txt) و[هذا المجلد](DarLLM_Core/licenses)، وتظهر كذلك في إعدادات التطبيق.

</div>

---

<a id="english"></a>

## English

**DarLLM** (from *dar*, Arabic for "home") is an AI app with an Arabic interface that runs directly on your own device. Choose a model, download it once, and chat with it offline. Your conversations stay on your device.

**[Download the latest release](https://github.com/TAXZR/DarLLM/releases/latest)** for Windows 10/11 (64-bit) or Android 9+ (64-bit ARM).

**On Windows and Android**
- Chat with GGUF models, and search for more on Hugging Face
- Model suggestions that match your device
- Optional web search, with sources listed under the answer
- Use your computer's model from your phone on your home network, over an encrypted connection
- Digitally signed updates from this page

**On Windows only**
- Read PDF, Word, Excel, code, scanned documents and archives
- Edit PDFs, images, video and audio
- Generate images, transcribe speech, and turn text into speech
- Mind maps, a step-by-step agent, and read-only access to the GitHub repositories you allow

**Privacy.** No account and no tracking. What you write leaves your device in only four cases, all your choice: web search, which sends search terms (possibly your question itself) to [Tavily](https://www.tavily.com/privacy); Ollama's cloud models, which run on Ollama's servers; your own computer's model, if you pair your phone with it, which gets the chat encrypted inside your home network; and problem reports you send from the app, which are published on this repository's public issues page through a small service of ours on Cloudflare, without your chats or files. The app also contacts Hugging Face and GitHub to download models and components and to check for updates.

**Installing.** The Windows installer is not signed with a commercial certificate, so SmartScreen may show a warning. Make sure the file came from this page. Models are not included, and are usually several gigabytes each.

**Official source.** This page is the only official source of DarLLM. I am not responsible for copies, modifications or files published anywhere else. Third-party models and services are the responsibility of their owners. AI answers can be wrong, so check anything important.

**License.** The code is licensed under [GPL-3.0](LICENSE), without any warranty. The DarLLM name and logo belong to Talal Alshehri and are not covered by it. Build instructions (in Arabic) are in the [development guide](docs/DEVELOPMENT.md).

import { core } from './core'
import type { CoreError, Progress, StepStatus } from './core/client'

const operations: Record<string, string> = {
  'skill:file_ingest': 'إضافة ملف',
  'skill:file_info': 'قراءة معلومات ملف',
  'skill:file_search': 'البحث في الملفات',
  'skill:pdf_reader': 'قراءة PDF',
  'skill:image_info': 'قراءة معلومات صورة',
  'skill:calculator': 'الآلة الحاسبة',
  'skill:text_stats': 'عد الكلمات والأسطر',
  'skill:system_info': 'قراءة معلومات الجهاز',
  'file:ingest': 'إضافة ملف',
  'file:inspect': 'قراءة معلومات ملف',
  'file:search': 'البحث في الملفات',
  'pdf:extract': 'قراءة PDF',
  'image:inspect': 'قراءة معلومات صورة',
  'memory:read': 'قراءة الذاكرة',
  'memory:context': 'قراءة الذاكرة',
  'specialist:vision': 'فهم الصورة',
  'image:ingest': 'إضافة صورة',
  'github:read': 'قراءة مستودع من GitHub',
  'github:issues': 'قراءة الـ issues من GitHub',
  'github:commits': 'قراءة سجل التعديلات من GitHub',
}

/** An Arabic name for a built-in operation. Any other shows its own id, so it cannot pass for one. */
export function operationName(id: string): string {
  return Object.hasOwn(operations, id) ? operations[id]! : visible(id)
}

/** What a built-in operation that asks first will do. Its own description is in English, for the model. */
const about: Record<string, string> = {
  'skill:file_ingest': 'ينسخ الملف إلى مجلد DarLLM عشان يقدر المودل يقراه. الملف الأصلي ما يتغير.',
  'file:ingest': 'ينسخ الملف إلى مجلد DarLLM عشان يقدر المودل يقراه. الملف الأصلي ما يتغير.',
  'image:ingest': 'ينسخ الصورة إلى مجلد DarLLM عشان يقدر المودل يشوفها. الصورة الأصلية ما تتغير.',
}
const settings: Record<string, string> = {
  path: 'الملف',
  file_path: 'الملف',
  image_path: 'الصورة',
  query: 'كلمات البحث',
}

/** Any other operation is described in its own words, which are not ours. */
export function operationAbout(id: string, description: string): string {
  return Object.hasOwn(about, id) ? about[id]! : visible(description)
}

export function settingName(id: string, name: string): string {
  return Object.hasOwn(about, id) && Object.hasOwn(settings, name) ? settings[name]! : visible(name)
}

/** Spells out characters that are invisible or reorder text, so an approval shows exactly what will run. */
export function visible(text: string): string {
  return text.replace(
    /[\u0000-\u0008\u000B-\u001F\u007F-\u009F\u00AD\u061C\u200B\u200E\u200F\u2028-\u202E\u2060-\u2069\uFEFF]/g,
    (letter) => `[U+${letter.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0')}]`,
  )
}

const errors: Record<string, string> = {
  core_down: 'انقطع الاتصال بمحرك DarLLM.',
  core_start_failed: 'محرك DarLLM ما اشتغل. السبب مكتوب في ملف السجل داخل مجلد البيانات: logs\\darllm.log',
  core_missing: 'ما لقيت مجلد DarLLM_Core. إذا ثبت البرنامج من ملف التثبيت، ثبته مرة ثانية ومحادثاتك تبقى. وإذا تشغله من المشروع، خله داخل مجلده.',
  python_missing: 'ما لقيت Python. إذا ثبت البرنامج من ملف التثبيت، ثبته مرة ثانية ومحادثاتك تبقى. وإذا تشغله من المشروع، جهز مجلد .venv.',
  identity_damaged: 'ملف هوية المحادثات خربان. لا تحذفه، لأنه يربطك بمحادثاتك.',
  core_error: 'محرك DarLLM ما قدر يكمل الطلب. التفاصيل في ملف السجل داخل مجلد البيانات: logs\\darllm.log',
  timeout: 'الطلب أخذ وقت أطول من اللازم. جرب مرة ثانية.',
  request_timeout: 'الطلب أخذ وقت أطول من اللازم. جرب مرة ثانية.',
  incomplete: 'انقطع الرد قبل ما يكتمل.',
  bad_stream: 'وصلني رد ما أفهمه من محرك DarLLM.',
  no_model: 'ما فيه مودل شات على جهازك. افتح شاشة المودلات ونزل واحد يناسب جهازك.',
  runtime_unavailable: 'محرك المودل هذا ما هو شغال. إذا هو من مودلات Ollama افتح Ollama، أو اختر مودل ثاني من شاشة المودلات.',
  engine_stopped: 'المودل وقف قبل ما يكمل الرد. غالبًا الذاكرة امتلأت. جرب مرة ثانية، أو اختر مودل أصغر.',
  model_failed: 'المحرك المدمج ما قدر يشغل المودل هذا. ممكن الملف ناقص، أو أكبر من ذاكرة جهازك، أو نوعه أجدد من المحرك. جرب مودل ثاني من شاشة المودلات.',
  vision_unavailable: 'المودل هذا ما يشوف الصور. اختر من شاشة المودلات مودل يشوفها.',
  prompt_too_long: 'الكلام والملفات أكبر من اللي يستوعبه المودل. قصر الرسالة أو قلل الملفات.',
  memory_too_long: 'النص أطول من 4000 حرف. قصره واحفظه مرة ثانية، ما انحفظ شي.',
  unsupported_model: 'ما عندي محرك يشغل هذا النوع من المودلات. اختر ملف GGUF.',
  chat_busy: 'المحادثة هذي ترد عليك الحين. انتظر الرد يخلص أو وقفه، وجرب مرة ثانية.',
  chat_changed: 'المحادثة تغيرت عن اللي كان قدامك، فجبتها لك من جديد. جرب مرة ثانية.',
  too_many_edits: 'هذي الرسالة تحتها تعديلات كثيرة داخل بعض، فما أقدر أزيد عليها. اكتبها رسالة جديدة.',
  model_busy: 'المودل مشغول الحين، أو فيه مودل ثاني ينزل. انتظر شوي وجرب مرة ثانية.',
  not_a_model: 'هذا ما هو مودل GGUF كامل. إذا المودل مقسم على كم ملف، اخترها كلها مع بعض. وإذا هو في مجلد المودلات، اضغط "حدث القائمة".',
  disk_full: 'ما فيه مساحة كافية في القرص. فضي مساحة وجرب مرة ثانية.',
  no_connection: 'ما قدرت أبحث، لأني ما وصلت لموقع Hugging Face. تأكد من النت وجرب مرة ثانية.',
  offline: 'انقطع الاتصال بالإنترنت. اللي نزل محفوظ، كمل متى ما رجع النت.',
  download_refused: 'موقع التنزيل رفض الطلب. ممكن الملف انشال من مكانه. جرب بعدين أو اختر مودل ثاني.',
  download_damaged: 'الملف وصل خربان، فحذفته. نزله من جديد.',
  plugin_offline: 'ما قدرت أوصل للخدمة. تأكد من الإنترنت وجرب مرة ثانية.',
  plugin_failed: 'الخدمة ما ردت بشكل صحيح. جرب بعد شوي.',
  plugin_refused: 'الخدمة حولتني لعنوان غريب، فوقفت الطلب.',
  plugin_limit: 'وصلت حد الطلبات اللي تسمح به الخدمة. انتظر ساعة وجرب، والحد أعلى بكثير إذا سجلت دخولك.',
  plugin_not_found: 'ما لقيته. يا الاسم غلط، أو المستودع خاص وما له إذن.',
  plugin_empty: 'المستودع فاضي.',
  plugin_bad_name: 'اكتبه بهالشكل: owner/name، أو الصق رابط المستودع من GitHub.',
  plugin_too_many: 'أكثر شي 20 مستودع مسموح في نفس الوقت. الغ السماح عن واحد وجرب.',
  plugin_not_allowed: 'المستودع هذا ما سمحت به.',
  plugin_no_sign_in: 'تسجيل الدخول ما هو مفعل في هذي النسخة.',
  plugin_denied: 'انلغى تسجيل الدخول من صفحة GitHub.',
  plugin_code_expired: 'انتهى وقت الرمز. سجل من جديد عشان يطلع لك رمز ثاني.',
  plugin_signed_out: 'انتهى تسجيل دخولك. سجل مرة ثانية.',
  reader_crashed: 'ما قدرت أفتح الملف. القارئ المعزول وقف عنده، فممكن الملف خربان أو فيه شي مضر. DarLLM شغال عادي وملفاتك ومحادثاتك سليمة.',
  reader_slow: 'فتح الملف أخذ وقت أطول من اللازم فوقفته. DarLLM شغال عادي.',
  reader_memory: 'فتح الملف يحتاج ذاكرة أكثر من الحد المسموح فوقفته. DarLLM شغال عادي.',
  reader_disk: 'اللي طلع من الملف ملا القرص، فوقفته ومسحته. فضي مساحة وجرب مرة ثانية.',
  reader_refused: 'الويندوز ما سمح بتشغيل القارئ المعزول، وما أفتح ملفاتك بدونه عشان سلامة جهازك. جرب مرة ثانية، والسبب مكتوب في ملف السجل: logs\\darllm.log',
  picture_unreadable: 'ما قدرت أفتح الصورة. ممكن تكون خربانة أو نوعها ما هو مدعوم.',
  picture_too_large: 'الصورة أبعادها أكبر من اللي أقدر أفتحه. صغرها وجرب.',
  image_unreadable: 'ما قدرت أفتح الصورة اللي تبي أعدل عليها. ممكن تكون خربانة أو نوعها ما هو مدعوم.',
  update_offline: 'ما وصلت لصفحة DarLLM في GitHub. تأكد من النت وجرب مرة ثانية، واللي نزل محفوظ.',
  update_refused: 'لقيت تحديث بس توقيعه ما هو توقيع DarLLM، فما أخذته. نسختك سليمة وكمل عليها.',
  update_damaged: 'ملف التحديث ما طابق الملف الموقع، فحذفته وما ثبتت شي. نزله مرة ثانية.',
  update_gone: 'ملف التحديث ما هو موجود في صفحة GitHub. جرب بعدين.',
  update_too_new: 'هذا الإصدار يحتاج نظام أحدث من اللي في جهازك. نسختك الحالية تكمل معك.',
  update_blocked: 'الويندوز أو برنامج الحماية منع ملف التثبيت. نسختك ما تغيرت.',
  report_offline: 'ما قدرت أرسل البلاغ. تأكد من النت واضغط أرسل مرة ثانية، وكلامك باقي مثل ما هو.',
  report_closed: 'الإبلاغ من التطبيق موقف حاليًا. تقدر تنسخ كلامك وتكتبه في صفحة DarLLM، بس تحتاج حساب في GitHub.',
  report_limit: 'أرسلت اليوم أكثر شي مسموح من شبكتك. جرب بكرة، وكلامك باقي هنا لين تسكر التطبيق.',
  report_later: 'وصلتنا بلاغات كثيرة في وقت قصير. جرب بعد ساعة، وكلامك باقي هنا لين تسكر التطبيق.',
  report_full: 'وصلنا اليوم أكثر عدد نستقبله من البلاغات. جرب بكرة، وكلامك باقي هنا لين تسكر التطبيق.',
  report_busy: 'بلاغك في الطريق. انتظر دقيقة واضغط أرسل مرة ثانية عشان تتأكد، وما راح يتكرر.',
  report_refused: 'ما انقبل البلاغ. اكتب 10 حروف على الأقل، وجرب مرة ثانية.',
  report_failed: 'ما وصل البلاغ لصفحة GitHub. جرب بعد شوي، وكلامك باقي مثل ما هو.',
  phones_port: 'ما قدرت أفتح الاتصال، لأن برنامج ثاني ماخذ مكانه. أعد تشغيل الكمبيوتر وجرب مرة ثانية.',
  phones_off: 'الربط مطفي. شغله أول.',
  phones_many: 'أكثر شي 10 جوالات. الغ ربط واحد ما تستخدمه وجرب.',
  phones_no_network: 'الكمبيوتر ما هو على شبكة بيت. وصله على الراوتر نفسه اللي عليه جوالك وجرب.',
  phones_public: 'شبكتك معلمة عامة (Public) في Windows، والربط يشتغل في شبكة البيت بس. إذا هذي شبكة بيتك، افتح إعدادات Windows، ثم «الشبكة والإنترنت»، ثم خصائص الشبكة، واختر «شبكة خاصة» (Private).',
  phones_answering: 'جوالك يستخدم المودل الحين، ورده بينقطع. انتظره يخلص، أو وقفه من «مودل الكمبيوتر على جوالك» في الإعدادات، وجرب مرة ثانية.',
  phones_failed: 'ما قدرت أجهز الربط. جرب مرة ثانية.',
  computer_away: 'ما وصلت لكمبيوترك. تأكد إنه صاحي وDarLLM مفتوح عليه والربط شغال، وإن الجوال على نفس الشبكة. وإذا ما نفع، اسمح لـ DarLLM في جدار حماية Windows للشبكات الخاصة، وتأكد إن شبكة الكمبيوتر معلمة خاصة (Private).',
  computer_other: 'اللي رد علي في عنوان كمبيوترك له هوية غير اللي انربطت معها. إذا هو كمبيوترك وتغير فيه شي، الغ الربط واربطه من جديد. وإذا كمبيوترك طافي، شغله وجرب.',
  computer_too_long: 'الكلام أطول من اللي يستوعبه المودل اللي على كمبيوترك. قصر الرسالة، أو ابدأ محادثة جديدة.',
  computer_lost: 'انقطع الاتصال بكمبيوترك قبل ما يكتمل الرد. تأكد إنه صاحي وجرب مرة ثانية.',
  computer_refused: 'كمبيوترك ما عاد يعرف هذا الجوال. الغ الربط من شاشة المودلات واربطه من جديد.',
  computer_no_model: 'ما فيه مودل شات على كمبيوترك. نزل واحد من DarLLM اللي عليه.',
  computer_cloud: 'المودل المختار على كمبيوترك سحابي، يعني كلامك بيطلع من البيت، فما أرسلته له. اختر على الكمبيوتر مودل يشتغل عليه نفسه.',
  computer_busy: 'كمبيوترك مشغول الحين: يرد على سؤال ثاني أو يرسم صورة، أو انوقف الرد من عنده. جرب بعد شوي.',
  computer_failed: 'كمبيوترك ما قدر يكمل الرد. افتح DarLLM عليه وتأكد إن المودل يرد هناك.',
  computer_version: 'إصدار DarLLM في جوالك غير اللي في كمبيوترك. حدث الاثنين وجرب.',
  computer_code: 'هذا ما هو رمز DarLLM. صور الرمز اللي يطلع في إعدادات DarLLM على الكمبيوتر.',
  computer_code_old: 'الرمز انتهى وقته أو انستخدم. اطلع رمز جديد من الكمبيوتر وصوره.',
  computer_no_code: 'ما لقيت الرمز في الصورة. قرب الجوال من الشاشة شوي وخل الرمز كله واضح في الصورة.',
  computer_permission: 'Android يحتاج إذنك عشان أوصل لأجهزة بيتك. اسمح لـ DarLLM بالوصول للشبكة المحلية من إعدادات التطبيق في الجوال.',
  limit_reached: 'وصلت الحد المسموح. أعد تشغيل البرنامج وجرب مرة ثانية.',
  forbidden: 'هذي العملية ما هي مسموحة.',
  invalid_request: 'فيه قيمة ما فهمتها. تأكد من اللي كتبته وجرب مرة ثانية.',
  not_found: 'ما لقيت المطلوب. ممكن انحذف.',
  not_safe: 'ما أفتح هذا النوع من هنا، لأنه ممكن يشغل برنامج على جهازك.',
  no_image_model: 'ما عندك مودل يرسم للحين. نزل واحد من شاشة المودلات.',
  image_no_edit: 'مودل الرسم هذا ما يعدل على الصور. اختر FLUX.2 klein من شاشة المودلات، أو شيل الصورة واكتب وش تبيني أرسم.',
  image_files: 'في وضع الرسم أرفق صورة وحدة بس، بدون ملفات ثانية.',
  image_english: 'مودل الرسم هذا يفهم الإنجليزي بس، وما قدرت أترجم له. اكتب الوصف بالإنجليزي، أو شغل مودل شات يترجم لك.',
  image_failed: 'ما ضبطت الصورة. ممكن ذاكرة جهازك ما تكفي المودل هذا. سكر البرامج الثقيلة وجرب، أو اختر مودل رسم أخف.',
  listening_failed: 'محرك التفريغ ما قدر يكمل. ممكن ذاكرة جهازك ما تكفي المودل هذا، فجرب واحد أخف.',
  no_voice_model: 'ما عندك مودل يقرا بصوت للحين. نزله من شاشة المودلات.',
  voice_failed: 'ما قدرت أقرا الرد بصوت. جرب مرة ثانية.',
  nothing_to_say: 'ما فيه كلام أقراه هنا، كله كود أو رموز.',
  media_gone: 'المودل هذا انحذف. اختر واحد ثاني من شاشة المودلات.',
  window_failed: 'ما قدرت أحفظ مكان النافذة. جرب مرة ثانية، وإذا تكرر سكر البرنامج وافتحه.',
  open_failed: 'ما لقيت برنامج يفتح هذا الملف.',
  not_a_file: 'المجلدات ما تنضاف. اختر الملفات نفسها.',
  file_too_large: 'الملف كبير مرة. الحد 4 GB للفيديو والصوت، و500 MB لملف PDF، و100 MB للباقي.',
  file_failed: 'ما قدرت أقرأ الملف أو أكتبه. تأكد إن فيه مساحة وإنه ما هو مفتوح في برنامج ثاني.',
  too_many_files: 'أكثر شي 32 ملف في الرسالة الواحدة. اللي زاد ما انضاف.',
}

/** What differs on a phone, which has no log file, folders or Ollama. */
const phoneErrors: Record<string, string> = {
  core_down: 'صار خلل داخل التطبيق. سكره وافتحه من جديد، ومحادثاتك محفوظة.',
  core_error: 'ما قدرت أكمل الطلب. جرب مرة ثانية.',
  engine_stopped: 'المودل وقف قبل ما يكمل الرد. غالبًا ذاكرة الجوال امتلأت. سكر التطبيقات الثانية وجرب، أو اختر مودل أصغر.',
  model_failed: 'المودل ما اشتغل. ممكن أكبر من ذاكرة جوالك، أو نوعه أجدد من المحرك. جرب مودل أصغر من شاشة المودلات.',
  prompt_too_long: 'الرسالة أطول من اللي يستوعبه المودل على الجوال. قصرها وجرب.',
  disk_full: 'ما فيه مساحة كافية في الجوال. فضي مساحة وجرب مرة ثانية.',
  file_failed: 'ما قدرت أحفظ في تخزين الجوال. تأكد إن فيه مساحة فاضية.',
}

export function explain(error?: Pick<CoreError, 'code' | 'message'> | null): string {
  if (!error) return 'صار خطأ غير متوقع. جرب مرة ثانية.'
  if (core.phone && Object.hasOwn(phoneErrors, error.code)) return phoneErrors[error.code]!
  return Object.hasOwn(errors, error.code) ? errors[error.code]! : `صار خطأ غير متوقع (${error.code}). جرب مرة ثانية، وإذا تكرر سكر التطبيق وافتحه.`
}

/** What Core is doing before it answers. Empty for a stage this window does not know. */
export function progressText({ stage, done, total, words }: Progress): string {
  if (stage === 'load') return 'أشغل المودل…'
  if (stage === 'load_cpu') return 'ما اشتغل المودل على كرت الشاشة، أشغله على المعالج…'
  if (stage === 'wait_phone') return 'جوالك يستخدم المودل الحين، وأرد عليك أول ما يخلص…'
  if (stage === 'wait_drawing') return 'أرسم صورة الحين، وأرد عليك أول ما أخلصها…'
  if (stage === 'wait_model') return 'المودل يرد على شي ثاني، وأرسم أول ما يخلص…'
  if (stage === 'scan') return `أقرأ الصفحات المصورة: ${done} من ${total}`
  if (stage === 'pages') return `أقرأ الملف: صفحة ${done} من ${total}`
  if (stage === 'archive') return `أقرأ الملفات المضغوطة: الملف ${done}`
  if (stage === 'web_plan') return 'أشوف وش أبحث عنه…'
  if (stage === 'web') return `أبحث في النت: «${words ?? ''}»`
  if (stage === 'web_read') return `أقرأ وأقارن ${done === 1 ? 'صفحة' : done === 2 ? 'صفحتين' : `${done} ${done <= 10 ? 'صفحات' : 'صفحة'}`}…`
  if (stage === 'plugin:github') return 'أقرأ من GitHub…'
  if (stage === 'listen') return done > 0 ? `أسمع التسجيل وأكتبه: ${done}%` : 'أسمع التسجيل…'
  if (stage === 'edit_words') return 'أشوف وش تبي أسوي بالملف…'
  if (stage === 'edit_tool') return `أنزل أداة الفيديو، مرة وحدة بس: ${size(done)} من ${size(total)}`
  if (stage === 'edit_video') return `أشتغل على المقطع: ${done}%`
  if (stage === 'edit_pages') return `أشتغل على الصفحات: ${done} من ${total}`
  if (stage === 'edit_shrink') return `أصغر الصور اللي في الملف: ${done} من ${total}`
  if (stage === 'edit_files') return total > 1 ? `أشتغل على الملفات: ${done} من ${total}` : 'أشتغل على الملف…'
  if (stage === 'draw_words') return 'أترجم وصفك لمودل الرسم…'
  if (stage === 'draw') return total > 0 ? `أرسم: خطوة ${done} من ${total}` : 'أجهز الرسم…'
  if (stage === 'search') return 'أدور في الملف عن اللي يخص سؤالك…'
  return ''
}

/** How a step stands. Once the answer is over, nothing is running or waiting any more. */
export function stepState(status: StepStatus, live: boolean): string {
  if (status === 'succeeded') return 'خلصت'
  if (status === 'failed') return 'ما ضبطت'
  if (status === 'blocked') return 'ما بدت، لأن خطوة قبلها ما ضبطت'
  if (status === 'running') return live ? 'شغال عليها' : 'وقفت'
  if (status === 'pending' && live) return 'تنتظر'
  return 'ما بدت'
}

/** Core adds where a model runs to its name. */
export const modelName = (name: string) => name.replace(/ • Local$/, '')

export function size(bytes: number): string {
  const [unit, scale] = bytes >= 1e9 ? ['GB', 1e9] : bytes >= 1e6 ? ['MB', 1e6] : ['KB', 1e3]
  return `${(bytes / (scale as number)).toFixed(1)} ${unit}`
}

export function duration(seconds: number): string {
  const minutes = Math.ceil(seconds / 60)
  if (minutes < 60) return minutes === 1 ? 'دقيقة' : minutes === 2 ? 'دقيقتين' : `${minutes} ${minutes <= 10 ? 'دقايق' : 'دقيقة'}`
  const hours = Math.round(minutes / 60)
  return hours === 1 ? 'ساعة تقريبًا' : hours === 2 ? 'ساعتين تقريبًا' : `${hours} ${hours <= 10 ? 'ساعات' : 'ساعة'} تقريبًا`
}

const greetings = {
  morning: ['صباح الخير، بوش نبدأ؟', 'أهلًا، وش خطة اليوم؟', 'صباح النور، وش في بالك؟', 'يا هلا، وش عندنا اليوم؟'],
  day: ['أهلًا، بوش نبدأ؟', 'هلا والله، وش في بالك؟', 'طاب يومك، بوش أساعدك؟', 'يا هلا، وش عندنا اليوم؟'],
  evening: ['مساء الخير، بوش نبدأ؟', 'هلا والله، وش في بالك؟', 'مساء النور، بوش أساعدك؟', 'أهلًا، وش عندنا الليلة؟'],
  night: ['هلا والله، وش عندنا الليلة؟', 'أهلًا، وش في بالك؟', 'مساء الخير، بوش نبدأ؟', 'يا هلا، بوش أساعدك؟'],
}

/** Another one each turn, for the time of the day. */
export function greeting(hour: number, turn = 0): string {
  const time = hour < 4 || hour >= 23 ? 'night' : hour < 12 ? 'morning' : hour < 17 ? 'day' : 'evening'
  return greetings[time][turn % greetings[time].length]!
}

/** Splits conversations (newest first) into day groups. */
export function groupByDay<T extends { updated_at: string }>(items: T[], now: Date): { label: string; items: T[] }[] {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const groups: { label: string; items: T[] }[] = []
  for (const item of items) {
    const age = Math.round((day(now) - day(new Date(item.updated_at))) / 86_400_000)
    const label = age <= 0 ? 'اليوم' : age === 1 ? 'أمس' : age <= 7 ? 'آخر أسبوع' : 'أقدم'
    const last = groups.at(-1)
    if (last?.label === label) last.items.push(item)
    else groups.push({ label, items: [item] })
  }
  return groups
}

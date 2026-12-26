import type { Conversation } from './core'

/**
 * What the start screen offers, by the subjects of the user's own conversations. It is found here,
 * with these lists: no model runs for it and nothing leaves the device.
 *
 * Every offer is general and written beforehand, so the screen, which others may see, never shows
 * something the user wrote. For the same reason there is no subject here for private matters such
 * as health, money, religion or family. Do not add one.
 */
interface Subject {
  /** As `words` below gives them. One with "*" at its end also matches longer words. */
  words: string
  /** Seven of each, so that the turns below reach them all. */
  offers: string[]
}

export const subjects: Record<string, Subject> = {
  java: {
    words: 'java جافا oop كلاس كلاسات class classes inheritance polymorphism encapsulation arraylist interface constructor وراثه كائنيه javafx',
    offers: [
      'اشرح لي الفرق بين interface وabstract class بمثال',
      'اشرح لي polymorphism بمثال من الحياة',
      'عطني تمرين قصير على الوراثة بدون الحل',
      'متى أستخدم ArrayList ومتى LinkedList؟',
      'وش فايدة encapsulation في مشروع حقيقي؟',
      'اشرح لي exceptions في Java خطوة خطوة',
      'وش أشهر الأخطاء في تصميم الكلاسات؟',
    ],
  },
  code: {
    words: 'كود اكواد برمج* مبرمج* داله دوال code coding programming python بايثون c++ c# javascript typescript react rust html css debug bug api git github loop pointer*',
    offers: [
      'عطني تحدي برمجي قصير يناسب مستواي',
      'اشرح لي وش يصير لما أشغل برنامج',
      'كيف أقرا كود كتبه غيري وأفهمه بسرعة؟',
      'علمني طريقة مرتبة أكتشف فيها الأخطاء',
      'اشرح لي الفرق بين compiler وinterpreter',
      'وش يخلي الكود سهل القراءة؟ عطني مثال قبل وبعد',
      'اشرح لي الـ API كأني أول مرة أسمع فيه',
    ],
  },
  algorithms: {
    words: 'خوارزم* algorithm* recursion recursive ريكيرجن sorting complexity stack queue tree graph hashmap linkedlist leetcode',
    offers: [
      'اشرح لي recursion بمثال بسيط',
      'اشرح لي Big O بدون تعقيد',
      'كيف يشتغل binary search؟ امش معي خطوة خطوة',
      'متى أستخدم stack ومتى queue؟',
      'قارن لي بين أشهر خوارزميات الترتيب',
      'كيف يلقى hash map القيمة بهالسرعة؟',
      'عطني سؤال خوارزميات مع تلميح بدون الحل',
    ],
  },
  databases: {
    words: 'sql mysql postgres* sqlite database databases mongodb erd normalization داتابيس',
    offers: [
      'اشرح لي أنواع JOIN بجدولين صغار',
      'وش يعني normalization ومتى أحتاجه؟',
      'متى أستخدم SQL ومتى NoSQL؟',
      'اشرح لي primary key وforeign key بمثال',
      'كيف يسرع الـ index البحث في الجدول؟',
      'عطني تمرين SQL قصير بدون الحل',
      'صمم معي قاعدة بيانات لمكتبة صغيرة',
    ],
  },
  linux: {
    words: 'linux لينكس لينوكس ubuntu اوبنتو arch fedora debian hyprland bash terminal wsl wsl2 docker دوكر sudo systemd',
    offers: [
      'وش أهم عشر أوامر في Linux للي توه يبدأ؟',
      'اشرح لي صلاحيات الملفات في Linux',
      'وش الفرق بين container وvirtual machine؟',
      'اشرح لي الـ pipe في الـ terminal بأمثلة',
      'علمني أكتب أول bash script مفيد',
      'اشرح لي كيف يقلع Linux من البداية',
      'قارن لي بين Arch وFedora وUbuntu',
    ],
  },
  ai: {
    words: 'اصطناعي* llm llms gguf ollama llama* qwen* gemma* chatgpt claude gemini prompt prompts برومبت مودل مودلات rag transformer* نيورال neural',
    offers: [
      'كيف يتوقع المودل الكلمة الجاية؟',
      'وش يعني token وليش يهم؟',
      'علمني أكتب prompt واضح بمثال قبل وبعد',
      'ليش المودلات أحيانًا تخترع معلومات؟',
      'اشرح لي quantization بشكل بسيط',
      'وش الفرق بين RAG وfine-tuning؟',
      'وش يعني context window وليش له حد؟',
    ],
  },
  networks: {
    words: 'شبكات network networks networking tcp udp dns router راوتر subnet* سيبراني* cyber* cybersecurity firewall vpn',
    offers: [
      'وش يصير من يوم أكتب عنوان موقع لين يفتح؟',
      'اشرح لي الفرق بين TCP وUDP',
      'كيف يحمي HTTPS بياناتي؟',
      'اشرح لي DNS بمثال من الحياة',
      'وش الفرق بين التشفير والـ hashing؟',
      'كيف أعرف رسالة الاحتيال من الحقيقية؟',
      'اشرح لي طبقات OSI بطريقة تثبت',
    ],
  },
  hardware: {
    words: 'كرت كروت معالج معالجات بروسيسر gpu cpu rtx* gtx* radeon nvidia amd ryzen ram ssd nvme هاردوير hardware motherboard مذربورد تجميعه لابتوب لابتوبات laptop oled fps بنشمارك overclock*',
    offers: [
      'كيف أعرف القطعة اللي تبطي جهازي؟',
      'وش الفرق الفعلي بين RAM وVRAM؟',
      'كيف أقارن بين معالجين بدون كلام التسويق؟',
      'اشرح لي أنواع الشاشات: OLED وIPS وVA',
      'وش يفرق SSD من نوع NVMe عن SATA؟',
      'كيف أختار مزود طاقة يناسب التجميعة؟',
      'وش الأشياء اللي ما تستاهل أدفع فيها زيادة؟',
    ],
  },
  games: {
    words: 'لعبه العاب قيمنق قيمر game games gaming steam ستيم ps5 بلايستيشن playstation xbox اكسبوكس نينتندو nintendo ماينكرافت minecraft فورتنايت fortnite فالورانت valorant',
    offers: [
      'كيف ترسم الألعاب الإضاءة والظلال؟',
      'اخترع لنا لعبة ألغاز نصية ونلعبها هنا',
      'وش الفرق بين ray tracing والإضاءة العادية؟',
      'عطني فكرة لعبة صغيرة أقدر أبرمجها',
      'وش يخلي تصميم المرحلة ممتع؟',
      'العب معي عشرين سؤال',
      'كيف يعرف الخصم في الألعاب وين يروح؟',
    ],
  },
  phones: {
    words: 'android اندرويد iphone ايفون ios apk adb سامسونج samsung جالكسي جوال جوالات جوالي',
    offers: [
      'وش الأشياء اللي تهم فعلًا لما أختار جوال؟',
      'كيف أطول عمر بطارية الجوال؟',
      'وش الفرق بين ذاكرة الجوال والتخزين؟',
      'كيف أراجع صلاحيات التطبيقات صح؟',
      'ليش يبطي الجوال مع الوقت؟',
      'وش الفرق بين تطبيق أصلي وتطبيق ويب؟',
      'كيف أرتب صور جوالي بطريقة تستمر؟',
    ],
  },
  maths: {
    words: 'رياضيات تفاضل تكامل اشتقاق مشتقه معادله معادلات مصفوف* احتمالات احصاء جبر calculus integral* derivative* matrix matrices algebra math maths probability statistics',
    offers: [
      'اشرح لي فكرة المشتقة بدون قوانين',
      'اشرح لي الاحتمال الشرطي بمثال يومي',
      'وش فايدة المصفوفات في الواقع؟',
      'كيف أفهم المسألة قبل ما أحلها؟',
      'عطني مسألة منطق وخلني أحاول أول',
      'وش العلاقة بين التكامل والمساحة؟',
      'وش الفرق بين المتوسط والوسيط ومتى أستخدمهم؟',
    ],
  },
  science: {
    words: 'فيزياء كيمياء physics chemistry biology الفلك فلك فضاء جاذبيه كهرباء ذرات',
    offers: [
      'اشرح لي ليش السماء زرقاء',
      'اشرح لي النسبية بمثال أقدر أتخيله',
      'وش يصير داخل البطارية لما تشحن؟',
      'كيف تطير الطيارة فعلًا؟',
      'اشرح لي قوانين نيوتن من مواقف يومية',
      'وش الفرق بين الذرة والجزيء؟',
      'احك لي عن الثقوب السوداء ببساطة',
    ],
  },
  study: {
    words: 'اختبار اختبارات اختباري فاينل ميدترم كويز كويزات مذاكره اذاكر ذاكر محاضره محاضرات سلايد سلايدات الجامعه جامعه جامعتي واجب واجبات مقرر exam exams quiz midterm assignment lecture homework',
    offers: [
      'سو لي خطة مذاكرة لأسبوع',
      'اختبرني في موضوع أختاره، سؤال سؤال',
      'علمني طريقة أراجع فيها بدون ما أنسى',
      'كيف ألخص محاضرة طويلة في صفحة؟',
      'كيف أوزع وقتي داخل الاختبار؟',
      'اشرح لي مفهوم صعب وخلني أعيده بكلامي',
      'كيف أبدأ أذاكر لما أكون مأجل كل شي؟',
    ],
  },
  english: {
    words: 'انجليزي* انقلش english ترجم ترجمه ترجملي translate translation grammar قرامر ielts ايلتس toefl توفل',
    offers: [
      'سولف معي بالإنجليزي وصحح أخطائي',
      'عطني خمس كلمات إنجليزية مفيدة مع جمل',
      'متى أستخدم present perfect؟',
      'علمني عبارات إنجليزية لاجتماع عمل',
      'وش أكثر أخطاء العرب في الإنجليزي؟',
      'اشرح لي الفرق بين affect وeffect',
      'اختبرني في الإنجليزي بأسئلة قصيرة',
    ],
  },
  writing: {
    words: 'ايميل ايميلات email emails مقال مقاله مقالات تقرير تقارير report essay خطاب خطابات صياغه لينكدان linkedin',
    offers: [
      'ساعدني أكتب إيميل رسمي وقصير',
      'كيف أبدأ مقال يشد من أول سطر؟',
      'عطني هيكل واضح لتقرير',
      'علمني أختصر كلامي بدون ما يضيع المعنى',
      'وش الفرق بين الملخص والمقدمة؟',
      'كيف أرفض طلب بأدب في رسالة؟',
      'عطني تمرين كتابة ياخذ عشر دقايق',
    ],
  },
  office: {
    words: 'اكسل excel spreadsheet بوربوينت powerpoint presentation slides',
    offers: [
      'وش أهم معادلات Excel اللي توفر وقت؟',
      'اشرح لي Pivot Table بمثال صغير',
      'كيف أسوي عرض ما يمل منه الناس؟',
      'اشرح لي XLOOKUP خطوة خطوة',
      'كيف أختار الرسم البياني المناسب لبياناتي؟',
      'رتب لي عرض من خمس شرائح لفكرة أختارها',
      'كيف أتدرب على الإلقاء قبل العرض؟',
    ],
  },
  design: {
    words: 'تصميم تصاميم صمم شعار شعارات logo design figma فوتوشوب photoshop الوان ui ux',
    offers: [
      'كيف أختار ألوان تمشي مع بعض؟',
      'وش يخلي الشعار ينحفظ من أول مرة؟',
      'اشرح لي الفرق بين UI وUX',
      'كيف أختار خط عربي مريح للقراءة؟',
      'وش أشهر أخطاء تصميم الشاشات؟',
      'علمني قواعد المسافات في التصميم',
      'عطني تحدي تصميم صغير لليوم',
    ],
  },
  projects: {
    words: 'مشروع مشروعي مشاريع project projects startup ستارتب تطبيق تطبيقي',
    offers: [
      'ساعدني أقسم مشروع كبير لخطوات صغيرة',
      'كيف أعرف إن فكرتي تستاهل أبدأ فيها؟',
      'عطني أفكار مشاريع تخلص في نهاية أسبوع',
      'وش أول نسخة مفيدة أقدر أطلعها من فكرة؟',
      'كيف أكتب README يفهمه أي أحد؟',
      'اسألني أسئلة ترتب لي فكرة مشروع',
      'كيف أكمل المشروع بعد ما يروح الحماس؟',
    ],
  },
  cooking: {
    words: 'طبخ طبخه اطبخ وصفات اكله اكلات كبسه مقادير باستا قهوه recipe recipes cooking coffee',
    offers: [
      'عطني عشاء سريع من أشياء موجودة في كل بيت',
      'وش أطبخ إذا عندي دجاج ورز بس؟',
      'كيف أضبط الرز كل مرة؟',
      'اشرح لي الفرق بين طرق تحضير القهوة',
      'عطني فطور يجهز في عشر دقايق',
      'كيف أوازن الطعم إذا زاد الملح؟',
      'رتب لي أكل أسبوع بسيط',
    ],
  },
  travel: {
    words: 'سفر سفره اسافر سياحه فندق فنادق طيران رحله رحلات travel trip hotel flight',
    offers: [
      'سو لي قائمة أغراض للسفر',
      'كيف أرتب رحلة ثلاثة أيام بدون زحمة؟',
      'وش أسأل نفسي قبل ما أختار وجهة؟',
      'كيف أسافر بشنطة وحدة صغيرة؟',
      'علمني عبارات تفيدني في أي بلد',
      'كيف أتأقلم مع فرق التوقيت؟',
      'اقترح لي نوع رحلة يناسبني بعد كم سؤال',
    ],
  },
  football: {
    words: 'كوره مباراه مباريات الدوري football soccer fifa فيفا المونديال',
    offers: [
      'اشرح لي قانون التسلل بشكل واضح',
      'وش الفرق بين خطة 4-3-3 و3-5-2؟',
      'وش يعني الضغط العالي ومتى ينجح؟',
      'اشرح لي وش يسوي لاعب الارتكاز',
      'كيف يقيس xG خطورة الفرصة؟',
      'اختبرني في قوانين كرة القدم',
      'متى يتدخل الـ VAR ومتى لا؟',
    ],
  },
  stories: {
    words: 'كتاب روايه روايات قصه قصص قصيده فيلم افلام مسلسل مسلسلات انمي book books novel story movie anime',
    offers: [
      'اكتب لي قصة قصيرة بنهاية ما أتوقعها',
      'ابدأ قصة ونكملها أنا وياك بالدور',
      'اقترح لي نوع كتب يناسبني بعد كم سؤال',
      'كيف أرجع أقرا بشكل منتظم؟',
      'وش يخلي الشخصية في القصة مقنعة؟',
      'اكتب لي بيتين عن الليل',
      'كيف تبنى المفاجأة في القصة؟',
    ],
  },
}

/** Older conversations say little about what somebody does now. */
const RECENT = 30
const SHOWN = 3
/** The strongest subjects that take turns on the screen. */
const TURNING = 5

/** One way to write a word, whatever its case, vowels, hamza and last letter are. */
const plain = (text: string) =>
  text.toLowerCase().normalize('NFKD').replace(/[\p{M}ـ]/gu, '').replace(/ة/g, 'ه').replace(/ى/g, 'ي')

/** The words of a text, each as it is and without what Arabic joins to its start ("وبالكود" gives "كود"). */
export function words(text: string): Set<string> {
  const found = new Set<string>()
  for (const word of plain(text).match(/[\p{L}\p{N}+#]+/gu) ?? []) {
    found.add(word)
    for (const joined of [/^[وف]/, /^[وف]?(?:[بك]?ال|لل|[بل])/]) {
      const bare = word.replace(joined, '')
      if (bare.length > 2 || /^[a-z]/.test(bare)) found.add(bare)
    }
  }
  return found
}

const known = Object.values(subjects).map(({ words, offers }) => {
  const all = plain(words).split(' ')
  return {
    offers,
    whole: new Set(all.filter((word) => !word.endsWith('*'))),
    starts: all.filter((word) => word.endsWith('*')).map((word) => word.slice(0, -1)),
  }
})

/** Offers for the user, the strongest subject first. Empty when their conversations are about nothing known. */
export function suggest(conversations: Pick<Conversation, 'title' | 'asked'>[], turn: number): string[] {
  const scores = known.map(() => 0)
  conversations.slice(0, RECENT).forEach(({ title, asked }, age) => {
    const said = [...words([title, ...asked].join('\n'))]
    known.forEach(({ whole, starts }, n) => {
      const hits = said.filter((word) => whole.has(word) || starts.some((start) => word.startsWith(start))).length
      scores[n]! += Math.min(hits, 3) * 0.9 ** age
    })
  })
  const [first, ...others] = known
    .map(({ offers }, n) => ({ offers, score: scores[n]! }))
    .filter(({ score }) => score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, TURNING)
  if (!first) return []
  const beside = SHOWN - 1
  const chosen = [first, ...(others.length > beside ? Array.from({ length: beside }, (_, n) => others[(turn * beside + n) % others.length]!) : others)]
  // With fewer subjects than places, one subject gives several offers.
  const each = Math.ceil(SHOWN / chosen.length)
  return Array.from({ length: SHOWN }, (_, place) => {
    const { offers } = chosen[place % chosen.length]!
    return offers[(turn * each + Math.floor(place / chosen.length)) % offers.length]!
  })
}

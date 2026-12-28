<div align="center">

# ⚡ Dipo Code (`dipo-claude-code`) — v3.0.0

**محرك البرمجة بالذكاء الاصطناعي المتكامل لتشغيل Claude Code وأقوى أدوات البرمجة على 61 مزوداً — بتدوير مفاتيح تلقائي، توجيه ذكي، منظّف سياق، لوحة تحليلات X-Ray، سيرفر MCP لفهم الكود، نقاط حفظ Git، وذاكرة هجينة ما بتنساش!**

*تطوير وتعديل وهندسة: **Mohamed Dipo** 🚀*

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-0891b2.svg?style=for-the-badge)](https://github.com/mohameddipo/dipo-claude-code/blob/main/LICENSE)
[![Python >=3.12](https://img.shields.io/badge/python-%3E%3D3.12-06b6d4.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Testing: Pytest](https://img.shields.io/badge/Testing-Pytest-10b981.svg?style=for-the-badge)](https://github.com/pytest-dev/pytest)
[![Formatter: Ruff](https://img.shields.io/badge/Formatter-ruff-0284c7.svg?style=for-the-badge)](https://github.com/astral-sh/ruff)

[إيه هو Dipo Code؟](#-إيه-هو-dipo-code-وليه-تحتاجه) · [الترقيات والمميزات](#-المميزات-والترقيات-الهندسية-بإيد-mohamed-dipo) · [التسطيب والتشغيل](#-التسطيب-والتشغيل-خطوة-بخطوة) · [الأوامر والـ Agents](#-مرجع-الأوامر-والأدوات-المدعومة) · [لوحة التحكم](#-لوحة-تحكم-الأدمن-dipo-proxy-control) · [المزودين (61+)](#-المزودين-المدعومين-61-مزود-جاهز) · [للمطورين والاختبارات](#-دليل-المطورين-والاختبارات)

</div>

---

## 🤔 إيه هو Dipo Code؟ وليه تحتاجه؟

زهقت من إنك كل ما تبدأ جلسة جديدة في **Claude Code** تضطر تحكي له قصة حياتك من الأول: *"إحنا شغالين بايثون، استخدم pytest، ما تعملش كذا"*؟
أو نفسك تشغل **Claude Code** و **Codex** و **OpenCode** و **Cline** و **VS Code Chat** على **NVIDIA NIM** أو **OpenRouter** أو **Groq** أو اشتراك **ChatGPT / GitHub Copilot** أو حتى موديلاتك المحلية على **Ollama / LM Studio / llama.cpp** من غير ما الكود يهنج أو الـ Tool Calls تبوظ؟

**Dipo Code** (`dipo-claude-code`) هو الحل الشامل اللي بيقعد على جهازك محلياً (`http://127.0.0.1:8082`) كـ **AI Coding Proxy & Memory Engine**، وبيترجم لحظياً بين **4 بروتوكولات عالمية**:

- **Anthropic Messages API:** `/v1/messages` و `/v1/messages/count_tokens`
- **OpenAI Chat Completions API:** `/v1/chat/completions`
- **OpenAI Responses API:** `/v1/responses`
- **Google Gemini API:** `/v1beta/models/...` و `/v1/models/...` (`:generateContent` و `:streamGenerateContent`)
- **زائد:** `/v1/models`، `/muse-code/models`، `/health`، وسيرفر **MCP مدمج للذاكرة** على `/mcp/memory`!

<div align="center">
  <img src="assets/how-it-works.svg" alt="كيف يعمل Dipo Code" width="100%" />
</div>

---

## 🚀 المميزات والترقيات الهندسية بإيد Mohamed Dipo

المشروع مش مجرد بروكسي عادي بياخد طلب ويبعته؛ ده محرك برمجة متكامل متهندس عشان يتفوق على Claude Code نفسه في الواقع:

### 🔥 جديد في إصدار v3.0.0 (الترقية الكبرى)
- **📊 لوحة التحليلات والتكلفة والفاحص المباشر (`/admin/analytics` — Live X-Ray Inspector):** قاعدة بيانات SQLite WAL (`~/.fcc/telemetry.db`) بتسجل كل طلب (التوكنز، نسبة ضرب الكاش `Cache Hit %`، الفلوس اللي وفرتها `$`، التوكنز المقلمة، سرعة كل مزود `Avg/P95 ms`، وتفصيل المزودين والموديلات) مع **Budget Guard** (`DAILY_BUDGET_USD` / `MONTHLY_BUDGET_USD` / `BUDGET_FALLBACK_MODEL`) يحولك لموديل مجاني تلقائياً لو وصلت لحد الميزانية!
- **🔄 تدوير المفاتيح تلقائياً + التوجيه الذكي (`Auto Key Rotation` & `Smart Complexity Router`):** ضيف أكتر من مفتاح لأي مزود والأداة تلف عليهم Round-Robin وتضيف باقي المفاتيح كـ Fallbacks فورية لو مفتاح أخد `429` (`AUTO_KEY_ROTATION_ENABLED=true`) — ومعاه مصنّف تعقيد ذكي (`SMART_ROUTING_ENABLED=true`) يبعت الطلبات الخفيفة لـ `SMART_FAST_MODEL` والطلبات المعقدة لـ `SMART_REASONING_MODEL`.
- **✂️ منظّف السياق الآمن للكاش (`Smart Context Hygiene`):** بيقلم مخرجات الأدوات القديمة الضخمة (`tool_result`) ويمنع تكرار قراءة نفس الملفات في الجولات القديمة مع الحفاظ على الـ System Prompt وآخر جولات سليمة 100% عشان الـ Prompt Cache ما يتكسرش (`CONTEXT_HYGIENE_ENABLED=true`).
- **🗺️ سيرفر MCP مدمج لفهم الكود (`/mcp/codebase` — `dipo-codebase`):** بيتوصل أوتوماتيك في `~/.claude.json` مع `dipo-claude` وبيقدم للموديل: خريطة AST للمشروع (`codebase_repo_map`)، بحث الدوال والكلاسات (`codebase_find_symbol`)، بحث سريع في الكود (`codebase_search`)، وملخص الملف (`codebase_file_outline`) + أمر `/map`.
- **⏪ نقاط حفظ Git تلقائية وزر تراجع (`Git Shadow Checkpoints`):** لقطات خفيفة تحت `refs/dipo-checkpoints/` من غير ما تلمس الـ Git Commits بتاعتك، متاحة عبر `/mcp/codebase` و `/admin/api/checkpoints` وأوامر `/checkpoint` و `/undo` (ومع كل Rollback بياخد لقطة أمان قبلها عشان التراجع نفسه قابل للتراجع!).
- **🧠 بحث ذاكرة هجين + تصدير واستيراد (`Hybrid Semantic Memory`):** يدمج SQLite FTS5 مع تشابه Trigram Cosine وتطبيع الحروف العربية (`أ/إ/آ`، `ة/ه`، `ى/ي`) + تصدير واستيراد الذاكرة عبر `/admin/api/memories/export` و `/admin/api/memories/import`.

### 🧠 1. ذاكرة دائمة ما بتنساش (`~/.fcc/memory.db`)
مفيش "معلش نسيت اللي قولتهولي الجلسة اللي فاتت" تاني!
- **قاعدة بيانات SQLite WAL + Unicode FTS5:** بتخزن ذكرياتك محلياً مع بحث سريع جداً بالـ `bm25` بيدعم **العربي والإنجليزي** 🇪🇬🇬🇧، ومعاها منع تكرار بالـ Fingerprint وتطبيع ذكي لمسار المشروع (بيكتشف الـ Git Root لوحده!).
- **3 مستويات للذاكرة:**
  - `global`: تفضيلاتك وقواعدك العامة في كل المشاريع.
  - `project`: قرارات معمارية وتفاصيل تخص الريبو الحالي بس.
  - `session`: ملخصات الجلسات الأخيرة.
- **حقن ذكي ما بيكسرش الكاش (`Cache-Stable <long_term_memory>`):** أول ما تبدأ الجلسة، الـ `ModelRouter` بيجيب أهم الذكريات ويحقنها في الـ prefix الثابت بتاع الـ `system` prompt ويثبتها طول الجلسة عبر `SessionMemoryCache` عشان الكاش (`KV / Prompt Cache`) يفضل شغال بأعلى كفاءة — وشغال كمان مع الـ Native Anthropic Passthrough!
- **تقطير أوتوماتيك في الخلفية (`Zero-Latency Background Distillation`):** بيقرأ كلامك وأحداث `/compact` في الخلفية ويطلع منها التفضيلات والقرارات المهمة من غير ما يأخر الرد عليك مللي ثانية واحد!
- **سيرفر MCP مدمج (`/mcp/memory`) + أوامر شات جاهزة:** أول ما تشغل `dipo-claude`، بيوصل سيرفر `dipo-memory` أوتوماتيك جوا `~/.claude.json` (بـ 4 أدوات: `memory_search`، `memory_save`، `memory_update`، `memory_forget`)، وبيجهزلك أوامر `/remember` و `/memories` و `/forget` في `~/.claude/commands/` (من غير ما يلمس أي ملف إنت كاتبه بإيدك!).

### ⚡ 2. كاش عالمي وتوفير التوكنز (`Universal Prompt Caching`)
- **الحفاظ على الـ 4 Breakpoints بتوع الكاش:** لما `preserve_cache_control=True` (شغال افتراضياً مع **OpenRouter**، **Alibaba Cloud**، **QwenCloud**، **QwenCloud Coding**، و **Amazon Bedrock**)، بيحافظ على مصفوفات الـ `system` و `tools` و `messages` والـ top-level `cache_control: {"type": "ephemeral"}` زي ما هي وبيرجع `cache_read_input_tokens` في الـ SSE!
- **تثبيت الجلسة (`prompt_cache_key`):** بيلقط الهيدرز بتاعة الجلسة (`claude-session-id`، `x-claude-code-session-id`، `x-opencode-session`) ويبعت `prompt_cache_key` لـ **OpenAI API** و **Azure OpenAI** و **OpenRouter**، وكمان بيحسب Session ID ثابت لـ **OpenAI Codex** عبر الجولات عشان الكاش يضرب في المليان.

### 🛠️ 3. تدليع وترويق الموديلات المحلية (`Local LLM Optimization`)
لو مشغل موديلات على كارت الشاشة عندك عبر **Ollama** أو **LM Studio** أو **llama.cpp**، الجزء ده معمول مخصوص عشانك:
- **Ollama (`http://localhost:11434`):** بيسأل `/api/show` مرة واحدة (ويعمله كاش) عشان يعرف أقصى مساحة للموديل، ويحقن `options.num_ctx` بأمان (افتراضي `32768` أو حسب `OLLAMA_NUM_CTX`) ومعاه `keep_alive` (افتراضي `"30m"` أو حسب `OLLAMA_KEEP_ALIVE`) عشان الموديل ما يخرجش من الرامات كل شوية!
- **llama.cpp (`http://localhost:8080/v1`):** بيسأل `/props` ويفعل `cache_prompt: true` ويثبت `id_slot` لكل جلسة عشان الـ prompt processing يطير!
- **LM Studio (`http://localhost:1234/v1`):** بيسأل `/api/v0/models` ويطابق الـ `loaded_context_length` بتاع الموديل المطلوب بالظبط!
- **ضغط ذكي لوصف الأدوات (`Tiered Tool Description Compaction`):** بيشيل أمثلة `<example>` الرغاية من أدوات Claude Code ويوفر آلاف التوكنز، بس في نفس الوقت **بيحافظ على القواعد الحرجة** (زي شروط `Edit` بتاعة `old_string` وقواعد `Bash`) وبيسيب الـ JSON Schemas سليمة 100%.
- **إصلاح شامل للـ Tool Calls (`repair_tool_arguments` + `TextToolCallExtractor`):** الموديل بعت JSON جوا ```` ```json ````؟ حط فاصلة زيادة في الآخر؟ كتب JSON5 بـ single quotes؟ نسي يهرب سطر جديد؟ بعت `"true"` أو `"42"` كنص بدل boolean/int؟ أو حتى طبع الـ tool call جوا الكلام بصيغة `<tool_call>...</tool_call>` أو `[TOOL_CALLS]...`؟ Dipo Code بيصلح ده كله أوتوماتيك عبر Messages و Chat و Responses و Gemini!
- **بارسر التفكير الذكي (`ThinkTagParser`):** بيفصل `<think>` و `<thinking>` و `<thought>` حتى لو اتقسمت على أكتر من chunk في الـ streaming، ومش بيلمس أي كود جوا code fences (```` ``` ````)، وبيتقفل لوحده مع الموديلات اللي ما بتدعمش التفكير.
- **ضبط مساحة الـ Auto-Compact والتوكنز:** بيحسب `CLAUDE_CODE_AUTO_COMPACT_WINDOW` ديناميكياً (80% من مساحة الموديل بحد أقصى `190,000`) وبيعمل scaling لقراءة التوكنز في `/v1/messages/count_tokens` للموديلات الأصغر من 190k عشان Claude Code يعرف إمتى ينضف الذاكرة في الوقت الصح!

### 🔀 4. توجيه ذكي لكل Tier وخطط بديلة (`Per-Tier Routing & Reliability`)
- تقدر تعين موديل ومزود مختلف تماماً لكل مستوى من مستويات Claude: الأساسي (`MODEL`)، `MODEL_FABLE`، `MODEL_OPUS`، `MODEL_SONNET`، و `MODEL_HAIKU`!
- **سلاسل Fallbacks ذكية:** رتب أكتر من موديل احتياطي (`MODEL_FALLBACKS` أو لكل Tier لوحده)، والـ `CandidateHealthRegistry` هيعمل cooldown أوتوماتيك لأي موديل يرجع `429` أو يكرر `5xx` وينط على البديل فوراً!
- **استقرار وثبات على مستوى السيرفر:**
  - حماية من الـ Thundering Herd وقت تعافي المزود (`ProviderAdmissionController`: بيبعت probe واحد بس بدل ما يغرق السيرفر).
  - حجر صحي تلقائي (`Auth Quarantine`) لو المفتاح رجع `401`/`403`.
  - ذاكرة تكيف للمزودين (`ProviderAdaptationCache`) بتحتفظ بحدود الـ output وقدرات الموديل حتى بعد Reload الإعدادات.
  - تطبيع تلقائي لرسائل `role: "system"` اللي بتيجي وسط المحادثة في إصدارات Claude Code الحديثة (v2.1.318+) ودعم إرسال ملفات الـ PDF (`document` blocks).

### 📱 5. برمجة عن بُعد عبر Telegram & Discord + Voice Notes
- كلم Claude Code من موبايلك على **تيليجرام** أو **ديسكورد** وإنت في المواصلات أو ع القهوة ☕!
- **تفريغ رسائل صوتية (Voice Notes):** ابعت فويس بالعربي أو بالإنجليزي — الـ Whisper المحلي بقى بيلقط اللغة أوتوماتيك (CPU أو CUDA)، أو استخدم **NVIDIA NIM Whisper** السحابي مجاناً من غير تحميل أي نماذج! وكمان بيتأكد من حجم الملف (بحد أقصى 25MB) قبل ما يحمله.
- أوامر سريعة جوا البوت: `/stop` (تقدر ترد بـ `/stop` على رسالة واحدة عشان توقفها هي بس)، `/stats`، `/clear`، وأوامر الذاكرة `/remember` و `/memories` و `/forget`.

### 🔒 6. أمان متكامل (`Security Hardening`)
- لوحة التحكم مقفولة على جهازك فقط (**Loopback-only**) ومحمية بـ **CSRF Token** (مع تجديد تلقائي) و Security Headers.
- لو غيرت `HOST` لعنوان غير محلي (زي `0.0.0.0`)، السيرفر بيفعل توثيق البروكسي `PROXY_AUTH_ENABLED=True` إجباري عشان محدش غريب يستغل البروكسي.
- حماية ضد ثغرات **SSRF** على فحص المزودين المحليين وأداة `web_fetch`.
- حد أقصى لحجم الـ Request Body (`MAX_REQUEST_BODY_BYTES` افتراضي 25MB، بيرجع `413`).
- صلاحيات ملفات محمية (`0o700` للمجلد و `0o600` لقواعد البيانات والمفاتيح على Unix) وإخفاء البيانات الحساسة من اللوجات افتراضياً.

---

## 🛠️ التسطيب والتشغيل خطوة بخطوة

الموضوع بسيط جداً ومش هياخد منك دقيقتين!

### 📋 المتطلبات قبل ما تبدأ
1. **Python 3.12 أو أحدث** (ممتاز على 3.12 و 3.13 و 3.14).
2. **Git**.
3. **مدير الحزم `uv`** (بنرشحه جداً لأنه صاروخ) أو `pip` العادي.
4. لو ناوي تستخدم **Claude Code CLI**، اتأكد إنه متسطب عندك (محتاج Node.js):
   ```bash
   npm install -g @anthropic-ai/claude-code
   ```

---

### 📦 الخطوة الأولى: حمل المشروع وسطّبه

#### الطريقة الأولى: باستخدام `uv` (الأسرع والأسهل ⚡)
```bash
git clone https://github.com/mohameddipo/dipo-claude-code.git
cd dipo-claude-code
uv sync
```

#### الطريقة الثانية: باستخدام `pip` و `venv`
```bash
git clone https://github.com/mohameddipo/dipo-claude-code.git
cd dipo-claude-code
python -m venv .venv
```

فعّل البيئة الافتراضية:
- **على Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **على macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

وبعدين سطّب الحزمة:
```bash
pip install -e . --no-build-isolation
```

> [!TIP]
> **عاوز تفريغ Voice Notes محلي بـ Whisper على CPU/CUDA؟**
> ضيف الـ extra بتاعة الصوت:
> - مع `uv`: `uv sync --extra voice_local`
> - مع `pip`: `pip install -e ".[voice_local]" --no-build-isolation`
> *(لو هتستخدم `nvidia_nim` للـ Voice، ما تسطبش حاجة إضافية — شغال من التسطيب الأساسي!)*

---

### 🚀 الخطوة التانية: شغّل البروكسي ولوحة التحكم

اكتب الأمر ده في التيرمينال:
```bash
dipo-code
```
*(أو لو مش مفعل الـ venv وشغال بـ uv: `uv run dipo-code`)*

هيطلعلك بانر شيك في التيرمينال، وهيشغل البروكسي على `http://127.0.0.1:8082` ويفتحلك **لوحة التحكم** في المتصفح لوحده:
- **لوحة التحكم الرئيسية:** `http://127.0.0.1:8082/admin`
- **إدارة الذاكرة:** `http://127.0.0.1:8082/admin/memory`

---

### ⚙️ الخطوة التالتة: اختار المزود والموديل بتاعك

1. افتح تبويب **Providers** من لوحة التحكم، وحط الـ API Key للمزود اللي عاوزه (زي `NVIDIA NIM` أو `OpenRouter` أو `Groq` أو `DeepSeek` أو `Gemini`) — أو اعمل **Connect** لحساب **ChatGPT / GitHub Copilot** — أو شغل **Ollama / LM Studio / llama.cpp** على جهازك!
2. روح على تبويب **Model Config**، اختار الموديل الأساسي `MODEL` (وتقدر تظبط موديلات مختلفة لـ `Fable` و `Opus` و `Sonnet` و `Haiku` ومعاهم `Fallbacks`) ودوس **Apply**!

*(كل الإعدادات بتتحفظ في `~/.fcc/.env` ومحمية على جهازك).*

---

### 💻 الخطوة الرابعة: اطلق Claude Code (أو أي أداة تانية)!

افتح تيرمينال جديد واكتب:
```bash
dipo-claude
```

الأمر ده بيعمل السحر كله في ثانية:
1. بيتأكد إن سيرفر `dipo-code` شغال (ولو مش شغال بيشغله).
2. بيربط سيرفر الذاكرة `dipo-memory` في `~/.claude.json` تلقائياً.
3. بيضيف أوامر `/remember` و `/memories` و `/forget` جوا `~/.claude/commands/`.
4. بيفتح **Claude Code** وهو متوصل مباشرة ببروكسي Dipo Code!

*(عاوز تحدث Claude Code CLI لآخر نسخة وتتأكد إن كل التوصيلات سليمة؟ شغل: `dipo-claude --update-cli`)*

---

## 🎮 مرجع الأوامر والأدوات المدعومة

### الأوامر الأساسية (`Dipo Code CLI`)
| الأمر | بيعمل إيه؟ |
| :--- | :--- |
| `dipo-code` *(أو `dipo-server` / `fcc-server`)* | بيشغل سيرفر البروكسي المحلي على المنفذ `8082` ويفتح لوحة التحكم `/admin`. |
| `dipo-claude` *(أو `fcc-claude`)* | بيشغل **Claude Code** متوصل بالبروكسي والذاكرة الدائمة و MCP. *(يدعم `--update-cli` و `--dipo-help`)* |
| `dipo-doctor` *(أو `fcc-doctor`)* | بيطلع تقرير تشخيصي JSON آمن (وينسخه للـ Clipboard) عشان لو واجهتك أي مشكلة. *(مرر `--disconnect-integrations` لفصل إضافات المحررات)* |
| `dipo-desktop` *(أو `fcc-desktop`)* | بيشغل أيقونة التحكم في الـ System Tray / Menu Bar (على Windows و macOS). |

### مشغّلات باقي أدوات البرمجة بالذكاء الاصطناعي (`Launchers`)
تقدر تشغل أي أداة من دول وهي متوصلة ببروكسي Dipo Code فوراً (بشرط تكون الأداة نفسها متسطبة على جهازك):

| الأمر | الأداة | البروتوكول المستخدم |
| :--- | :--- | :--- |
| `fcc-codex` | **Codex CLI** | OpenAI Responses API |
| `fcc-opencode` | **OpenCode CLI** (v2+) | OpenAI Responses API |
| `fcc-cline` | **Cline CLI** (v3.0.55+) | OpenAI Responses API |
| `fcc-aider` | **Aider** | Anthropic Messages API |
| `fcc-pi` | **Pi** (v0.80.4+) | Bundled FCC Extension |
| `fcc-hermes` | **Hermes Agent** (v0.20.4+) | OpenAI Responses API |
| `fcc-dsh` | **DeepSeek Harness** (v0.2.0-rc.2+) | OpenAI Responses API |
| `fcc-grok` | **Grok Build** (v1.0.5+) | OpenAI Responses API |
| `fcc-muse` | **Muse Code** (v0.2.1+) | OpenAI Responses API |
| `fcc-agy` | **Antigravity CLI** (v1.5.9+) | Gemini / Responses API |

---

## 💬 أوامر الذاكرة الدائمة جوا الشات

تقدر تستخدم الأوامر دي مباشرة جوا **Claude Code CLI** أو **Claude Desktop** أو بوتات **Telegram / Discord**:

- **احفظ معلومة جديدة في الذاكرة (`/remember`):**
  ```text
  /remember دايما استخدم pytest و ruff و frozen dataclasses مع slots=True.
  /remember --global خليك مختصر في الإجابات وحط روابط الملفات.
  /remember --project إحنا بنستخدم SQLite WAL + FTS5 في src/free_claude_code/memory/.
  /remember --session خلصنا تعديل طبقة الكاش والنهارده هنكمل الاختبارات.
  ```
- **اعرض أو ابحث في الذاكرة (`/memories`):**
  ```text
  /memories
  /memories sqlite
  /memories كاش
  ```
- **امسح حاجة من الذاكرة (`/forget`):**
  ```text
  /forget sqlite
  /forget --global keyword
  /forget mem_a1b2c3d4e5f6
  /forget --all
  ```

---

## 🎛️ لوحة تحكم الأدمن (`Dipo Proxy Control`)

لما تفتح `http://127.0.0.1:8082/admin`، هتلاقي 6 تبويبات رايقة تتحكم بيهم في كل حاجة:

1. **Providers:** بحث وفلترة بين **61 مزود**، إضافة أكتر من API Key للمزود الواحد، تجربة الاتصال الفوري، ربط حسابات OAuth (**ChatGPT** و **GitHub Copilot**)، فحص المزودين المحليين، وإضافة **Custom Providers** خاصة بيك!
2. **Model Config:** اختيار الموديل الأساسي، توزيع الـ Tiers (`Fable`, `Opus`, `Sonnet`, `Haiku`)، ترتيب الـ Fallbacks، التحكم في مستوى التفكير (`REASONING_POLICY` لكل Tier)، وتفعيل/إيقاف أدوات الويب المحلية (`web_search` و `web_fetch`).
3. **Messaging:** توصيل بوت **Telegram** أو **Discord** والتحكم في تفريغ الفويس نوتس (`cpu` / `cuda` / `nvidia_nim`).
4. **Integrations:** ربط بضغطة زر مع أشهر المحررات والبرامج:
   - **VS Code Chat**
   - **Claude Code in VS Code**
   - **Claude Code onboarding**
   - **Codex in VS Code and App**
   - **Claude Code in JetBrains ACP**
   - **Claude Code in App** *(Claude Desktop)*
   - **DeepSeek Harness Desktop**
5. **Code sessions:** جلسات برمجة كاملة تفاعلية جوا المتصفح مباشرة!
6. **Memory (`/admin/memory`):** بحث بالـ Unicode FTS5 (عربي/إنجليزي)، فلترة بالنوع (`Global` / `Project` / `Session`)، إضافة، تعديل، أو مسح أي ذكرى بضغطة زر.

<details>
<summary>📸 <b>شوف صور من لوحة التحكم وجلسات المتصفح</b></summary>
<br />
<p align="center">
  <img src="assets/admin-page.png" alt="لوحة تحكم Dipo Code" width="90%" />
</p>
<p align="center">
  <img src="assets/admin-messaging.png" alt="إعدادات البوتات والفويس نوتس" width="90%" />
</p>
<p align="center">
  <img src="assets/browser-code-session.png" alt="جلسات البرمجة من المتصفح" width="90%" />
</p>
</details>

---

## 🌐 المزودين المدعومين (61 مزود جاهز!)

Dipo Code جاي مجهز بـ **61 مزود** في الكتالوج الرسمي (`PROVIDER_CATALOG`) غير إنك تقدر تضيف أي Custom Provider:

<details>
<summary>📋 <b>اضغط هنا عشان تشوف القائمة الكاملة للـ 61 مزود + البريفكس بتاع كل واحد</b></summary>

### 🔐 حسابات باشتراك (OAuth Connected Accounts)
- **OpenAI / ChatGPT** (`openai/`)
- **GitHub Copilot** (`github_copilot/`)

### 🖥️ محركات محلية (Local LLM Engines)
- **Ollama** (`ollama/`) — `http://localhost:11434`
- **LM Studio** (`lmstudio/`) — `http://localhost:1234/v1`
- **LLaMA.cpp** (`llamacpp/`) — `http://localhost:8080/v1`

### ☁️ مزودي السحابة والبوابات (Cloud APIs & Gateways — 56 مزود)
| المزود | Prefix | متغير المفتاح (Env) |
| :--- | :--- | :--- |
| **NVIDIA NIM** | `nvidia_nim/` | `NVIDIA_NIM_API_KEY` |
| **OpenRouter** | `open_router/` | `OPENROUTER_API_KEY` |
| **Groq** | `groq/` | `GROQ_API_KEY` |
| **Anthropic** | `anthropic/` | `ANTHROPIC_API_KEY` |
| **OpenAI API** | `openai_api/` | `OPENAI_API_KEY` |
| **Azure OpenAI** | `azure_openai/` | `AZURE_OPENAI_API_KEY` + `AZURE_OPENAI_BASE_URL` |
| **Google Gemini (AI Studio)** | `gemini/` | `GEMINI_API_KEY` |
| **Google Vertex AI** | `vertex/` | `VERTEX_PROJECT_ID` (+ ADC) |
| **Amazon Bedrock** | `bedrock/` | `AWS_BEARER_TOKEN_BEDROCK` |
| **DeepSeek** | `deepseek/` | `DEEPSEEK_API_KEY` |
| **xAI (Grok)** | `xai/` | `XAI_API_KEY` |
| **Mistral** | `mistral/` | `MISTRAL_API_KEY` |
| **Mistral Codestral** | `mistral_codestral/` | `CODESTRAL_API_KEY` |
| **Alibaba Cloud** | `alibaba_cloud/` | `ALIBABA_CLOUD_API_KEY` |
| **QwenCloud Token Plan** | `qwencloud/` | `QWENCLOUD_API_KEY` |
| **QwenCloud Coding Plan** | `qwencloud_coding/` | `QWENCLOUD_CODING_API_KEY` |
| **Kimi (Moonshot)** | `kimi/` | `KIMI_API_KEY` |
| **Kimi Code** | `kimi_code/` | `KIMI_CODE_API_KEY` |
| **MiniMax** | `minimax/` | `MINIMAX_API_KEY` |
| **Z.ai Coding Plan / API** | `zai/` · `zai_api/` | `ZAI_API_KEY` |
| **Cerebras** | `cerebras/` | `CEREBRAS_API_KEY` |
| **SambaNova** | `sambanova/` | `SAMBANOVA_API_KEY` |
| **Together AI** | `together/` | `TOGETHER_API_KEY` |
| **Fireworks** | `fireworks/` | `FIREWORKS_API_KEY` |
| **DeepInfra** | `deepinfra/` | `DEEPINFRA_API_KEY` |
| **SiliconFlow** | `siliconflow/` | `SILICONFLOW_API_KEY` |
| **Nebius Token Factory** | `nebius/` | `NEBIUS_API_KEY` |
| **Novita AI** | `novita/` | `NOVITA_API_KEY` |
| **Hugging Face** | `huggingface/` | `HUGGINGFACE_API_KEY` |
| **Cohere** | `cohere/` | `COHERE_API_KEY` |
| **Cloudflare Workers AI** | `cloudflare/` | `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` |
| **Vercel AI Gateway** | `vercel/` | `AI_GATEWAY_API_KEY` |
| **OpenCode Zen / Go** | `opencode_zen/` · `opencode_go/` | `OPENCODE_API_KEY` |
| **ClinePass** | `cline_pass/` | `CLINE_API_KEY` |
| **Kilo.ai** | `kilo/` | `KILO_API_KEY` |
| **Wafer** | `wafer/` | `WAFER_API_KEY` |
| **Chutes** | `chutes/` | `CHUTES_API_KEY` |
| **Featherless AI** | `featherless/` | `FEATHERLESS_API_KEY` |
| **Scaleway** | `scaleway/` | `SCW_SECRET_KEY` |
| **W&B Inference** | `wandb/` | `WANDB_API_KEY` |
| **Ollama Cloud** | `ollama_cloud/` | `OLLAMA_API_KEY` |
| **Agnes AI** | `agnes/` | `AGNES_API_KEY` |
| **ZenMux** | `zenmux/` | `ZENMUX_API_KEY` |
| **TokenRouter** | `tokenrouter/` | `TOKENROUTER_API_KEY` |
| **NaraRoute** | `nararoute/` | `NARAROUTE_API_KEY` |
| **Poolside AI** | `poolside/` | `POOLSIDE_API_KEY` |
| **LLM7.io** | `llm7/` | `LLM7_API_KEY` |
| **Lightning AI** | `lightning/` | `LIGHTNING_API_KEY` |
| **Experiential Labs** | `experiential/` | `EXPLABS_API_KEY` |
| **Cheaper Inference** | `cheaperinference/` | `CHEAPER_INFERENCE_API_KEY` |
| **OrcaRouter** | `orcarouter/` | `ORCAROUTER_API_KEY` |
| **Atlas Cloud** | `atlascloud/` | `ATLASCLOUD_API_KEY` |
| **xKiro** | `xkiro/` | `XKIRO_API_KEY` |
| **Opper** | `opper/` | `OPPER_API_KEY` |

</details>

---

## 📁 أهم ملفات الإعدادات والمتغيرات (`~/.fcc/`)

| المسار | وظيفته |
| :--- | :--- |
| `~/.fcc/.env` | ملف الإعدادات المُدار (المفاتيح، الموديلات، البوتات، إلخ). |
| `~/.fcc/memory.db` | قاعدة بيانات الذاكرة الدائمة (SQLite WAL + FTS5). |
| `~/.fcc/fcc.db` | قاعدة بيانات الجلسات والمراسلة. |
| `~/.fcc/logs/server.log` | سجل تشغيل السيرفر وتشخيص الأعطال. |

<details>
<summary>🔧 <b>أهم متغيرات البيئة لو حابب تعدل <code>~/.fcc/.env</code> بإيدك</b></summary>

| المتغير | القيمة الافتراضية | الوصف |
| :--- | :--- | :--- |
| `HOST` / `PORT` | `127.0.0.1` / `8082` | عنوان وبورت البروكسي (لو `HOST` مش loopback بيتفعل `PROXY_AUTH_ENABLED=True` تلقائي). |
| `MODEL` | `nvidia_nim/nvidia/nemotron-3-ultra-550b-a55b` | الموديل الافتراضي بصيغة `provider_id/model_name`. |
| `MODEL_OPUS` / `MODEL_SONNET` / `MODEL_HAIKU` / `MODEL_FABLE` | غير محدد | توجيه كل مستوى من موديلات Claude لمزود وموديل مختلف. |
| `MODEL_FALLBACKS` *(ولكل Tier)* | غير محدد | موديلات احتياطية مرتبة مفصولة بفواصل عند تعطل الأساسي. |
| `MEMORY_MAX_TOKENS` | `1200` | أقصى ميزانية توكنز لحقن `<long_term_memory>` (من `128` لـ `16000`). |
| `MEMORY_LLM_DISTILLATION_ENABLED` | `true` | تفعيل التقطير الذكي للذاكرة في الخلفية. |
| `OLLAMA_NUM_CTX` / `OLLAMA_KEEP_ALIVE` | `32768` (تلقائي) / `30m` | مساحة السياق ومدة بقاء الموديل في ذاكرة Ollama. |
| `MAX_REQUEST_BODY_BYTES` | `26214400` (25MB) | الحد الأقصى لحجم جسم الطلب الوارد للبروكسي. |
| `ENABLE_WEB_SERVER_TOOLS` | `true` | تشغيل أدوات الويب المحلية (`web_search` و `web_fetch`). |
| `REASONING_POLICY` | `client` | سياسة التفكير العامة (ويمكن تخصيصها لكل Tier). |
| `MESSAGING_PLATFORM` | `discord` | اختيار منصة البوت (`telegram` \| `discord` \| `none`). |
| `VOICE_NOTE_ENABLED` / `WHISPER_DEVICE` / `WHISPER_MODEL` | `true` / `cpu` / `base` | إعدادات تفريغ الفويس نوتس (`cpu` \| `cuda` \| `nvidia_nim`). |

</details>

---

## 👨‍💻 دليل المطورين والاختبارات

لو ناوي تطور في المشروع أو تساهم بكود جديد، يا مرحب بيك!

### 1. تسطيب أدوات التطوير (`dev`)
```bash
uv sync --group dev
```

### 2. هيكل الكود (`src/free_claude_code/`)
- `api/` — راوتات FastAPI، لوحة الأدمن (`admin_routes.py` و `admin_static/`)، وسيرفر MCP (`/mcp/memory`).
- `application/` — توجيه الموديلات (`routing.py`)، التنفيذ (`execution.py`)، الـ Fallbacks، و Code Sessions.
- `core/` — تحويل البروتوكولات (`anthropic/`, `chat_completions/`, `openai_responses/`, `gemini/`)، إصلاح الـ Tool Calls، والـ `ThinkTagParser`.
- `memory/` — مخزن SQLite FTS5 (`store.py`)، الحقن (`injection.py`)، التقطير (`distiller.py`)، وأوامر الشات (`commands.py`).
- `providers/` — محولات الـ 61 مزود، التحكم في الكفاءة والاعتمادية (`admission.py`, `adaptation_cache.py`, `openai_chat/local_behaviors.py`).
- `harnesses/` & `cli/` — أوامر الـ CLI ومشغلات الـ Agents وربط المحررات وأيقونة الديسكتوب.
- `messaging/` — بوتات Telegram و Discord وتفريغ الصوت (`transcription.py`, `voice_flow.py`).

### 3. تشغيل الاختبارات وفحص الجودة
لتشغيل اختبارات الوحدة الأساسية بسرعة:
```bash
pytest -o addopts="" tests/memory/test_memory_layer.py tests/providers/test_converter.py tests/core/test_chat_tool_buffer.py tests/test_claude_code_parity.py tests/test_sprint1_reliability_and_local_llms.py -v
```

لتشغيل فحص الجودة والاختبارات الكاملة زي الـ CI:
- **على Windows (PowerShell):**
  ```powershell
  .\scripts\ci.ps1
  ```
- **على macOS / Linux:**
  ```bash
  ./scripts/ci.sh
  ```
- أو الأوامر الفردية:
  ```bash
  uv run ruff format --check
  uv run ruff check
  uv run ty check
  uv run pytest -v --tb=short
  ```

*(قبل ما تفتح Pull Request، اقرأ [CONTRIBUTING.md](CONTRIBUTING.md) عشان تلتزم بمعايير المشروع و Python 3.14).*

---

## 📜 الترخيص والاعتماد

المشروع مرخص تحت رخصة **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)**.
تم تطويره وتخصيصه وصيانته بواسطة **Mohamed Dipo** — [`https://github.com/mohameddipo/dipo-claude-code`](https://github.com/mohameddipo/dipo-claude-code).

لو المشروع عجبك وفرق معاك في شغلك، متنساش الـ ⭐ **Star** على الريبو!

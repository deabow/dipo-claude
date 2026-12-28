<div align="center">

# ⚡ Dipo Code (`dipo-claude-code`) — v3.0.0

**محرك البرمجة بالذكاء الاصطناعي المتكامل لتشغيل Claude Code وأقوى أدوات البرمجة على 61+ مزوداً — بتدوير مفاتيح تلقائي، توجيه ذكي حسب الصعوبة، منظّف سياق، لوحة تحليلات X-Ray، سيرفر MCP لفهم الكود، نقاط حفظ Git، وذاكرة هجينة ما بتنساش!**

*تطوير وتعديل وهندسة: **Mohamed Dipo** 🚀*

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-0891b2.svg?style=for-the-badge)](https://github.com/deabow/dipo-claude/blob/main/LICENSE)
[![Version: 3.0.0](https://img.shields.io/badge/Version-3.0.0-f59e0b.svg?style=for-the-badge)](https://github.com/deabow/dipo-claude)
[![Python >=3.12](https://img.shields.io/badge/python-%3E%3D3.12-06b6d4.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Kali Linux Ready](https://img.shields.io/badge/Kali_Linux-Ready-557C94.svg?style=for-the-badge&logo=kalilinux&logoColor=white)](#-4-دليل-التسطيب-الكامل-على-kali-linux-)
[![Testing: Pytest](https://img.shields.io/badge/Testing-Pytest-10b981.svg?style=for-the-badge)](https://github.com/pytest-dev/pytest)
[![Formatter: Ruff](https://img.shields.io/badge/Formatter-ruff-0284c7.svg?style=for-the-badge)](https://github.com/astral-sh/ruff)

[نظرة عامة](#-إيه-هو-dipo-code-وليه-تحتاجه) · [كل مميزات v3.0](#-الشرح-التفصيلي-لكل-مميزات-dipo-code-v300) · [التسطيب على Windows/macOS/Linux](#-دليل-التنزيل-والتسطيب-على-أي-كمبيوتر) · [تسطيب Kali Linux](#-4-دليل-التسطيب-الكامل-على-kali-linux-) · [التشغيل والاستخدام](#-التشغيل-الأول-والاستخدام-اليومي) · [لوحة التحكم والـ APIs](#-لوحة-التحكم-والـ-endpoints-المدمجة) · [المتغيرات (.env)](#-مرجع-متغيرات-البيئة-الكامل-fccenv) · [حل المشاكل](#-حل-أشهر-المشاكل-troubleshooting)

</div>

---

## 🤔 إيه هو Dipo Code؟ وليه تحتاجه؟

لو شغال بـ **Claude Code** أو **Codex** أو **OpenCode** أو **Cline** أو **Aider** أو **VS Code Chat**، فأنت أكيد قابلت المشاكل دي:
- كل جلسة جديدة بتضطر تعيد شرح قواعد مشروعك من الأول.
- الـ Rate Limit (`429`) بتاع المزودين المجانيين أو السحابيين بيوقف شغلك فجأة.
- مخرجات أدوات `Bash` و `Read` القديمة بتضخّم المحادثة وتحرق توكنز على الفاضي.
- مفيش رؤية واضحة أنت صرفت كام دولار، الكاش وفّرلك كام %، أو أي طلب اتأخر وليه.
- نفسك تشغّل Claude Code على **NVIDIA NIM** أو **OpenRouter** أو **Groq** أو **DeepSeek** أو **Gemini** أو اشتراك **ChatGPT / GitHub Copilot** أو موديلاتك المحلية على **Ollama / LM Studio / llama.cpp** من غير ما الـ Tool Calls تتكسر!

**Dipo Code v3.0.0** بيقعد على جهازك محلياً على `http://127.0.0.1:8082` كـ **AI Coding Engine & Multi-Protocol Gateway**، وبيترجم لحظياً بين **4 بروتوكولات عالمية**:

| البروتوكول | الـ Endpoints |
| :--- | :--- |
| **Anthropic Messages API** | `POST /v1/messages` · `POST /v1/messages/count_tokens` |
| **OpenAI Chat Completions API** | `POST /v1/chat/completions` |
| **OpenAI Responses API** | `POST /v1/responses` |
| **Google Gemini API** | `POST /v1beta/models/...` · `POST /v1/models/...` (`:generateContent` / `:streamGenerateContent`) |
| **Built-in MCP Servers** | `POST /mcp/memory` (`dipo-memory`) · `POST /mcp/codebase` (`dipo-codebase`) |
| **Admin & Observability** | `/admin` · `/admin/analytics` · `/admin/memory` · `/health` · `/v1/models` |

<div align="center">
  <img src="assets/how-it-works.svg" alt="كيف يعمل Dipo Code" width="100%" />
</div>

---

## 🚀 الشرح التفصيلي لكل مميزات Dipo Code v3.0.0

### 📊 1. لوحة التحليلات والتكلفة + فاحص الطلبات المباشر (`Analytics, Budget Guard & Live X-Ray`)
- **قاعدة بيانات Telemetry دائمة (`~/.fcc/telemetry.db`):** بتسجل كل طلب رايح وجاي (المزود، الموديل، رقم المفتاح المستخدم، التوكنز، `cache_read_tokens`، `pruned_tokens`، سرعة الرد `duration_ms`، عدد الـ Fallbacks، وحالة الطلب).
- **حساب التكلفة وتوفير الكاش تلقائياً:** كتالوج أسعار مدمج لأشهر الموديلات (Claude, GPT, Gemini, DeepSeek, Qwen, Grok, Llama) والموديلات المحلية/المجانية بتتحسب `$0.00` تلقائياً.
- **لوحة `/admin/analytics` (Live X-Ray Inspector):** شاشة مباشرة بتتحدث كل 5 ثواني وتعرض:
  - إجمالي الطلبات ونسبة النجاح.
  - نسبة ضرب الكاش (`Cache Hit %`) والفلوس اللي وفرتها بالدولار (`Cache Savings $`).
  - عدد التوكنز اللي وفّرها منظّف السياق (`Context Pruned`).
  - سرعة الاستجابة (`Avg` و `P95 ms`) وجدول تفصيلي لكل مزود وموديل، وآخر 50 طلب لايف.
- **حارس الميزانية (`Budget Guard`):** حدد `DAILY_BUDGET_USD` أو `MONTHLY_BUDGET_USD` ومعاهم `BUDGET_FALLBACK_MODEL` — أول ما توصل للحد، البروكسي يحولك أوتوماتيك لموديل مجاني أو محلي عشان فاتورتك ما تزيدش مليم!

### 🔄 2. تدوير المفاتيح تلقائياً + التوجيه الذكي (`Auto Key Pool Rotation & Smart Complexity Router`)
- **تدوير تلقائي لمجموعة مفاتيح (`AUTO_KEY_ROTATION_ENABLED=true`):** حط أكتر من API Key لنفس المزود (مثلاً 4 مفاتيح Groq أو NVIDIA NIM أو Gemini)، وDipo Code بيلف عليهم **Round-Robin** ويضيف باقي المفاتيح كـ Fallbacks فورية تلقائياً — لو مفتاح أخد `429`، الـ `CandidateHealthRegistry` بيعمله cooldown وينط على المفتاح اللي بعده في أجزاء من الثانية!
- **مصنّف التعقيد الذكي (`SMART_ROUTING_ENABLED=true`):** مصنّف محلي سريع (< 1ms بدون استهلاك API) بيحلل كل طلب:
  - الطلبات الخفيفة (رسالة commit، تلخيص سريع، سؤال قصير) ← تروح لـ `SMART_FAST_MODEL`.
  - الطلبات الثقيلة (Refactoring، معماريات، Stack Traces، تفعيل `thinking`) ← تروح لـ `SMART_REASONING_MODEL`.

### ✂️ 3. منظّف السياق الآمن للكاش (`Smart Context Hygiene & Tool-Output Pruning`)
- شغال افتراضياً (`CONTEXT_HYGIENE_ENABLED=true`) وبيحل مشكلة تضخّم المحادثات الطويلة:
  - **تقليم مخرجات الأدوات القديمة:** أي `tool_result` قديم (قبل آخر 6 جولات) حجمه أكبر من `4000` حرف بيتقلّم بذكاء مع الحفاظ على البداية والنهاية (`head & tail`) وكتابة عدد التوكنز اللي اتوفرت.
  - **إزالة التكرار (`Deduplication`):** لو نفس الملف أو نفس مخرج الأمر اتقرأ مرتين في المحادثة، النسخة القديمة بتتضغط لمؤشر مختصر عشان الموديل يشوف أحدث نسخة بس.
  - **آمن 100% للـ Prompt Cache:** مش بيلمس الـ `system` prompt ولا آخر جولات، والتقليم حتمي (Deterministic) فـ الكاش يفضل يضرب بأعلى نسبة!

### 🗺️ 4. سيرفر MCP مدمج لفهم الكود (`Codebase Intelligence MCP — /mcp/codebase`)
بيتوصل أوتوماتيك في `~/.claude.json` باسم **`dipo-codebase`** أول ما تشغل `dipo-claude`، وبيدي أي موديل (حتى الموديلات المحلية!) 4 أدوات ذكاء كود فورية:
- `codebase_repo_map`: بيبني خريطة AST كاملة للمشروع (الكلاسات، الدوال، الـ methods وأرقام السطور) لـ Python, JS/TS, Go, Rust في ضربة واحدة.
- `codebase_find_symbol`: بحث فوري عن تعريف أي كلاس أو دالة بالاسم.
- `codebase_search`: بحث Regex/نصي سريع بيتجاهل `.git` و `node_modules` و `.venv` و `__pycache__`.
- `codebase_file_outline`: ملخص هيكلي لملف واحد بأرقام السطور.
- زائد أمر الشات الجاهز **`/map`**!

### ⏪ 5. نقاط حفظ Git تلقائية وزر تراجع (`Git Shadow Checkpoints`)
- بياخد لقطة خفيفة لحالة ملفاتك باستخدام `git stash create` ويخزنها تحت `refs/dipo-checkpoints/<id>` **من غير ما يلمس الـ Git Commits أو الـ Stash بتوعك نهائياً!**
- متاحة كأدوات MCP على `/mcp/codebase` (`checkpoint_create`, `checkpoint_list`, `checkpoint_diff`, `checkpoint_restore`) + REST API في `/admin/api/checkpoints` + أوامر الشات **`/checkpoint`** و **`/undo`**.
- **أمان مزدوج:** قبل أي Rollback، بياخد **Safety Checkpoint** تلقائي عشان التراجع نفسه يكون قابل للتراجع!

### 🧠 6. ذاكرة دائمة هجينة ما بتنساش (`Hybrid Persistent Memory — ~/.fcc/memory.db`)
- **قاعدة بيانات SQLite WAL + Unicode FTS5 + تشابه Trigram Cosine:** بحث هجين بيدعم **العربي والإنجليزي** مع تطبيع الحروف العربية (`أ/إ/آ` ← `ا`، `ة` ← `ه`، `ى` ← `ي`) عشان يلاقي الذكريات حتى لو اختلفت الكتابة أو التهجئة!
- **3 مستويات:** `global` (قواعدك العامة) · `project` (قرارات الريبو الحالي — بيلقط Git Root لوحده) · `session` (ملخصات الجلسات).
- **حقن آمن للكاش (`Cache-Stable <long_term_memory>`):** بيثبّت الذكريات طول الجلسة عبر `SessionMemoryCache` عشان الـ Prompt Cache ما يتكسرش.
- **تقطير تلقائي في الخلفية (`Zero-Latency Distillation`):** يستخرج التفضيلات والقرارات تلقائياً بدون أي تأخير على الرد.
- **تصدير واستيراد (Backup & Portability):** عبر `/admin/api/memories/export` و `/admin/api/memories/import`.
- **سيرفر MCP مدمج (`/mcp/memory`) + أوامر `/remember` و `/memories` و `/forget`**.

### ⚡ 7. كاش عالمي + تدليع الموديلات المحلية + برمجة عن بُعد + أمان متكامل
- **Universal Prompt Caching:** يحافظ على الـ 4 Breakpoints ويبعت `prompt_cache_key` لـ OpenRouter و OpenAI و Azure و QwenCloud و Bedrock.
- **Local LLM Optimization:** تظبيط تلقائي لـ **Ollama** (`num_ctx`, `keep_alive`) و **llama.cpp** (`cache_prompt`, `id_slot`) و **LM Studio** (`loaded_context_length`) + ضغط وصف الأدوات + إصلاح شامل للـ Tool Calls (`repair_tool_arguments` + `TextToolCallExtractor`) + `ThinkTagParser`.
- **Telegram & Discord Bots + Voice Notes:** تحكّم في Claude Code من موبايلك بالصوت (Whisper محلي CPU/CUDA أو NVIDIA NIM Whisper مجاناً).
- **Security Hardening:** لوحة تحكم Loopback-only + CSRF Token + حماية SSRF + تفعيل `PROXY_AUTH_ENABLED=True` إجباري لو غيرت `HOST` لعنوان خارجي + حد حجم الطلب `25MB`.

---

## 💻 دليل التنزيل والتسطيب على أي كمبيوتر

> [!TIP]
> **الطريقة الأسرع والأضمن على كل أنظمة التشغيل هي استخدام `uv`** — لأنه بيحمّل Python 3.12+ ويسطّب كل المكتبات في بيئة معزولة في ثواني من غير ما يتعارض مع بايثون النظام!

### 📋 المتطلبات العامة
1. **Git**
2. **Python 3.12 أو أحدث** *(أو `uv` وهو هينزّله أوتوماتيك)*
3. **Node.js (v18+)** لو هتستخدم **Claude Code CLI**:
   ```bash
   npm install -g @anthropic-ai/claude-code
   ```

---

### 🪟 1. التسطيب على Windows 10 / 11 (PowerShell)

#### الخطوة 1: تسطيب `uv` (لو مش متسطب)
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```
*(اقفل وافتح PowerShell جديد بعد التسطيب عشان أمر `uv` يظهر).*

#### الخطوة 2: تنزيل المشروع وتسطيبه
```powershell
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
uv sync
```

*(بديل باستخدام `pip` و `venv` العادي):*
```powershell
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e . --no-build-isolation
```

#### الخطوة 3: تشغيل السيرفر و Claude Code
```powershell
# في تيرمينال 1 — تشغيل البروكسي ولوحة التحكم:
uv run dipo-code

# في تيرمينال 2 — تشغيل Claude Code متوصل بكل مميزات Dipo Code:
uv run dipo-claude
```
*(لتشغيل أيقونة التحكم في الـ System Tray على Windows: `uv run dipo-desktop`)*

---

### 🍎 2. التسطيب على macOS (Apple Silicon & Intel)

```bash
# 1. تسطيب uv (لو مش متسطب):
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"

# 2. تنزيل المشروع وتسطيبه:
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
uv sync

# 3. تشغيل البروكسي:
uv run dipo-code
```
وفي تيرمينال تاني:
```bash
uv run dipo-claude
```
*(أيقونة شريط المهام Menu Bar على macOS: `uv run dipo-desktop`)*

---

### 🐧 3. التسطيب على Ubuntu / Debian Linux

```bash
# 1. المتطلبات الأساسية:
sudo apt update && sudo apt install -y git curl build-essential nodejs npm

# 2. تسطيب uv:
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"

# 3. تنزيل وتسطيب Dipo Code:
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
uv sync

# 4. تشغيل البروكسي:
uv run dipo-code
```

---

### 🐉 4. دليل التسطيب الكامل على Kali Linux (خطوة بخطوة)

> [!IMPORTANT]
> **ليه Kali Linux محتاج الخطوات دي بالذات؟**
> لأن Kali مبني على Debian Testing ومفعّل فيه حماية **PEP 668 (`externally-managed-environment`)** اللي بتمنع `pip install` على بايثون النظام مباشرة. استخدام **`uv`** أو بيئة **`.venv`** معزولة بيحل المشكلة 100% من غير ما تكسر أدوات Kali!

#### الخطوة 1: تجهيز الحزم الأساسية على Kali
افتح التيرمينال ونفّذ:
```bash
sudo apt update
sudo apt install -y git curl build-essential python3 python3-venv python3-dev nodejs npm
```

#### الخطوة 2: تسطيب `uv` (موصى به جداً على Kali)
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"
```
*(عشان `uv` يفضل شغال في كل تيرمينال جديد على Zsh — الافتراضي في Kali — ضيفه في `~/.zshrc`):*
```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

#### الخطوة 3: تنزيل Dipo Code وتسطيبه في بيئة معزولة
```bash
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
uv sync
```
> **ملاحظة:** لو نسخة Python الافتراضية على Kali أقدم من 3.12 أو مختلفة، `uv sync` هينزل Python 3.12+ معزول لوحده تلقائياً بدون أي تدخل منك!

*(الطريقة البديلة على Kali بدون `uv` باستخدام `venv` — آمنة تماماً مع PEP 668):*
```bash
git clone https://github.com/deabow/dipo-claude.git
cd dipo-claude
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e . --no-build-isolation
```

#### الخطوة 4: تسطيب Claude Code CLI على Kali (بدون `sudo npm`)
```bash
mkdir -p ~/.npm-global
npm config set prefix '~/.npm-global'
echo 'export PATH="$HOME/.npm-global/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
npm install -g @anthropic-ai/claude-code
```

#### الخطوة 5: تشغيل Dipo Code على Kali Linux

- **لو شغال على Kali Desktop (واجهة رسومية):**
  ```bash
  # تيرمينال 1:
  cd ~/dipo-claude && uv run dipo-code

  # تيرمينال 2:
  cd ~/dipo-claude && uv run dipo-claude
  ```

- **لو شغال على Kali عبر SSH / بدون واجهة رسومية (Headless / VPS / VM):**
  شغّل السيرفر من غير ما يحاول يفتح متصفح:
  ```bash
  FCC_OPEN_BROWSER=false uv run dipo-code
  ```
  ومن جهازك الأساسي افتح **SSH Tunnel** آمن عشان تفتح لوحة التحكم `/admin` و `/admin/analytics` من متصفح جهازك (مع الحفاظ على أمان Loopback-only):
  ```bash
  ssh -L 8082:127.0.0.1:8082 kali@<KALI_IP>
  ```
  وبعدها افتح في متصفحك: `http://127.0.0.1:8082/admin`!

- **إضافة أوامر `dipo-code` و `dipo-claude` على مستوى النظام في Kali (اختياري):**
  ```bash
  echo 'export PATH="$HOME/dipo-claude/.venv/bin:$PATH"' >> ~/.zshrc
  source ~/.zshrc
  ```
  بكده تقدر تكتب `dipo-code` أو `dipo-claude` من أي مجلد في Kali مباشرة!

- **تشغيل Dipo Code كخدمة خلفية تلقائية (`systemd`) على Kali:**
  ```bash
  mkdir -p ~/.config/systemd/user
  cat << 'EOF' > ~/.config/systemd/user/dipo-code.service
  [Unit]
  Description=Dipo Code v3.0 AI Coding Proxy
  After=network.target

  [Service]
  WorkingDirectory=%h/dipo-claude
  Environment="FCC_OPEN_BROWSER=false"
  ExecStart=%h/dipo-claude/.venv/bin/dipo-code
  Restart=on-failure
  RestartSec=3

  [Install]
  WantedBy=default.target
  EOF

  systemctl --user daemon-reload
  systemctl --user enable --now dipo-code
  systemctl --user status dipo-code
  ```

- **تشغيل موديلات محلية على Kali (Ollama):**
  ```bash
  curl -fsSL https://ollama.com/install.sh | sh
  ollama pull qwen2.5-coder:7b
  ```
  وبعدها اختار `ollama/qwen2.5-coder:7b` من لوحة `/admin` ← **Model Config**!

---

> [!TIP]
> **عاوز تفريغ Voice Notes محلي بـ Whisper على CPU/CUDA (على أي نظام)؟**
> - مع `uv`: `uv sync --extra voice_local`
> - مع `pip`: `pip install -e ".[voice_local]" --no-build-isolation`
> *(لو هتستخدم `nvidia_nim` للـ Voice، ما تسطبش حاجة إضافية — شغال من التسطيب الأساسي!)*

---

## 🎮 التشغيل الأول والاستخدام اليومي

### 1. شغّل البروكسي وافتح لوحة التحكم
```bash
dipo-code
```
هيفتحلك تلقائياً:
- **لوحة التحكم الرئيسية:** `http://127.0.0.1:8082/admin`
- **لوحة التحليلات والفاحص المباشر (X-Ray):** `http://127.0.0.1:8082/admin/analytics`
- **إدارة الذاكرة الهجينة:** `http://127.0.0.1:8082/admin/memory`

### 2. اختار مزودك والموديل
1. افتح تبويب **Providers** ← حط الـ API Key (وتقدر تحط أكتر من مفتاح لنفس المزود لتفعيل **Auto Key Rotation** تلقائياً!) — أو اعمل **Connect** لحساب **ChatGPT / GitHub Copilot** — أو استخدم **Ollama / LM Studio / llama.cpp** — أو ضيف **Custom Provider**.
2. افتح **Model Config** ← اختار `MODEL` (وموديلات الـ Tiers والـ Fallbacks) ودوس **Apply**.

### 3. اطلق Claude Code أو أي أداة برمجة تانية!
```bash
dipo-claude
```
أول ما يشتغل، بيوصّل تلقائياً سيرفري **`dipo-memory`** و **`dipo-codebase`** جوا `~/.claude.json` وبيجهّزلك أوامر الشات التالية:

| الأمر جوا الشات | وظيفته |
| :--- | :--- |
| `/remember [--global\|--project] <معلومة>` | يحفظ قاعدة أو قرار معماري في الذاكرة الدائمة |
| `/memories [كلمة بحث]` | يبحث بالبحث الهجين (عربي/إنجليزي) ويعرض الذكريات |
| `/forget <id \| keyword \| --all>` | يمسح ذكرى معينة أو مجموعة ذكريات |
| `/map [مسار]` | يولّد خريطة AST سريعة لهيكل المشروع عبر `dipo-codebase` |
| `/checkpoint [اسم]` | ياخد لقطة Git Shadow Checkpoint آمنة قبل أي تعديل كبير |
| `/undo [checkpoint_id]` | يعرض اللقطات أو يرجّع ملفاتك للقطة معينة بأمان تام |

### مرجع أوامر الـ CLI والمشغّلات (`Launchers`)
| الأمر | الأداة / الوظيفة | البروتوكول |
| :--- | :--- | :--- |
| `dipo-code` / `dipo-server` | تشغيل سيرفر البروكسي ولوحة التحكم على المنفذ `8082` | Multi-Protocol |
| `dipo-claude` / `fcc-claude` | تشغيل **Claude Code** + MCP (`memory` & `codebase`) + Slash Commands | Anthropic Messages |
| `dipo-doctor` | تقرير تشخيصي JSON آمن (مع `--disconnect-integrations`) | Diagnostics |
| `dipo-desktop` | أيقونة التحكم في System Tray / Menu Bar (Windows & macOS) | Desktop GUI |
| `fcc-codex` | **Codex CLI** | OpenAI Responses |
| `fcc-opencode` | **OpenCode CLI** (v2+) | OpenAI Responses |
| `fcc-cline` | **Cline CLI** (v3.0.55+) | OpenAI Responses |
| `fcc-aider` | **Aider** | Anthropic Messages |
| `fcc-pi` / `fcc-hermes` / `fcc-dsh` / `fcc-grok` / `fcc-muse` / `fcc-agy` | **Pi, Hermes, DeepSeek Harness, Grok Build, Muse Code, Antigravity CLI** | Responses / Gemini |

---

## 🎛️ لوحة التحكم والـ Endpoints المدمجة

| المسار | الوصف |
| :--- | :--- |
| `GET /admin` | لوحة التحكم الرئيسية (Providers, Model Config, Messaging, Integrations, Code Sessions, Memory) |
| `GET /admin/analytics` | لوحة التحليلات والتكلفة و Budget Guard والفاحص المباشر **Live X-Ray Inspector** |
| `GET /admin/memory` | واجهة إدارة الذاكرة الدائمة وبحث FTS5 / Hybrid |
| `GET /admin/api/analytics/summary?hours=24` | KPIs الاستهلاك والتكلفة والكاش والـ Budget |
| `GET /admin/api/analytics/providers?hours=24` | تفصيل الاستهلاك والسرعة لكل مزود وموديل |
| `GET /admin/api/inspector/recent?limit=50` | آخر الطلبات المباشرة في الـ Live X-Ray |
| `GET /admin/api/memories/export` · `POST /admin/api/memories/import` | تصدير واستيراد قاعدة بيانات الذاكرة كـ JSON |
| `GET/POST /admin/api/checkpoints` · `/diff` · `/restore` | إدارة نقاط حفظ Git Shadow Checkpoints |
| `POST /mcp/memory` | سيرفر MCP للذاكرة الدائمة (`memory_search`, `memory_save`, `memory_update`, `memory_forget`) |
| `POST /mcp/codebase` | سيرفر MCP لفهم الكود والـ Checkpoints (`codebase_repo_map`, `codebase_find_symbol`, `codebase_search`, `codebase_file_outline`, `checkpoint_*`) |

<details>
<summary>📸 <b>صور من لوحة التحكم وجلسات المتصفح</b></summary>
<br />
<p align="center"><img src="assets/admin-page.png" alt="لوحة تحكم Dipo Code" width="90%" /></p>
<p align="center"><img src="assets/admin-messaging.png" alt="إعدادات البوتات والفويس نوتس" width="90%" /></p>
<p align="center"><img src="assets/browser-code-session.png" alt="جلسات البرمجة من المتصفح" width="90%" /></p>
</details>

---

## ⚙️ مرجع متغيرات البيئة الكامل (`~/.fcc/.env`)

| المسار | وظيفته |
| :--- | :--- |
| `~/.fcc/.env` | ملف الإعدادات المُدار (المفاتيح، الموديلات، التوجيه الذكي، الميزانية، البوتات) |
| `~/.fcc/memory.db` | قاعدة بيانات الذاكرة الدائمة الهجينة (SQLite WAL + FTS5) |
| `~/.fcc/telemetry.db` | قاعدة بيانات التحليلات والتكلفة والـ Live X-Ray (SQLite WAL) |
| `~/.fcc/fcc.db` | قاعدة بيانات جلسات المتصفح والمراسلة |
| `~/.fcc/logs/server.log` | سجل التشغيل وتشخيص الأعطال |

| المتغير | الافتراضي | الوصف |
| :--- | :--- | :--- |
| `HOST` / `PORT` | `127.0.0.1` / `8082` | عنوان وبورت البروكسي (لو `HOST` خارجي بيتفعل `PROXY_AUTH_ENABLED=True` إجباري) |
| `MODEL` | `nvidia_nim/...` | الموديل الأساسي بصيغة `provider_id/model_name` |
| `MODEL_OPUS` / `SONNET` / `HAIKU` / `FABLE` | غير محدد | توجيه كل Tier من موديلات Claude لمزود وموديل مختلف |
| `MODEL_FALLBACKS` *(ولكل Tier)* | غير محدد | سلاسل بديلة مرتبة عند تعطل الأساسي |
| `AUTO_KEY_ROTATION_ENABLED` | `true` | تدوير تلقائي Round-Robin لمفاتيح المزود وتخطي المفاتيح المقيّدة (`429`) |
| `SMART_ROUTING_ENABLED` | `false` | تفعيل التوجيه الذكي حسب صعوبة الطلب (`light` / `standard` / `heavy`) |
| `SMART_FAST_MODEL` | غير محدد | الموديل السريع/المجاني للطلبات الخفيفة عند تفعيل Smart Routing |
| `SMART_REASONING_MODEL` | غير محدد | موديل التفكير القوي للطلبات المعقدة عند تفعيل Smart Routing |
| `CONTEXT_HYGIENE_ENABLED` | `true` | تفعيل تقليم مخرجات الأدوات القديمة وإزالة التكرار بأمان للـ Prompt Cache |
| `CONTEXT_PRUNE_KEEP_RECENT_TURNS` | `6` | عدد الجولات الأخيرة التي تظل سليمة تماماً دون أي تقليم (`2–50`) |
| `CONTEXT_PRUNE_TOOL_CHAR_LIMIT` | `4000` | الحد الأقصى لطول مخرج الأداة القديم قبل تقليمه (`500–100000`) |
| `DAILY_BUDGET_USD` / `MONTHLY_BUDGET_USD` | غير محدد | سقف الإنفاق اليومي/الشهري بالدولار لـ Budget Guard |
| `BUDGET_FALLBACK_MODEL` | غير محدد | الموديل المجاني/المحلي الذي يتحول إليه البروكسي تلقائياً عند تجاوز الميزانية |
| `MEMORY_MAX_TOKENS` | `1200` | ميزانية التوكنز لحقن `<long_term_memory>` (`128–16000`) |
| `MEMORY_LLM_DISTILLATION_ENABLED` | `true` | تفعيل التقطير الذكي للذاكرة في الخلفية |
| `OLLAMA_NUM_CTX` / `OLLAMA_KEEP_ALIVE` | `32768` / `30m` | مساحة السياق ومدة بقاء الموديل في ذاكرة Ollama |
| `FCC_OPEN_BROWSER` | `true` | فتح `/admin` تلقائياً عند التشغيل (اجعله `false` على السيرفرات و SSH) |
| `MAX_REQUEST_BODY_BYTES` | `26214400` (25MB) | الحد الأقصى لحجم جسم الطلب الوارد |
| `MESSAGING_PLATFORM` | `discord` | منصة البوت (`telegram` \| `discord` \| `none`) |
| `VOICE_NOTE_ENABLED` / `WHISPER_DEVICE` | `true` / `cpu` | تفريغ الفويس نوتس (`cpu` \| `cuda` \| `nvidia_nim`) |

---

## 🌐 المزودون المدعومون (61+ مزود جاهز!)

<details>
<summary>📋 <b>اضغط هنا لعرض القائمة الكاملة للـ 61 مزود + البريفكس ومتغير المفتاح</b></summary>

### 🔐 حسابات باشتراك (OAuth Connected Accounts)
- **OpenAI / ChatGPT** (`openai/`) · **GitHub Copilot** (`github_copilot/`)

### 🖥️ محركات محلية (Local LLM Engines)
- **Ollama** (`ollama/`) — `http://localhost:11434`
- **LM Studio** (`lmstudio/`) — `http://localhost:1234/v1`
- **LLaMA.cpp** (`llamacpp/`) — `http://localhost:8080/v1`

### ☁️ مزودو السحابة والبوابات (56 مزود + Custom Providers)
| المزود | Prefix | متغير المفتاح |
| :--- | :--- | :--- |
| **NVIDIA NIM** | `nvidia_nim/` | `NVIDIA_NIM_API_KEY` |
| **OpenRouter** | `open_router/` | `OPENROUTER_API_KEY` |
| **Groq** | `groq/` | `GROQ_API_KEY` |
| **Anthropic** | `anthropic/` | `ANTHROPIC_API_KEY` |
| **OpenAI API** | `openai_api/` | `OPENAI_API_KEY` |
| **Azure OpenAI** | `azure_openai/` | `AZURE_OPENAI_API_KEY` + `AZURE_OPENAI_BASE_URL` |
| **Google Gemini** | `gemini/` | `GEMINI_API_KEY` |
| **Google Vertex AI** | `vertex/` | `VERTEX_PROJECT_ID` (+ ADC) |
| **Amazon Bedrock** | `bedrock/` | `AWS_BEARER_TOKEN_BEDROCK` |
| **DeepSeek** | `deepseek/` | `DEEPSEEK_API_KEY` |
| **xAI (Grok)** | `xai/` | `XAI_API_KEY` |
| **Mistral / Codestral** | `mistral/` · `mistral_codestral/` | `MISTRAL_API_KEY` · `CODESTRAL_API_KEY` |
| **Alibaba Cloud / QwenCloud** | `alibaba_cloud/` · `qwencloud/` · `qwencloud_coding/` | `ALIBABA_CLOUD_API_KEY` · `QWENCLOUD_*` |
| **Kimi / Kimi Code** | `kimi/` · `kimi_code/` | `KIMI_API_KEY` · `KIMI_CODE_API_KEY` |
| **MiniMax / Z.ai** | `minimax/` · `zai/` · `zai_api/` | `MINIMAX_API_KEY` · `ZAI_API_KEY` |
| **Cerebras / SambaNova / Together / Fireworks / DeepInfra** | `cerebras/` · `sambanova/` · `together/` · `fireworks/` · `deepinfra/` | `*_API_KEY` |
| **SiliconFlow / Nebius / Novita / Hugging Face / Cohere** | `siliconflow/` · `nebius/` · `novita/` · `huggingface/` · `cohere/` | `*_API_KEY` |
| **Cloudflare / Vercel / OpenCode / ClinePass / Kilo / Featherless / Chutes / ...** | `cloudflare/` · `vercel/` · `opencode_zen/` · `featherless/` · `chutes/` ... | من تبويب **Providers** في `/admin` |

</details>

---

## 🔧 حل أشهر المشاكل (Troubleshooting)

- **خطأ `externally-managed-environment` على Kali Linux / Debian:**
  استخدم `uv sync` أو فعّل بيئة معزولة (`python3 -m venv .venv && source .venv/bin/activate`) — ما تستخدمش `pip install` خارج الـ venv.
- **خطأ Execution Policy على Windows PowerShell عند تفعيل `.venv`:**
  شغّل الأمر ده مرة واحدة: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
- **البورت `8082` مشغول بالفعل:**
  غيّر البورت في `~/.fcc/.env` (مثلاً `PORT=8085`) أو شغّل `PORT=8085 uv run dipo-code`.
- **الموديل المحلي في Ollama بينسى الكلام أو بيبطّأ:**
  اتأكد إن `OLLAMA_NUM_CTX=32768` و `CONTEXT_HYGIENE_ENABLED=true` مفعّلين في `~/.fcc/.env`.
- **تحديث المشروع لأحدث نسخة في أي وقت:**
  ```bash
  git pull origin main
  uv sync
  ```

---

## 👨‍💻 دليل المطورين والاختبارات

```bash
# تسطيب أدوات التطوير:
uv sync --group dev

# تشغيل اختبارات v3.0 والاختبارات الأساسية:
uv run pytest -o addopts="" tests/test_v3_upgrades.py tests/memory/test_memory_layer.py tests/test_claude_code_parity.py tests/test_sprint1_reliability_and_local_llms.py -v

# فحص الكود والتنسيق الكامل:
uv run ruff format --check
uv run ruff check
uv run ty check
```

---

## 📜 الترخيص والاعتماد

المشروع مرخص تحت رخصة **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)**.  
تم التطوير والتخصيص بواسطة **Mohamed Dipo** — [`https://github.com/deabow/dipo-claude`](https://github.com/deabow/dipo-claude).

لو المشروع عجبك وفرق معاك في شغلك، متنساش الـ ⭐ **Star** على الريبو!

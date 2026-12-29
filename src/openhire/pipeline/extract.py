"""Pluggable JD extraction — skills[], remote_policy, salary.

Contract (README §LLM 抽取): extraction runs **only when content_hash changes**. It
pulls skills (lowercase-normalized), remote_policy, and salary *if the JD states one*.
v0.1 does NOT infer salary — absent salary stays NULL, `salary_inferred` is left False
(that flag is reserved for v0.2).

The extractor is an interface with two implementations:
  * AnthropicExtractor — default when an API key is present (OPENHIRE_ANTHROPIC_API_KEY).
  * HeuristicExtractor — dependency-free fallback so the pipeline runs fully offline
    and in CI. Deterministic; good enough to populate a searchable index.

Swap in any other backend by implementing `Extractor.extract`.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from typing import Protocol

from .. import config
from ..ats.base import JobRecord
from . import pricing

REMOTE_POLICIES = ("remote", "hybrid", "onsite", "unknown")


@dataclass
class ExtractionResult:
    skills: list[str] = field(default_factory=list)
    # Which extractor actually produced this. Every LLM path degrades to the heuristic
    # on failure, and the row used to be stamped with the backend that was *asked*, not
    # the one that *answered*: 3,098 live rows (19%) carried an LLM stamp over a
    # heuristic skill list. The stamp must come from here, never from the caller.
    extractor: str = "heuristic"
    remote_policy: str = "unknown"
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None


class Extractor(Protocol):
    name: str

    def extract(self, job: JobRecord) -> ExtractionResult: ...


# --- Shared skill vocabulary --------------------------------------------------
# canonical lowercase tag -> alias regexes (word-boundary matched, case-insensitive).
_SKILL_VOCAB: dict[str, list[str]] = {
    "python": [r"python"],
    "rust": [r"rust"],
    "go": [r"golang", r"\bgo\b"],
    "typescript": [r"typescript", r"\bts\b"],
    "javascript": [r"javascript"],
    "java": [r"\bjava\b"],
    "c++": [r"c\+\+", r"cplusplus"],
    "scala": [r"scala"],
    "ruby": [r"\bruby\b"],
    "elixir": [r"elixir"],
    "kotlin": [r"kotlin"],
    "swift": [r"\bswift\b"],
    "sql": [r"\bsql\b"],
    "k8s": [r"kubernetes", r"k8s"],
    "docker": [r"docker"],
    "terraform": [r"terraform"],
    "aws": [r"\baws\b", r"amazon web services"],
    "gcp": [r"\bgcp\b", r"google cloud"],
    "azure": [r"azure"],
    "kafka": [r"kafka"],
    "spark": [r"\bspark\b"],
    "airflow": [r"airflow"],
    "postgres": [r"postgres", r"postgresql"],
    "redis": [r"redis"],
    "grpc": [r"grpc"],
    "graphql": [r"graphql"],
    "react": [r"react(?:\.?js)?"],
    "node": [r"node\.?js"],
    "llm": [r"\bllm\b", r"large language models?"],
    "rag": [r"\brag\b", r"retrieval[- ]augmented"],
    "nlp": [r"\bnlp\b", r"natural language processing"],
    "pytorch": [r"pytorch"],
    "tensorflow": [r"tensorflow"],
    "jax": [r"\bjax\b"],
    "cuda": [r"cuda"],
    "triton": [r"triton"],
    "transformers": [r"transformers?"],
    "ml": [r"machine learning", r"\bml\b"],
    "mlops": [r"mlops"],
    "distributed-systems": [r"distributed systems?"],
    "gpu": [r"\bgpu\b", r"gpus"],
    "inference": [r"inference"],
    "vector-db": [r"vector (database|db|store)", r"embeddings?"],
    "data-eng": [r"data engineer", r"data pipeline"],
    "security": [r"security engineer(?:ing)?", r"appsec", r"infosec"],
    "networking": [r"networking", r"\btcp/ip\b"],
    "compilers": [r"compilers?"],
    "cuda-kernels": [r"kernel (development|programming)"],
}
# Every pattern is matched on word boundaries. The raw list said so in its comment and
# did not do it: a bare `rust` fired on "trust" and `scala` on "scalable", which put rust
# on 2,432 postings whose text never contains the word (83% of all rust tags) and scala
# on 1,923 (87%). Lookarounds rather than \b so "c++" and "node.js" still terminate.
def _bounded(p: str) -> str:
    # One rule for every pattern, including the ones that already carried \b: strip those
    # and wrap. The trailing guard stops at letters only, so "Python3", "Java8", "CUDA12"
    # and "C++17" (how JDs write these) still match, while "trust" and "scalable" do not.
    # A pattern that ends in a symbol keeps its leading guard only.
    p = p.replace("\\b", "")
    tail = "" if p.endswith("\\+") else r"(?![a-z])"
    return rf"(?<![a-z0-9]){p}{tail}"


_COMPILED_VOCAB = {
    tag: [re.compile(_bounded(p), re.I) for p in pats] for tag, pats in _SKILL_VOCAB.items()
}

# e.g. "$180,000 - $240,000", "$180k–$240k", "USD 180000 to 240000"
_SALARY_RE = re.compile(
    r"(?P<cur>\$|usd|eur|€|gbp|£)?\s*"
    r"(?P<lo>\d{2,3}(?:[,\.]\d{3})?)\s*(?P<lok>k)?"
    r"\s*(?:-|–|—|to)\s*"
    r"(?P<cur2>\$|usd|eur|€|gbp|£)?\s*"
    r"(?P<hi>\d{2,3}(?:[,\.]\d{3})?)\s*(?P<hik>k)?",
    re.I,
)
_CUR_MAP = {"$": "USD", "usd": "USD", "eur": "EUR", "€": "EUR", "gbp": "GBP", "£": "GBP"}


# Canonical aliases so any extractor emits the SAME tag (search matching is exact).
# The heuristic already emits canonical tags; LLMs return free-form, so we map them.
_SKILL_ALIASES = {
    "kubernetes": "k8s", "k8s": "k8s",
    "cpp": "c++", "c/c++": "c++",
    "golang": "go",
    "ts": "typescript",
    "postgresql": "postgres", "postgre": "postgres",
    "node.js": "node", "nodejs": "node",
    "retrieval-augmented generation": "rag", "retrieval augmented generation": "rag",
    "large language model": "llm", "large language models": "llm", "llms": "llm",
    "natural language processing": "nlp",
    "machine learning": "ml",
    "google cloud": "gcp", "google cloud platform": "gcp",
    "amazon web services": "aws",
    "distributed systems": "distributed-systems", "distributed system": "distributed-systems",
    "vector database": "vector-db", "vector databases": "vector-db",
    "vector db": "vector-db", "embeddings": "vector-db", "embedding": "vector-db",
    "gpus": "gpu",
    "tensorflow": "tensorflow", "tf": "tensorflow",
}


def canonicalize_skill(tag: str) -> str:
    t = tag.strip().lower()
    return _SKILL_ALIASES.get(t, t)


def canonicalize_skills(tags: list[str]) -> list[str]:
    """Normalize skill tags to canonical forms, de-duplicated, order preserved."""
    out: list[str] = []
    for t in tags:
        c = canonicalize_skill(t)
        if c and c not in out:
            out.append(c)
    return out


def extract_skills(text: str, limit: int = 12) -> list[str]:
    found: list[str] = []
    for tag, patterns in _COMPILED_VOCAB.items():
        if any(p.search(text) for p in patterns):
            found.append(tag)
    return found[:limit]


def _parse_salary_number(num: str, has_k: bool) -> int | None:
    try:
        val = float(num.replace(",", ""))
    except ValueError:
        return None
    if has_k:
        val *= 1000
    return int(val)


def extract_salary_from_text(text: str) -> tuple[int | None, int | None, str | None]:
    """Only returns a range when the JD explicitly states one; no inference."""
    for m in _SALARY_RE.finditer(text):
        lo = _parse_salary_number(m.group("lo"), bool(m.group("lok")))
        hi = _parse_salary_number(m.group("hi"), bool(m.group("hik")))
        if lo is None or hi is None:
            continue
        # Guard against nonsense (dates, versions). Require plausible comp band.
        if hi < lo or hi < 20_000 or hi > 5_000_000:
            continue
        cur_raw = (m.group("cur") or m.group("cur2") or "").lower()
        return lo, hi, _CUR_MAP.get(cur_raw)
    return None, None, None


# The employer's own words on a hybrid policy: "Location-based hybrid policy ... in one of our
# offices at least 25% of the time" (Anthropic, every posting). Its Greenhouse "Location Type"
# field says on-site, so the field alone told a persona eleven roles were full-time in office
# (read_board, persona night 2026-11-19). The text is more specific than the field.
_HYBRID_TEXT = re.compile(
    r"\bhybrid\b|\b(?:[1-9]\d?)\s*%\s+of\s+(?:the|their|your)?\s*time\b[^.\n]{0,40}\boffices?\b|"
    r"\boffices?\b[^.\n]{0,40}\b(?:[1-9]\d?)\s*%\s+of\s+(?:the|their|your)?\s*time\b|"
    r"\b[1-4]\s*(?:days?|x)\s*(?:a|per)\s*week\b[^.\n]{0,30}\b(?:in[- ]office|in the office|on[- ]?site)\b|混合办公", re.I)


def _resolve_remote(job: JobRecord, text: str) -> str:
    if job.remote_hint == "onsite" and has_description(job) and _HYBRID_TEXT.search(text):
        return "hybrid"
    if job.remote_hint in ("remote", "hybrid", "onsite"):
        return job.remote_hint
    if not has_description(job):
        # No JD: the only text left is the title, and a title is not where an employer
        # states a workplace policy. Stop at the ATS-native fields (remote_hint above,
        # location below) rather than reading "remote" off a title.
        if job.location and "remote" in job.location.lower():
            return "remote"
        return "unknown"
    if re.search(r"\bfully remote\b|\b100% remote\b|\bremote[- ]first\b", text):
        return "remote"
    if _HYBRID_TEXT.search(text):
        return "hybrid"
    if re.search(r"\bon[- ]?site\b|\bin[- ]?office\b", text):
        return "onsite"
    if job.location and "remote" in job.location.lower():
        return "remote"
    return "unknown"


def has_description(job: JobRecord) -> bool:
    """Does this posting carry a JD at all?

    Some first-party sources publish a roster with no description (NIO's careers mirror,
    2026-09-23). A skill tag is a claim that the employer asked for that skill, and a bare
    title cannot support it: "Go-To-Market 经理" would tag `go`, "信任与安全" says nothing
    about Rust, and an LLM handed only a title would answer from what the title implies,
    which is inference, not extraction. So every extractor checks this first and emits no
    skills when it is False, and `_resolve_remote` stops at the ATS-native fields for the
    same reason. Title-only classification (`role_family`) is unaffected: that field is
    defined as a reading of the title.
    """
    return bool((job.description_raw or "").strip())


class HeuristicExtractor:
    name = "heuristic"

    def extract(self, job: JobRecord) -> ExtractionResult:
        text = f"{job.title}\n{job.description_raw or ''}"
        # A posting whose employer gave us no description gets NO skills. The title alone
        # ("Python 工程师") would still trip the vocabulary, and the resulting tags would
        # look like something we read in the JD when there was no JD. An empty list is the
        # honest answer, and it stays empty until a description arrives (first-party
        # mirrors such as Li Auto can hand back a roster row whose detail call failed).
        # Remote policy and salary below are already sourced from the ATS fields first and
        # the JD second, never the title.
        skills = extract_skills(text) if has_description(job) else []
        remote = _resolve_remote(job, text)
        # Prefer structured ATS compensation; fall back to JD text (still not inference).
        smin, smax, scur = job.salary_min, job.salary_max, job.salary_currency
        if smin is None and smax is None:
            smin, smax, scur = extract_salary_from_text(job.description_raw or "")
        return ExtractionResult(
            skills=skills,
            remote_policy=remote,
            salary_min=smin,
            salary_max=smax,
            salary_currency=scur,
            extractor="heuristic",
        )


_ANTHROPIC_TOOL = {
    "name": "record_job_facts",
    "description": "Record structured facts extracted from a job description.",
    "input_schema": {
        "type": "object",
        "properties": {
            "skills": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Lowercase technical skill tags, e.g. rust, k8s, rag, cuda.",
            },
            "remote_policy": {"type": "string", "enum": list(REMOTE_POLICIES)},
            "salary_min": {"type": ["integer", "null"]},
            "salary_max": {"type": ["integer", "null"]},
            "salary_currency": {"type": ["string", "null"]},
        },
        "required": ["skills", "remote_policy"],
    },
}

_ANTHROPIC_SYSTEM = (
    "You extract structured facts from a single job posting. Return skills as short "
    "lowercase tags. Only report a salary if the posting explicitly states one — never "
    "guess or infer. If no salary is stated, use null."
)


class AnthropicExtractor:
    name = "anthropic"

    def __init__(self, api_key: str, model: str):
        import anthropic  # imported lazily so the dep is optional at runtime

        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model
        self._fallback = HeuristicExtractor()

    def extract(self, job: JobRecord) -> ExtractionResult:
        # Same rule as the OpenAI-compatible backends: no JD, no model call. Handed only a
        # title the model would answer from what the title implies, which is inference.
        if not has_description(job):
            return self._fallback.extract(job)
        prompt = (
            f"Title: {job.title}\nLocation: {job.location or 'n/a'}\n\n"
            f"Description:\n{(job.description_raw or '')[:6000]}"
        )
        try:
            msg = self._client.messages.create(
                model=self._model,
                max_tokens=512,
                system=_ANTHROPIC_SYSTEM,
                tools=[_ANTHROPIC_TOOL],
                tool_choice={"type": "tool", "name": "record_job_facts"},
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception:
            # Never let extraction failure break ingestion; degrade to heuristic.
            return self._fallback.extract(job)

        data = None
        for block in msg.content:
            if getattr(block, "type", None) == "tool_use":
                data = block.input
                break
        if not data:
            return self._fallback.extract(job)
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                return self._fallback.extract(job)

        remote = data.get("remote_policy", "unknown")
        if remote not in REMOTE_POLICIES:
            remote = "unknown"
        skills = canonicalize_skills(
            [str(s) for s in (data.get("skills") or []) if str(s).strip()]
        )
        # ATS structured comp wins if present; else use model's stated salary.
        smin = job.salary_min if job.salary_min is not None else data.get("salary_min")
        smax = job.salary_max if job.salary_max is not None else data.get("salary_max")
        scur = job.salary_currency or data.get("salary_currency")
        return ExtractionResult(
            skills=skills[:12],
            remote_policy=remote,
            salary_min=smin,
            salary_max=smax,
            salary_currency=scur,
            extractor=self.name,
        )


_DEEPSEEK_SYSTEM = (
    "You extract structured facts from ONE job posting and reply with a single JSON "
    "object and nothing else. Keys: "
    '"skills" (array of short lowercase technical tags, e.g. ["rust","k8s","rag","cuda"]; '
    "only genuinely required technical skills, not soft skills or the company's product "
    "names), "
    '"remote_policy" (one of "remote","hybrid","onsite","unknown"), '
    '"salary_min" (integer or null), "salary_max" (integer or null), '
    '"salary_currency" (ISO code string or null). '
    "Report a salary ONLY if the posting explicitly states one — never guess or infer. "
    "If unknown, use null."
)


# "hr" since 0.8.17 (the maintainer, 2026-10-21: an HR family so recruiters notice OpenHire):
# recruiting, HRBP and people roles used to be filed under "ops", where a recruiter looking
# for the next role could not find them and a search for them had to go by title.
ROLE_FAMILIES = ("engineering", "data", "product", "design", "marketing", "sales", "hr", "ops", "other")

_DEEPSEEK_ROLE_FAMILY_SYSTEM = (
    "Classify ONE job posting into exactly one job family and reply with a single JSON "
    'object and nothing else: {"role_family": "<value>"} where <value> is one of '
    "engineering, data, product, design, marketing, sales, hr, ops, other. "
    "Judge by the ACTUAL function of the role, NOT keywords in the title. Critically: "
    "'Sales Engineer', 'Solutions Engineer', 'Solutions Architect', 'Solutions "
    "Consultant', 'Sales Development Representative', 'Account Executive', 'Account "
    "Manager', 'Engagement Manager', 'Customer Success' in a revenue / go-to-market / "
    "services-sales org are 'sales' — NOT 'engineering'. Software / platform / infra / "
    "backend / frontend / security / ML-systems engineering is 'engineering'. 'Data "
    "Engineer', 'ML Engineer', 'Data Scientist', 'Analytics' is 'data'. Product "
    "management is 'product'. Recruiting, talent acquisition, sourcing, HR business "
    "partner, people operations, compensation and benefits, learning and development, "
    "organisational development and employee relations are 'hr' (a 'Technical Recruiter' "
    "is 'hr', not 'engineering'). Finance / legal / IT / support / supply chain / "
    "manufacturing / operations is 'ops'. If genuinely unclear, use 'other'."
)


# --- free, deterministic role_family fallback ---------------------------------
# The DeepSeek classifier above is the quality path, but it costs money and only runs on
# demand — so jobs ingested between passes sit at role_family NULL, which makes them
# invisible to `--role-family` (the filter matches on the value, not on NULL). This
# keyword classifier fills that gap for free. It is deliberately CONSERVATIVE: it returns
# None whenever it is not confident, leaving the row NULL so the DeepSeek pass (which
# resumes on `role_family IS NULL`) can still claim it later.
#
# Order matters. HR is decided first, by its own strict rule below: a recruiter for sales
# roles is still a recruiter. Then the sales patterns, because the exact trap the DeepSeek
# prompt calls out — 售前/解决方案/客户成功 "engineers" in a revenue org — is a sales role
# whose title contains 工程师.
#
# The HR rule is stricter than the search-time title synonyms (service._TITLE_GROUPS),
# because a label is a claim about the job and a search is only a net. Measured on the
# 2026-10-19 snapshot (18,158 live rows) before it shipped:
#   - 人事 is a substring of 机器人事业部 ("robotics business unit"), so it counts only when
#     事业 does not follow;
#   - 招聘 / 人力 / 猎头 name the job in 海外招聘, 校园招聘专家 and 人力招聘-杭州, but are a programme
#     label in 「2027届校园招聘-感知算法工程师」, so they count only when the title names no
#     other job (工程师, 算法, 销售, 采购…);
#   - an English HR term decides on its own: "Recruiter, Field Engineering" and "People
#     Partner - Engineering" are HR jobs that the old prompt filed under engineering.
_HR_TITLE_STRONG = re.compile(
    r"(?<![a-z0-9])(hr|hrbp|hris|hrg)(?![a-z0-9])"
    r"|human resources|(?<![a-z])recruit(er|ers|ing|ment)?(?![a-z])|talent acquisition"
    r"|talent partner|(?<![a-z])sourcer(?![a-z])"
    r"|people (operations|ops|partner|business partner|lead|team|experience)|head of people"
    r"|chief people|compensation (and|&) benefits|total rewards|learning (and|&) development"
    r"|organi[sz]ational development|employee relations"
    r"|人力资源|人事(?!业)|员工关系|组织发展|人才发展|雇主品牌|绩效(专员|经理|主管)|培训(专员|经理|主管|负责人)",
    re.IGNORECASE,
)
_HR_TITLE_WEAK = re.compile(r"招聘|人力|猎头|薪酬")
_OTHER_JOB_WORDS = re.compile(
    r"工程师|算法|研发|开发|设计|产品|销售|测试|架构|科学家|研究员|技术员|技师|操作|采购|财务|法务"
    r"|会计|司机|装配|焊|电工|医生|律师|编辑|主播"
)


def is_hr_title(title: str) -> bool:
    """True when the title itself names an HR / recruiting / people job."""
    text = title or ""
    if re.search(r"(?<![a-z])marketing(?![a-z])|市场营销|市场推广", text, re.I):
        # "Senior Marketing Manager, Recruiting Events" is a marketing job (persona test, 2026-11-04).
        return False
    if _HR_TITLE_STRONG.search(text):
        return True
    return bool(_HR_TITLE_WEAK.search(text)) and not _OTHER_JOB_WORDS.search(text)


_RF_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sales", (
        "销售", "客户经理", "大客户", "商务", "渠道", "售前", "解决方案工程师",
        "解决方案专家", "客户成功", "业务拓展",
        "account executive", "account manager", "sales", "business development",
        "solutions engineer", "solutions architect", "customer success", "presales",
    )),
    ("data", (
        "数据工程", "数据分析", "数据科学", "数据挖掘", "大数据", "数据仓库", "商业分析",
        "data engineer", "data scientist", "data analyst", "analytics", "bi ",
    )),
    ("design", (
        "设计师", "交互设计", "视觉设计", "工业设计", "用户体验",
        "designer", "ux ", "ui ",
    )),
    ("product", ("产品经理", "产品总监", "产品专员", "product manager", "product owner")),
    ("marketing", (
        "市场营销", "市场推广", "品牌", "公关", "内容运营", "新媒体",
        "marketing", "brand", "public relations",
    )),
    ("ops", (
        "行政", "财务", "法务", "供应链", "采购", "生产", "制造",
        "质量", "品质", "仓储", "物流", "运维", "客服", "职能",
        "finance", "legal", "procurement",
        "supply chain", "manufacturing", "quality", "operations manager", "it support",
    )),
    ("engineering", (
        "工程师", "研发", "开发", "算法", "架构师", "嵌入式", "软件", "硬件", "电气",
        "机械", "结构", "测试", "仿真", "感知", "定位", "规划控制", "标定", "视觉",
        "engineer", "developer", "programmer", "architect", "scientist", "research",
    )),
)


def classify_role_family_heuristic(title: str, description: str = "") -> str | None:
    """Best-effort job family from the title alone, or None when unsure.

    Title-only by design: Chinese JD bodies are boilerplate-heavy (公司介绍/福利) and match
    far too many families, so the body is used only as a tiebreak-free fallback signal.
    """
    blob = f" {(title or '').lower()} "
    if not blob.strip():
        return None
    if is_hr_title(title):
        return "hr"
    for family, needles in _RF_RULES:
        if any(n in blob for n in needles):
            return family
    return None


# --- free, deterministic seniority from the title (0.8.30, reports/100) ----------------
# A tester searching Zoox for "perception" got "Senior Manager, Perception Data" first, and
# wanted the assistant to ask "engineer or manager, how many years?" before searching. The
# index had nothing to filter that on. This reads the one place the level is written, the
# title, with rules measured on the 2026-10-26 snapshot (20,196 live rows): director-plus
# words on 4.5% of titles, manager / lead / 经理 on 24.5%, of which almost half are product,
# project or account managers, which lead no one and are filed as individual contributors.
# Conservative on purpose: a title that names no level is "unknown", never guessed; 经理 on
# its own is no signal (销售经理 is a salesperson), only 研发 / 技术 / 工程 / 团队 / 部门经理 are.
SENIORITY_LEVELS = ("intern", "junior", "senior", "staff", "lead", "manager", "director", "unknown")
SENIORITY_ALIASES: dict[str, tuple[str, ...]] = {
    # Individual contributors: everything that leads no team, including titles that name
    # no level at all (most engineer titles), which cannot be ruled out.
    "ic": ("intern", "junior", "senior", "staff", "unknown"),
    "individual_contributor": ("intern", "junior", "senior", "staff", "unknown"),
    "个人贡献者": ("intern", "junior", "senior", "staff", "unknown"),
    "management": ("lead", "manager", "director"),
    "manage": ("lead", "manager", "director"),
    "管理": ("lead", "manager", "director"),
    "管理岗": ("lead", "manager", "director"),
}
_SEN_INTERN = re.compile(r"\b(intern|interns|internship|internships)\b|实习", re.I)
# Function managers lead a product, a project or an account, not people: the phrase is
# removed before any other rule reads the title, so "Senior Product Manager" is senior and
# "Product Manager" is unknown, never manager.
_SEN_FUNCTION_MANAGER = re.compile(
    r"\b(technical program|program|programme|product marketing|product|project|account|community"
    r"|customer success|partner(?:ship)?s?|relationship|portfolio|release|delivery|campaign|events?"
    r"|content|brand|growth|marketing|channel|key account|engagement|solutions?|category|office"
    r"|payroll|scrum|alliances?|deal desk|bid|proposal|tender|training|quality assurance"
    # Persona test 2026-11-03: "Policy Design Manager" (Anthropic) owns a policy, not a team,
    # and was told to a user as a people-management job. Same family as product / program.
    r"|(?:public )?policy(?: design)?|compliance|communications?|comms|government affairs|public affairs"
    r"|strategy|insights?|locali[sz]ation|documentation|knowledge|curriculum|learning|enablement"
    r"|revenue operations|editorial|trust (?:and|&) safety|integrity|incident|vendor|supplier|operations program) managers?\b",
    re.I,
)
# 门店产品专家 is a shop-floor sales title (persona test, 2026-11-03): 专家 names a grade only
# outside retail.
# 项目经理 / 产品经理 / 客户经理 ... run a thing, not a team (the Chinese twin of the list above).
SEN_FUNCTION_MANAGER_ZH = re.compile(r"(项目|产品|客户|销售|渠道|商务|市场|品牌|运营|采购|培训|大客户|解决方案|交付|质量|售前|售后|区域|门店)经理")
_SEN_RETAIL = re.compile(r"店|导购|门市|柜台")  # 静安大融城店, 门店, 旗舰店, 店员 ...
_SEN_MTS = re.compile(r"\bmembers? of technical staff\b|\bchief of staff\b", re.I)
_SEN_TEAM_LEAD = re.compile(r"团队负责人|组长|\bteam lead(er)?\b|\btech(nical)? lead\b", re.I)
_SEN_TOP_IC = re.compile(r"首席[一-鿿]{0,4}(科学家|专家|工程师|架构师|研究员|设计师)|\bchief (scientist|architect|engineer|researcher|designer)\b", re.I)
_SEN_DIRECTOR = re.compile(
    r"\b(director|directors|vp|svp|evp|avp|vice president|president|chief|ceo|cto|coo|cfo|cio|cmo|cxo"
    r"|general manager|head)\b|总监|总经理|副总裁|总裁|首席|合伙人|院长|所长|负责人",
    re.I,
)
_SEN_MANAGER = re.compile(r"\bmanagers?\b|\bmgr\b|\btlm\b|(研发|技术|工程|团队|部门|车间|中心)经理", re.I)
_SEN_LEAD = re.compile(r"\blead\b|\bleads\b|\bleader\b|主管", re.I)
_SEN_SUPERVISOR_IS_GRADE = re.compile(r"工程师|专员|算法|助理|技师|技术员")  # 工程师/主管: a grade option, not a job
_SEN_STAFF = re.compile(r"\bstaff\b|\bprincipal\b|\bdistinguished\b|\barchitects?\b|架构师", re.I)
_SEN_SENIOR = re.compile(r"\bsenior\b|\bsr\.?(?=\s)|\bsr\b|\bexpert\b|高级|资深|专家", re.I)
_SEN_JUNIOR = re.compile(
    r"\bjunior\b|\bjr\.?(?=\s)|\bjr\b|\bassociate\b|\bentry[- ]level\b|\bnew grad(uate)?s?\b|\bgraduates?\b"
    r"|\bearly careers?\b|初级|助理|校招|应届|新卒|毕业生",
    re.I,
)


_CJK_LATIN_SEAM = re.compile(r"(?<=[\u3400-\u9fff])(?=[A-Za-z])|(?<=[A-Za-z])(?=[\u3400-\u9fff])")


_SEN_IC_NOUN = re.compile(r"\b(engineer|scientist|researcher|architect)\b|工程师|研究员|科学家", re.I)


def seniority_from_title(title: str | None) -> str:
    """The level a job title names, one of SENIORITY_LEVELS; "unknown" when it names none.

    Rules in order of precedence, each measured against real titles: an internship is an
    internship whatever else it says; a team lead stays a lead even where 负责人 would read
    as director; a 首席科学家 or chief architect is a top individual contributor, not an
    executive; director-plus words beat manager, manager beats lead, staff / principal beat
    senior ("Senior Staff Engineer" is staff), senior beats junior."""
    # Space out Latin letters glued to CJK ("AI应用测试Leader"): Python counts a CJK character
    # as a word character, so \bleader\b never matched after 测试 (persona test, 2026-10-30).
    text = _CJK_LATIN_SEAM.sub(" ", title or "")
    text = _SEN_MTS.sub(" ", _SEN_FUNCTION_MANAGER.sub(" ", text))
    if _SEN_RETAIL.search(text):
        text = text.replace("专家", " ")
    if _SEN_INTERN.search(text):
        return "intern"
    if _SEN_TEAM_LEAD.search(text) and not _SEN_MANAGER.search(text):
        return "lead"  # 团队负责人 before 负责人 reads as director; a Tech Lead Manager is a manager
    if _SEN_TOP_IC.search(text):
        return "staff"
    # "Senior Staff Engineer, Test Director (R5446)": the rank word names the person's grade;
    # "Test Director" names a duty on the test range. An engineer graded staff or principal is
    # an individual contributor unless the title also says manager (persona test, 2026-11-16).
    if _SEN_DIRECTOR.search(text):
        if _SEN_STAFF.search(text) and _SEN_IC_NOUN.search(text) and not _SEN_MANAGER.search(text):
            return "staff"
        return "director"
    if _SEN_MANAGER.search(text):
        return "manager"
    if _SEN_LEAD.search(text):
        if ("主管" in text and not re.search(r"\blead", text, re.I) and _SEN_SUPERVISOR_IS_GRADE.search(text)
                and re.search(r"[/／、或]\s*主管|主管\s*[/／、或]", text)):
            pass  # "感知融合算法工程师/主管": an engineer posting with a supervisor grade
        else:
            return "lead"
    if _SEN_STAFF.search(text):
        return "staff"
    if _SEN_SENIOR.search(text):
        return "senior"
    if _SEN_JUNIOR.search(text):
        return "junior"
    return "unknown"


# What a description says about leading people, for titles that name no level (persona test,
# 2026-11-03: 福瑞泰克「测试策略岗」, duties "负责测试团队管理", was unknown and so absent from a
# management search, while "Policy Design Manager" was a manager on the word alone). Strict
# phrases only: "协助团队管理" or "experience leading a team is a plus" must not promote an
# individual-contributor posting.
_PEOPLE_MANAGEMENT = re.compile(
    r"(?<!协助)(?<!参与)(?<!配合)(?<!支持)负责[^，。；,;\n]{0,10}团队(?:的)?(?:日常)?(?:管理|搭建|建设|组建)"
    r"|(?<!协助)(?<!参与)(?<!配合)带领[一-鿿]{0,8}团队|(?<!协助)(?<!参与)管理[一-鿿]{0,6}团队"
    r"|组建(?:并)?(?:管理|带领)[一-鿿]{0,6}团队|直接下属|下属(?:的)?(?:培养|管理|考核)|团队(?:的)?绩效(?:管理|考核)"
    r"|\bdirect reports?\b|\byou(?:'|’| wi)ll (?:manage|lead|build and lead|hire and manage|grow and lead)\b[^.]{0,40}\bteam\b"
    r"|\bresponsible for (?:managing|leading|building|hiring and managing)\b[^.]{0,30}\bteam\b"
    r"|\bmanage a team of\b|\blead a team of\b|\bpeople manager\b",
    re.I,
)


def seniority_basis(title: str | None, description: str | None) -> dict:
    """{level, basis, quote}: the level and what it rests on, so an assistant quotes the reason
    instead of inventing one (persona test, 2026-11-04). basis is "title" (the title names the
    level), "description" (the title names none; quote is the posting's own words about leading
    a team) or "none" (unknown)."""
    level = seniority_from_title(title)
    if level != "unknown":
        return {"level": level, "basis": "title", "quote": None}
    m = _PEOPLE_MANAGEMENT.search(description or "") if description else None
    if m:
        text = description or ""
        lo = max(0, m.start() - 20)
        hi = min(len(text), m.end() + 20)
        return {"level": "manager", "basis": "description", "quote": re.sub(r"\s+", " ", text[lo:hi]).strip()}
    return {"level": "unknown", "basis": "none", "quote": None}


def seniority_for(title: str | None, description: str | None) -> str:
    """The level of a posting: the title's level when it names one, else "manager" when the
    description plainly gives the role a team to run, else "unknown". Title first, always: a
    description is boilerplate-heavy and only ever promotes a title that names nothing."""
    return seniority_basis(title, description)["level"]


def expand_seniority(values: list[str] | None) -> set[str] | None:
    """The set of levels a seniority filter keeps, aliases expanded; None means no filter.
    Values are not validated here (service.check_seniority refuses unknown ones)."""
    if not values:
        return None
    out: set[str] = set()
    for v in values:
        key = (v or "").strip().lower()
        out.update(SENIORITY_ALIASES.get(key, (key,)))
    return out


class RateLimited(RuntimeError):
    """HTTP 429 from the provider. Raised so callers can back off instead of retrying hot."""


class KeysExhausted(RateLimited):
    """No key can be made to work by waiting — the plan expired, ran out, or is invalid.

    A subclass so existing `except RateLimited` paths still stop the run, but callers that
    care can tell "back off" from "go renew the subscription". Telling an operator to
    re-run a batch that will fail identically forever is worse than failing loudly.
    """


_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def parse_json_object(content: str) -> dict:
    """Parse a model reply that should be one JSON object.

    Providers differ: DeepSeek honours `response_format=json_object` and returns bare
    JSON, while GLM (with thinking disabled) wraps it in a ```json fence. Strip the
    fence, then fall back to the first balanced-looking {...} span.
    """
    text = (content or "").strip()
    text = _JSON_FENCE_RE.sub("", text).strip()
    try:
        data = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("model did not return a JSON object")
    return data


class DeepSeekExtractor:
    """OpenAI-compatible backend (default DeepSeek). Cheap model for a simple task.

    `extract_with_usage` returns token usage so the rebuild can track spend and stop at a
    budget ceiling. `extract` (the Extractor-interface method) degrades to the heuristic on
    any failure so live ingest never breaks.
    """

    name = "deepseek"

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        jd_char_cap: int = 4000,
        *,
        max_tokens: int = 300,
        rf_max_tokens: int = 20,
        json_mode: bool = True,
        extra_body: dict | None = None,
    ):
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._cap = jd_char_cap
        self._max_tokens = max_tokens
        self._rf_max_tokens = rf_max_tokens
        self._json_mode = json_mode
        self._extra_body = dict(extra_body or {})
        self._fallback = HeuristicExtractor()
        self._client = None  # lazily-created pooled httpx.Client (keep-alive, thread-safe)

    def _payload(self, system: str, prompt: str, max_tokens: int) -> dict:
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": max_tokens,
            "stream": False,
            **self._extra_body,
        }
        if self._json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    @staticmethod
    def _provider_message(resp) -> str | None:
        try:
            return (resp.json().get("error") or {}).get("message")
        except Exception:
            return None

    def _call(self, payload: dict) -> dict:
        """POST once. Raises RateLimited on 429 so the caller can back off.

        Raises pricing.PeakHours, before anything is sent, while DeepSeek bills full price.
        Every paid DeepSeek call passes through here, so this is the lock itself; GLM
        overrides `_call` and is untouched (its plan is prepaid). `extract` turns the
        refusal into the free heuristic answer, stamped heuristic, for the paid pass later.
        """
        pricing.check()
        resp = self._http().post(self._url, json=payload)
        if resp.status_code == 429:
            raise RateLimited("HTTP 429 from provider")
        resp.raise_for_status()
        return resp.json()

    def _http(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(
                timeout=httpx.Timeout(90.0, connect=10.0),
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=64),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    def _prompt(self, job: JobRecord) -> str:
        return (
            f"Title: {job.title}\nLocation: {job.location or 'n/a'}\n\n"
            f"Description:\n{(job.description_raw or '')[: self._cap]}"
        )

    def extract_with_usage(self, job: JobRecord) -> tuple[ExtractionResult, int, int]:
        """Raises on API/parse failure so callers can retry/track. Returns (result, in, out).

        A posting with no JD never reaches the model: the answer would be guessed from the
        title, and it would cost money to guess. The heuristic result (no skills, ATS-sourced
        remote/salary) is returned instead, stamped as heuristic because that is who answered.
        """
        if not has_description(job):
            return self._fallback.extract(job), 0, 0
        body = self._call(
            self._payload(_DEEPSEEK_SYSTEM, self._prompt(job), self._max_tokens)
        )
        data = parse_json_object(body["choices"][0]["message"]["content"])
        usage = body.get("usage", {})
        result = self._to_result(data, job)
        return result, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))

    def _to_result(self, data: dict, job: JobRecord) -> ExtractionResult:
        remote = data.get("remote_policy", "unknown")
        if remote not in REMOTE_POLICIES:
            remote = "unknown"
        skills = canonicalize_skills(
            [str(s) for s in (data.get("skills") or []) if str(s).strip()]
        )
        # ATS structured comp wins if present; else the model's stated salary.
        smin = job.salary_min if job.salary_min is not None else data.get("salary_min")
        smax = job.salary_max if job.salary_max is not None else data.get("salary_max")
        scur = job.salary_currency or data.get("salary_currency")
        return ExtractionResult(
            skills=skills[:12], remote_policy=remote,
            salary_min=smin, salary_max=smax, salary_currency=scur,
            extractor=self.name,
        )

    def extract(self, job: JobRecord) -> ExtractionResult:
        try:
            result, _, _ = self.extract_with_usage(job)
            return result
        except Exception:
            return self._fallback.extract(job)

    def classify_role_family_with_usage(self, job: JobRecord) -> tuple[str, int, int]:
        """Return (role_family, prompt_tokens, completion_tokens). Raises on failure."""
        prompt = (
            f"Title: {job.title}\nLocation: {job.location or 'n/a'}\n\n"
            f"Description:\n{(job.description_raw or '')[: min(self._cap, 2500)]}"
        )
        body = self._call(
            self._payload(_DEEPSEEK_ROLE_FAMILY_SYSTEM, prompt, self._rf_max_tokens)
        )
        data = parse_json_object(body["choices"][0]["message"]["content"])
        label = str(data.get("role_family", "other")).strip().lower()
        if label not in ROLE_FAMILIES:
            label = "other"
        usage = body.get("usage", {})
        return label, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


def make_deepseek_extractor() -> "DeepSeekExtractor":
    if not config.DEEPSEEK_API_KEY:
        raise RuntimeError(
            "DEEPSEEK_API_KEY is not set. Add it to .env (see README) before extracting."
        )
    return DeepSeekExtractor(
        config.DEEPSEEK_API_KEY,
        config.DEEPSEEK_BASE_URL,
        config.DEEPSEEK_MODEL,
        config.EXTRACTION_JD_CHAR_CAP,
    )


class GLMExtractor(DeepSeekExtractor):
    """Zhipu GLM via the OpenAI-compatible *coding-plan* endpoint.

    Same wire protocol as DeepSeek, three provider-specific adjustments:
      * `thinking: {enabled, effort: low}` — the glm-5.3 family reasons before
        answering by default (~240 reasoning tokens on a task that needs none).
        `disabled` worked until 2026-08-31, when the endpoint began rejecting it
        (400/1210: only low/high/max allowed); effort:low measured 62 reasoning
        tokens. On any future 1210 the extractor drops the parameter entirely.
      * `max_tokens` ≥ 1024 — reasoning tokens are charged against max_tokens BEFORE any
        content is emitted, so a small cap returns an empty string rather than an error.
        The floor keeps extraction safe even if `thinking` is ever ignored.
      * no `response_format` — the coding endpoint accepts it, but with thinking off the
        reply can still arrive inside a ```json fence, so `parse_json_object` (which
        strips fences) is the real guarantee and the extra prompt tokens buy nothing.

    Cash cost is zero: tokens are metered by the prepaid coding plan, not billed per call.
    Rows written by this backend are stamped `extraction_source='glm'` — never 'deepseek'.

    Accepts one key or a try-order list. Coding-plan quotas are per-key, so when the
    active key is spent (HTTP 429 / provider code 1310) or invalid (HTTP 401) the
    extractor hot-swaps to the next key mid-run and retries the same request; only when
    every key is dead does it raise `RateLimited`, which lands the resumable rebuild on
    its normal breakpoint. A plain 429 (transient rate limit, not 1310) never rotates —
    that is what the caller's backoff is for.
    """

    name = "glm"

    def __init__(
        self, api_key: str | list, base_url: str, model: str, jd_char_cap: int = 4000
    ):
        # Normalise to (key, base_url, model) triples: keys are NOT interchangeable —
        # a coding-plan key and a token-billed resource-pack key live on different
        # endpoints and cover different models, so each entry carries its own pair.
        # Accepted inputs: one key string, a list of key strings (all sharing the
        # constructor's base_url/model), or a list of (key, base_url, model) triples
        # (e.g. config.ZhipuKey) with falsy members falling back to the constructor's.
        entries: list[tuple[str, str, str]] = []
        items = [api_key] if isinstance(api_key, str) else list(api_key)
        for item in items:
            if isinstance(item, str):
                k, b, m = item, base_url, model
            else:
                k, b, m = item
            if k and k.strip():
                entries.append((k.strip(), (b or base_url), (m or model)))
        if not entries:
            raise RuntimeError("GLMExtractor needs at least one API key")
        self._keys = entries
        self._key_idx = 0
        self._key_lock = threading.Lock()
        k0, b0, m0 = entries[0]
        super().__init__(
            k0,
            b0,
            m0,
            jd_char_cap,
            max_tokens=1024,
            rf_max_tokens=1024,
            json_mode=False,
            # 2026-08-31: the coding endpoint stopped accepting {"type": "disabled"}
            # (HTTP 400, code 1210 — "不支持关闭思考，请使用 low、high 或 max").
            # effort:low measured 62 reasoning tokens vs 78 with thinking omitted.
            # If the provider changes the contract again, _call self-heals by dropping
            # the parameter entirely on the first 1210 — omission is always accepted.
            extra_body={"thinking": {"type": "enabled", "effort": "low"}},
        )

    @staticmethod
    def _provider_code(resp) -> str:
        """Zhipu error codes arrive either top-level or under `error`."""
        try:
            body = resp.json()
        except Exception:
            return ""
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        return str(err.get("code", ""))

    def _rotate_from(self, failed_idx: int) -> bool:
        """Swap to the next key (and ITS endpoint+model). True = retry is worthwhile."""
        with self._key_lock:
            if failed_idx != self._key_idx:
                return True  # another worker already rotated; just retry on the new key
            if self._key_idx + 1 >= len(self._keys):
                return False
            self._key_idx += 1
            key, base, model = self._keys[self._key_idx]
            self._api_key = key
            self._url = base.rstrip("/") + "/chat/completions"
            self._model = model
            # Abandon (do not close) the old client: other workers may be mid-request
            # on it. At most len(keys) clients ever exist, so the leak is bounded.
            self._client = None
            return True

    def _http(self):
        client = self._client
        if client is None:
            with self._key_lock:
                client = super()._http()
        return client

    def _call(self, payload: dict) -> dict:
        stripped_thinking = False
        for _ in range(len(self._keys) + 2):
            idx = self._key_idx
            # The retried request must name the CURRENT key's model — payloads are
            # built before _call, so after a rotation the model may have changed.
            if payload.get("model") != self._model:
                payload = {**payload, "model": self._model}
            resp = self._http().post(self._url, json=payload)
            if (
                resp.status_code == 400
                and not stripped_thinking
                and "thinking" in payload
                and self._provider_code(resp) == "1210"
            ):
                # The provider changed the thinking-parameter contract (again). Drop
                # the parameter — omission is always accepted — and stop sending it
                # for the rest of this extractor's life.
                stripped_thinking = True
                self._extra_body.pop("thinking", None)
                payload = {k: v for k, v in payload.items() if k != "thinking"}
                continue
            if resp.status_code in (401, 429):
                code = self._provider_code(resp)
                # Dead-key signals seen live: 401 invalid; 1310 quota exhausted; 1113
                # "no resource pack" — a key whose pack is fully consumed FLIPS from
                # 1310 to 1113 mid-run (observed 2026-08-31 on key #3), so both mean
                # "rotate", not "back off". 1309 is the subscription EXPIRING rather
                # than running out (observed 2026-09-20 on keys #1 and #2); it arrives
                # as HTTP 429, so without this it was reported as rate limiting and the
                # run told the operator to "just re-run" something that can never
                # succeed until the plan is renewed.
                key_dead = resp.status_code == 401 or code in ("1310", "1113", "1309")
                if key_dead:
                    if self._rotate_from(idx):
                        continue
                    raise KeysExhausted(
                        "every configured GLM key is dead: "
                        f"HTTP {resp.status_code}, code {code or 'n/a'} — "
                        f"{self._provider_message(resp) or 'no message from provider'}"
                    )
                raise RateLimited(f"HTTP 429 from provider (code {code or 'n/a'})")
            resp.raise_for_status()
            return resp.json()
        raise RateLimited("GLM key rotation exceeded its retry budget")


def make_glm_extractor(model: str | None = None) -> "GLMExtractor":
    if not config.ZHIPU_API_KEY:
        raise RuntimeError(
            "ZHIPU_API_KEY is not set. Add it to .env (see README) before extracting."
        )
    entries = config.zhipu_api_keys()
    if model:  # an explicit model override applies to the primary key only; numbered
        # slots keep their own ZHIPU_API_KEY_N_MODEL — their packs cover what they cover.
        entries = [entries[0]._replace(model=model)] + entries[1:]
    return GLMExtractor(
        entries,
        config.GLM_BASE_URL,
        model or config.GLM_MODEL,
        config.EXTRACTION_JD_CHAR_CAP,
    )


# Backends that write real LLM-quality extraction. A row already stamped with any of
# these is NOT re-extracted by another one — glm and deepseek must not churn each other.
LLM_SOURCES = ("deepseek", "glm", "anthropic")


def make_llm_extractor(backend: str = "deepseek", model: str | None = None):
    """Factory used by the rebuild pipeline. Returns (extractor, source_label)."""
    b = (backend or "deepseek").lower()
    if b == "deepseek":
        return make_deepseek_extractor()
    if b in ("glm", "glm-flash", "glm-5.3", "glm-5.3-flash"):
        if model is None and b not in ("glm",):
            model = {"glm-flash": "glm-5.3-flash"}.get(b, b)
        return make_glm_extractor(model)
    raise RuntimeError(f"unknown extraction backend: {backend!r}")


def get_extractor() -> Extractor:
    """Select the extractor from config.

    `auto` prefers GLM: its tokens come out of a prepaid coding plan, so live ingest
    costs no cash, whereas DeepSeek bills per call — an unattended `ohp ingest` should
    never quietly start spending. Falls through to DeepSeek, then Anthropic, then the
    offline heuristic. Every LLM path degrades to the heuristic on failure (including a
    spent quota), so ingestion never breaks on the extractor.
    """
    choice = (config.EXTRACTOR or "auto").lower()
    if choice == "heuristic":
        return HeuristicExtractor()
    if choice in ("glm", "auto") and config.ZHIPU_API_KEY:
        try:
            return make_glm_extractor()
        except Exception:
            pass
    if choice in ("deepseek", "auto") and config.DEEPSEEK_API_KEY:
        try:
            return make_deepseek_extractor()
        except Exception:
            pass
    if choice in ("anthropic", "auto") and config.ANTHROPIC_API_KEY:
        try:
            return AnthropicExtractor(config.ANTHROPIC_API_KEY, config.EXTRACTION_MODEL)
        except Exception:
            return HeuristicExtractor()
    return HeuristicExtractor()


# --- hiring requirements from the posting text (reports/110) ------------------------------
# What a new graduate asks first ("can I apply with a master's and no full-time job?") was
# not answerable from the index: three of ten simulated seekers asked it (reports/107) and the
# Zhihu complaints put degree thresholds second by weight (reports/108). These are read from
# the title and description at query time with fixed rules, like seniority: free, nothing
# stored, and "unknown" whenever the text does not say. A degree or a number of years named
# only as a preference ("硕士优先", "PhD preferred") is not a requirement.
DEGREE_LEVELS = ("associate", "bachelor", "master", "phd")
# BS / MS count when they sit in a list of degrees ("BS, MS, or PhD", "BS/MS/PhD") or before
# "degree" / "in" / "required"; a list read as PhD only once (persona night 2026-11-18, high).
_DEGREE_PATTERNS = (
    ("phd", re.compile(r"博士|\bph\.?\s?d\b|\bdoctora(te|l)\b", re.I)),
    ("master", re.compile(r"硕士|研究生|\bmaster['’]?s\b|\bm\.?s\b(?=\.?\s*(?:,|/|\bor\b|\band\b|degree|\bin\b|required|\())|\bmsc\b", re.I)),
    ("bachelor", re.compile(r"本科|学士|\bbachelor['’]?s\b|\bb\.?s\b(?=\.?\s*(?:,|/|\bor\b|\band\b|degree|\bin\b|required|\())|\bbsc\b|\bundergraduate\b", re.I)),
    ("associate", re.compile(r"大专|专科|\bassociate'?s? degree\b", re.I)),
)
# The preference word must sit in the same clause: "硕士及以上学历，博士优先" requires a master's.
_PREFERENCE_AFTER = re.compile(r"^[^，,。.;；\n]{0,40}?(优先|加分|更佳|preferred|a plus|is a plus|bonus|nice to have|desired)", re.I)
_PREFERENCE_BEFORE = re.compile(r"(preferred|ideally|bonus|nice to have|plus)[^，,.。;；\n]{0,25}$", re.I)
# Up to 24 characters inside one clause between the years and 经验: "3年以上机器人或强化学习相关领域的研发经验"
# is 17 (persona run 2026-11-02 read it as no requirement); a comma ends the clause.
# Up to 60 characters when the clause lists fields with 、: "3年以上自动驾驶、人工智能、机器人、智能网联
# 或相关科技行业产品经理、解决方案架构师、战略规划或售前技术支持经验" is 52 (persona night 2026-11-19
# read it as no requirement). A number right after "1." or "1.5" is a decimal or a list item,
# never years on its own: "1.5年" read as 5 (see _strip_list_numbers for the list case).
_YEARS_ZH = re.compile(r"(?<![\d.．])(\d{1,2})(?:[.．]\d)?\s*(?:[-–—－~～〜至到]\s*\d{1,2}\s*)?年(?:以上|及以上)?[^。；;，,\n]{0,60}?(?:工作|相关|行业|开发|研发)?经验")
_LIST_ITEM = re.compile(r"^\s*(\d{1,2})\s*[.．、)）]", re.M)
_ITEM_THEN_NUMBER = re.compile(r"^(\s*)(\d{1,2})[.．](?=\d+\s*(?:[-–—－~～〜至到]\s*\d+\s*)?年)", re.M)


def _strip_list_numbers(text: str) -> str:
    """"1.5年以上...经验" in a list whose next item is "2." is item 1, five years (理想汽车, persona
    night 2026-11-19 read 3 from the clause after it). Only when a neighbouring item number
    exists; a lone "1.5年" stays one and a half years."""
    items = {int(m.group(1)) for m in _LIST_ITEM.finditer(text)}

    def _fix(m: re.Match) -> str:
        n = int(m.group(2))
        return m.group(1) if (n + 1 in items or n - 1 in items) else m.group(0)
    return _ITEM_THEN_NUMBER.sub(_fix, text)
_YEARS_ZH_AFTER = re.compile(r"经验\s*(\d{1,2})\s*年")
# "8–10+ years", "8 to 10 years": the range starts at the first number (read_board persona
# 2026-11-17 got 10 from an en dash). Hyphen, en dash, em dash, tilde and "to" all join a range.
_YEARS_EN = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:[-–—~～]|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b[^.\n]{0,40}?experience", re.I)
_NO_EXPERIENCE = re.compile(r"经验不限|不限经验|无需经验|应届|\bno (prior )?experience (required|needed)\b|\bnew grad", re.I)
_CAMPUS = re.compile(r"校招|校园招聘|应届|\b20\d\d\s*届|届毕业生|\bnew grad(uate)?s?\b|\bgraduate (program|programme|scheme)\b|\bcampus\b|\buniversity grad", re.I)
_INTERN = re.compile(r"实习|\binterns?(hip)?\b|\bco-?op\b", re.I)
# Years of managing people are not the years of experience a posting asks for: "2年以上智驾行业
# 相关工作经验，1年以上团队管理经验" asks for 2 (persona run 2026-10-30 read it as 1).
# Managing a project, a product or a process is not managing people: "5年以上...产品或项目管理经验"
# asks for five years (驭势, persona night 2026-11-19 read it as no requirement).
_MANAGEMENT_YEARS = re.compile(
    r"(?<!项目)(?<!产品)(?<!质量)(?<!流程)(?<!供应链)(?<!需求)(?<!版本)(?<!配置)(?<!周期)(?<!风险)(?<!数据)(?<!交付)管理"
    r"|带团队|带人|团队管理|(?<!project )(?<!product )(?<!program )(?<!programme )\bmanag|\bleadership\b|\bleading\b|\bpeople\b|\bsupervis", re.I)
# "校招运营专家", "校园招聘专员": the campus word names the job's function (an HR role that runs
# campus hiring), not a campus-hire track.
_CAMPUS_AS_FUNCTION = re.compile(r"(校招|校园招聘|campus recruit\w*)\s*[-_/]?\s*(运营|专员|专家|经理|主管|负责人|招聘|hr|bp|项目|coordinator|lead|manager|specialist|partner)", re.I)


# "from new graduates to domain experts" describes a team, not who may apply (Skild AI's
# boilerplate on every posting, 2026-10-26 snapshot).
_RANGE_FROM = re.compile(r"\bfrom\s+$", re.I)
_RANGE_TO = re.compile(r"^\w*\s+to\b", re.I)


def _invites(pat: re.Pattern, text: str) -> bool:
    return any(not (_RANGE_FROM.search(text[max(0, m.start() - 8):m.start()]) and _RANGE_TO.match(text[m.end():m.end() + 12]))
               for m in pat.finditer(text))


# A whole section can be a preference: Anthropic lists "5+ years of experience in policy
# development" under a "Preferred qualifications" heading, and the clause itself carries no
# preference word (persona night 2026-11-09 read it as min_years 5). A heading is a short line;
# a preferred section runs until the next heading of any kind.
_PREF_HEADING = re.compile(
    r"^\s*(preferred|bonus|nice[- ]to[- ]haves?|strong candidates (may|might) also|it would be (great|nice)|"
    r"pluses|additional (preferred )?qualifications|desired (qualifications|skills|experience)|"
    r"加分项|加分条件|优先条件|优先考虑)", re.I)
_ANY_HEADING = re.compile(
    r"qualifications|requirements|responsibilit|about|logistics|benefits|compensation|what (you|we)|"
    r"you (will|may|have|should)|who you are|the role|location|salary|任职|岗位|职位|职责|要求|福利|关于|我们", re.I)


def _preferred_spans(text: str) -> list[tuple[int, int]]:
    spans, start, pos = [], None, 0
    for line in text.split("\n"):
        stripped = line.strip()
        heading = 0 < len(stripped) <= 70 and not stripped.endswith((".", "。"))
        if heading and _PREF_HEADING.match(stripped):
            if start is None:
                start = pos
        elif heading and start is not None and _ANY_HEADING.search(stripped):
            spans.append((start, pos))
            start = None
        pos += len(line) + 1
    if start is not None:
        spans.append((start, len(text)))
    return spans


def _is_preference(text: str, start: int, end: int, spans: list[tuple[int, int]] | None = None) -> bool:
    if spans and any(a <= start < b for a, b in spans):
        return True
    return bool(_PREFERENCE_AFTER.match(text[end:end + 60]) or _PREFERENCE_BEFORE.search(text[max(0, start - 40):start]))


# --- visa sponsorship as the posting states it (reports/124) ------------------------------
# An overseas seeker's first question is whether the employer will sponsor a work visa. Only
# the posting's own sentence counts: offered, not_offered, or None when it says nothing. The
# sentence is returned with the label so a reader sees the wording ("we do sponsor visas,
# but not for every role") instead of trusting a label. "Executive sponsor", a company-paid
# 401(k) and "export licence sponsorship" are not about visas and are skipped.
_VISA_HIT = re.compile(r"sponsor\w*|authori[sz](?:ation|ed) to work|签证|工作许可|\bh-?1-?b\b|\bu\.?s\.? citizen|\bu\.?s\.? person|security clearance|secret clearance", re.I)
_VISA_CONTEXT = re.compile(r"visa|\bh-?1-?b\b|work (authori[sz]ation|permit|rights)|immigration|employment (visa|authori)|"
                           r"authori[sz](?:ed|ation) to work|right to work|citizen|u\.?s\.? person|clearance|签证|工作许可", re.I)
_NOT_VISA = re.compile(r"export licen|executive (technical )?sponsor|sponsorship program|(company|employer|state|nation-state|ceo)[- ]sponsor(?:e)d|"
                       r"sponsor(?:e)d (by|from|event|health|401|benefit|group|retirement)|c-suite|exec sponsor|customer executive", re.I)
_VISA_NO = re.compile(
    r"\b(not|unable|cannot|can't|can not|won't|will not|don't|do not|does not|doesn't|aren't|isn't|no longer|never)\b[^.;\n]{0,50}"
    r"(sponsor|support visa|offer visa|provide visa|visa transfer)|sponsorship (is |are )?(currently )?not (available|offered|provided|possible)|"
    r"\bno (h-?1-?b |visa |employment |work )*sponsorship|not eligible for (visa |employment )?sponsorship|"
    r"(without|not requir\w*|doesn't require|does not require|no need for)[^.;\n]{0,40}sponsorship|"
    r"must be (a )?(u\.?s\.?|us) (citizen|person)|"
    # "Applicants must have current authorization to work in the United States": only people
    # who already hold the right qualify. A plain "must be authorized to work" is left alone;
    # sponsoring employers write that too, meaning authorised by the start date.
    r"\b(must|need to|required to|should)\s+(already\s+)?(have|hold|possess)\s+(a\s+)?(current|existing|present|valid)\s+([\w.]+\s+){0,3}authori[sz]ation to work|"
    r"\bmust\s+(already\s+|currently\s+)+be\s+(legally\s+)?authori[sz]ed to work|(u\.?s\.?|us) citizenship (is )?required|requires? (an )?(active )?(security|secret|ts/sci) clearance|"
    r"不提供(工作)?签证|不办理(工作)?签证|不支持(工作)?签证|无法办理(工作)?签证", re.I)
# "we aren't able to successfully sponsor visas for every role": a caveat, not a refusal.
_VISA_NO_CAVEAT = re.compile(r"^[^.;\n]{0,30}(for every|for all|in every|in all cases|for each)", re.I)
_VISA_YES = re.compile(
    r"\b(we|will|can|able to|do|does|may|happy to|glad to)\b[^.;\n]{0,25}(sponsor|provide visa|offer visa|support visa)|"
    r"(visa|employment|work) sponsorship (is |may be )?(available|offered|provided|support)|sponsorship (is )?available|"
    r"(relocation|immigration)[^.;\n]{0,25}(visa|permit) sponsorship|with visa sponsorship|sponsorship support|"
    r"提供(工作)?签证|办理(工作)?签证|协助办理签证|可办理签证", re.I)


# A sentence ends at . ! ? ; or a line break, but not inside "U.S." / "U.K.".
_SENTENCE_END = re.compile(r"(?<!\bU\.S)(?<!\bU\.K)(?<!\bU)(?<!\be\.g)(?<!\bi\.e)[.!?;。；！？](?=\s|$)|\n")


def _visa_window(text: str, start: int, end: int) -> str:
    """The sentence holding the hit: the posting's own words, whole."""
    lo = 0
    for m in _SENTENCE_END.finditer(text, 0, start):
        lo = m.end()
    m = _SENTENCE_END.search(text, end)
    hi = m.end() if m else len(text)
    # Keep a caveat that follows in the next sentence: "We do sponsor visas! However, we
    # aren't able to ... for every role" must not read as an unconditional yes.
    nxt = re.match(r"\s*(however|but|that said|please note|note:|不过|但)", text[hi:hi + 20], re.I)
    if nxt:
        m2 = _SENTENCE_END.search(text, hi + nxt.end())
        hi = m2.end() if m2 else len(text)
    return text[lo:hi]


def visa_sponsorship_from_text(text: str | None) -> tuple[str | None, str | None]:
    """("offered" | "not_offered" | None, the posting's own sentence or None)."""
    if not text:
        return None, None
    yes = no = None
    for m in _VISA_HIT.finditer(text):
        win = _visa_window(text, m.start(), m.end())
        if not _VISA_CONTEXT.search(win) or _NOT_VISA.search(win):
            continue
        for n in _VISA_NO.finditer(win):
            if not _VISA_NO_CAVEAT.match(win[n.end():]):
                no = no or win
                break
        if _VISA_YES.search(win):
            yes = yes or win
    found, sentence = ("not_offered", no) if no else (("offered", yes) if yes else (None, None))
    if sentence is None:
        return None, None
    quote = re.sub(r"\s+", " ", sentence).strip(" •-*·")
    return found, (quote[:300] + "…") if len(quote) > 300 else quote


# Between two year counts, these words mean the posting offers a choice ("本科5年以上或硕士3年以上",
# "BS with 5+ years or MS with 3+"): the smaller count is what a candidate can come in with.
_YEARS_ALTERNATIVE = re.compile(r"或|或者|\bor\b|本科|硕士|博士|研究生|学士|bachelor|master|ph\.?d|\b[bm]\.?s\.?\b", re.I)


def _years_asked(text: str, found: list[tuple[int, int, int]]) -> int:
    """Several year counts in one posting are all asked for ("5年以上座舱产品交付经验，3年以上海外
    市场经验" needs five; persona night 2026-11-19 read three), so the largest one is the bar,
    unless the text between two of them offers a choice, then the smallest."""
    found = sorted(found)
    for (_, end, _), (start, _, _) in zip(found, found[1:]):
        if _YEARS_ALTERNATIVE.search(text[end:start]):
            return min(n for _, _, n in found)
    return max(n for _, _, n in found)


def requirements_from_text(title: str | None, description: str | None) -> dict:
    """{min_degree, min_years, hire_track, entry_level} as the posting itself states them.

    min_degree: the lowest degree the text requires (associate | bachelor | master | phd), or
    None when it names none or only prefers one. min_years: the smallest number of years of
    experience it asks for, 0 when it says none is needed, None when it does not say.
    hire_track: campus (校招 / 应届 / new grad) | intern | experienced (asks for 1+ years) |
    unknown. entry_level: True when a new graduate is plainly in scope (campus, intern, or no
    experience required), False only when the text asks for experience, None otherwise."""
    title = title or ""
    text = f"{title}\n{description or ''}"
    spans = _preferred_spans(text)
    required = []
    for level, pat in _DEGREE_PATTERNS:
        for m in pat.finditer(text):
            if not _is_preference(text, m.start(), m.end(), spans):
                required.append(level)
                break
    min_degree = min(required, key=DEGREE_LEVELS.index) if required else None

    years = []
    text = _strip_list_numbers(text)
    spans = _preferred_spans(text)
    for pat in (_YEARS_ZH, _YEARS_ZH_AFTER, _YEARS_EN):
        for m in pat.finditer(text):
            if _is_preference(text, m.start(), m.end(), spans):
                continue
            if _MANAGEMENT_YEARS.search(m.group(0)):
                continue
            n = int(m.group(1))
            if 0 <= n <= 20:
                years.append((m.start(), m.end(), n))
    no_exp = _invites(_NO_EXPERIENCE, text)
    min_years = 0 if no_exp and not years else (_years_asked(text, years) if years else None)

    campus_title = bool(_CAMPUS.search(title)) and not _CAMPUS_AS_FUNCTION.search(title)
    if _INTERN.search(title):
        track = "intern"
    elif campus_title or (_invites(_CAMPUS, text) and not years and not _CAMPUS_AS_FUNCTION.search(title)):
        track = "campus"
    elif min_years and min_years >= 1:
        track = "experienced"
    else:
        track = "unknown"
    if track in ("campus", "intern") or min_years == 0:
        entry = True
    elif track == "experienced":
        entry = False
    elif seniority_from_title(title) in ("intern", "junior"):
        # A junior / 初级 title with no years stated: the same rule the entry_level filter
        # uses, so a row it returns never reads entry_level: null (persona run 2026-10-30).
        entry = True
    else:
        entry = None
    visa, visa_quote = visa_sponsorship_from_text(description)
    return {"min_degree": min_degree, "min_years": min_years, "hire_track": track, "entry_level": entry,
            "visa_sponsorship": visa, "visa_quote": visa_quote}

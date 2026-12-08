<!-- mcp-name: io.github.gzchenhao/openhire -->

<p align="right"><b>English</b> · <a href="https://github.com/gzchenhao/openhire/blob/main/README.zh-CN.md">简体中文</a></p>

# OpenHire · 开聘

> **Companies screen you with AI. Screen them back.**
>
> **Let your AI assistant find jobs straight from employers' own systems. Your résumé never reaches us.** Is the job still open? Is the company real? Check both before you apply.

[![GitHub stars](https://img.shields.io/github/stars/gzchenhao/openhire?style=flat&color=E3B341)](https://github.com/gzchenhao/openhire/stargazers) ![MCP 1.0](https://img.shields.io/badge/MCP-1.0-58A6FF) ![privacy: local-first](https://img.shields.io/badge/privacy-local--first-3FB950) ![python ≥ 3.11](https://img.shields.io/badge/python-%E2%89%A5%203.11-C9D1D9) ![license: MIT](https://img.shields.io/badge/license-MIT-C9D1D9) ![223 employers hiring](https://img.shields.io/badge/employers%20hiring-223-E3B341) [![OpenHire on Glama](https://glama.ai/mcp/servers/gzchenhao/openhire/badges/score.svg)](https://glama.ai/mcp/servers/gzchenhao/openhire)

**OpenHire is a job-search command pack that brings its own data.** Eight commands for your AI assistant (ChatGPT, Claude, 豆包 Doubao, DeepSeek, Cursor, 腾讯 WorkBuddy): find postings, check one before you apply, see how it fits your CV, tailor the CV, follow what you applied to, prepare the interview, look at pay.

Other packs help you rewrite a CV. This one first tells you whether the posting is still there, how long it has been up, and what the employer published and took down in the last 30 days. Every answer is read from the employer's own hiring system, with the employer's own dates: 223 employers and 28,404 live postings on the 2026-12-08 index ([numbers.json](https://gzchenhao.github.io/openhire/numbers.json)), re-read every week. No account, no signup, no résumé upload.

<p align="center"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/posting-check-en.png" alt="A posting check: status live, 76 days up, the employer's last 30 days, stated pay beside comparable postings" width="660"></p>
<p align="center"><sub><b>The posting check</b> (<code>job-check</code>, or just ask "is this job still open?"). A real posting on the 2026-11-30 index; three more sections follow: what it asks for, what to confirm before you apply, and what nobody can see. Facts with dates, never a verdict.</sub></p>

> **Employers:** your postings are in this index because your own careers page serves them publicly. [Claim your company](#for-employers-claim-your-tenant), free, and say in your own words why a role has been open for long, or ask to be removed and we will, without arguing.

## Eight commands

| Command | You say | What you get |
|---|---|---|
| `job-setup` | "I'm starting a job search" | It asks your target once, registers a watch on employers' own systems, and shows the first five postings |
| `job-scan` | "Anything new?" | What employers published since your last check, at most five at a time, with the employer's real posting date |
| `job-check` | "Is this job still open?" | The posting check above, then the company checks: domain age, registration, sanctions lists, scam wording |
| `job-fit` | "Do I fit?" | An evidence table: each requirement in the posting's own words beside the line of your CV that shows it. No score |
| `job-tailor` | "Tailor my CV to this one" | Your real CV reordered and reworded for one posting, nothing invented, exported as a one-page web page that prints to PDF |
| `job-track` | "I applied and heard nothing" | Which of your applications were taken down, so you can stop waiting, and a dashboard page built on your machine |
| `job-interview` | "Prepare me for the interview" | True STAR stories from your CV, and a brief on the posting and the employer's recent hiring |
| `job-pay` | "What does it pay?" | What the employer states, beside what comparable live postings state. Published ranges, not offers |

In Claude Code they are slash commands (`/openhire:job-check`). In other assistants that load skills, `npx skills add gzchenhao/openhire` adds the same eight. Everywhere else, say the sentence in the middle column: the tools behind the commands work in every MCP client.

Your CV is a file in your own folder (`cv.md`), read by your own assistant. OpenHire's tools only ever receive a job id, a company name or search filters; an argument named `resume` or `cv` is refused, and CI pins it.

<a id="quickstart--under-a-minute"></a>

## Install: pick one

**1. Claude Code: two commands, and you have the eight commands and the tools**

```
/plugin marketplace add gzchenhao/openhire
/plugin install openhire@openhire
```

Then `/openhire:job-setup`. Needs [uv](https://docs.astral.sh/uv/) on your PATH.

**2. Nothing to install: give your assistant one address**

Add an MCP server of type streamable HTTP at `https://openhire-vlny.onrender.com/mcp`, no token. In ChatGPT (paid plans): Settings → Connectors → Advanced → Developer mode → Create. This hosted copy is a free instance: the first request after a quiet spell can take up to a minute, and watches and noted postings kept there are wiped at each redeploy. It sees only tool arguments, never a résumé ([privacy policy](https://github.com/gzchenhao/openhire/blob/main/docs/PRIVACY.md) §3).

**3. On your own machine: any MCP client (recommended, nothing of a search reaches us)**

```json
{ "mcpServers": { "openhire": { "command": "uvx", "args": ["openhire@latest", "serve"] } } }
```

Needs [uv](https://docs.astral.sh/uv/). The server downloads the public index (about 50 MB) by itself on first start. On Claude Desktop, download [`openhire-0.9.10.mcpb`](https://github.com/gzchenhao/openhire/releases/latest) and double-click it: no terminal, no Python. On Cursor: [![Install MCP Server in Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/install-mcp?name=openhire&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJvcGVuaGlyZUBsYXRlc3QiLCJzZXJ2ZSJdfQ==)

Not sure which steps are yours? The [connect guide](https://gzchenhao.github.io/openhire/connect.html) asks which assistant you use (ChatGPT, Claude, 豆包, DeepSeek, Cursor, 腾讯 WorkBuddy, VS Code) and shows only that one's steps. Every client's configuration is in the [reference](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md#works-with).

**Or paste this one block and let the assistant do the install and the first search.** The check in the middle matters: an assistant that has just added a server usually cannot use it until it restarts, and left alone it will fake the result with a web search.

```text
Install an MCP server for me: name openhire, command uvx openhire@latest serve. If uv is missing on this machine, install uv first.

Then check: can you call openhire's tools right now (search_jobs, for example)?
- If yes, go straight on to the job-search task below.
- If not (a restart or a new chat is needed to load it), stop and tell me how to restart. Do not substitute a web search or anything else. I will paste this whole block again after restarting.
- If you cannot install software from this window at all (a plain chat window, for example), stop and tell me how to add an MCP server in your own settings: type HTTP (streamable HTTP), URL https://openhire-vlny.onrender.com/mcp , no token. If you are not sure where the menu is, say so; do not make up menu names. I will paste this whole block again in a new chat once it is added.

Job-search task. About me: [city], looking for [role, e.g. AI product manager / perception / robotics operations], [N] years, skills [3 to 5], not interested in [what to exclude].
1. Search OpenHire for matching live postings: company, location, original posting date, days open and apply link, newest first.
2. List the postings that have been open unusually long separately, without concluding they are no longer hiring.
3. For employers it cannot find, use the portal directory to tell me where their careers pages are.
4. Register this intent as a watch; when I say "check", tell me what is new.
5. When I pick one, run the employer check on it.

My résumé stays on my machine; never send it to any server. I apply by clicking the links myself.
```

**If a check saved you from waiting on a posting that was already taken down, [give the repo a star](https://github.com/gzchenhao/openhire): that is how the next job seeker finds it.**

## What it looks like

<table>
<tr>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/dashboard-en.png" alt="A local dashboard page: postings applied to with closed and live status, and watches with what is new"></td>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/cv-en.png" alt="A one-page CV exported from the template, ready to print to PDF"></td>
</tr>
<tr>
<td valign="top"><sub><b>The dashboard</b> (<code>job-track</code>, or <code>ohp dashboard</code>): which postings you applied to are still up, which were taken down, and what is new on your watches. One file on your machine, uploaded nowhere. A demo fingerprint; the postings and dates are real, from the 2026-11-30 index.</sub></td>
<td valign="top"><sub><b>The tailored CV</b> (<code>job-tailor</code>): your assistant fills a bundled template from your own <code>cv.md</code> and you print it to PDF. OpenHire never receives it: your own assistant reads the file, and no tool takes a CV. Sample content, a fictional person.</sub></td>
</tr>
</table>

## Why not let the AI search the web?

A web search is one photo, and often an old one: a search engine shows the page as it last fetched it, which may be yesterday or months ago. Found in a search does not mean still open today. OpenHire is a recording: each week it reads every employer's own system and notes when a posting appeared, each week it was still there, and when it was taken down. So it answers what a search cannot: how long has this been open, is the one you applied to still there, what is new this week.

It tells you whether the posting is still there, never whether the employer read you: no index can see an inbox.

## Three things OpenHire never does

1. **No résumé, ever.** Your résumé never reaches us. Only an anonymous, client-generated fingerprint and a job id ever cross the wire; the protocol has no résumé field, an extra `resume` argument is refused, and CI pins it. Three commands (`job-fit`, `job-tailor`, `job-interview`) have your own assistant read your CV. A cloud assistant processes what it reads under its own privacy settings, and the commands say so before the first read. OpenHire still receives nothing.
2. **Never applies for you.** It hands you the employer's own apply page and never submits anything to any ATS. Even our own tests only GET the form once and stop.
3. **No tracking.** No analytics, no view counting, no telemetry. The server keeps one anonymous authorization record (fingerprint + job id) and nothing about who you are; the index itself runs on your machine.

One more that is locked the same way: ranking cannot be bought. It is a pure function of (match, freshness), and a test freezes the signature.

## What to say to it

No tool names needed; plain sentences work:

```text
Find perception roles in Shanghai with their original posting dates
Before I apply, check this posting: <company> <title>
Which of the postings I applied to have closed, so I can stop waiting?
Watch OKX's careers page and tell me when something new appears
Add https://jobs.lever.co/<company> to my index and keep it refreshed
Which embodied-AI employers post on Feishu? Give me their careers pages
I graduate in 2027; find robotics roles open to new grads and say what degree each asks for
Do not let me mass-apply: pick 10 autonomous-driving roles worth a careful application and say why the rest were dropped
What do senior perception roles in autonomous driving pay, in USD?
Which HR and recruiting roles are open at robotics companies? Company, city and posting date
```

- **New graduates:** say your graduation year. The assistant keeps only postings that say campus hiring, internship or no experience required, and every result states the lowest degree and the fewest years the posting requires, from its own words (1084 such live postings on the 2026-12-08 index).
- **Work visas:** every result carries what the posting itself says about sponsorship, quoted, or says that the posting does not say.
- **HR and recruiting roles** have their own family, so a recruiter can search their own market.
- **Mainland China without a proxy:** when GitHub is unreachable the index downloads from a mirror on CNB (Tencent) by itself, same file, same checks.
- **A free job-search checklist**, from target to offer, with the official addresses for checking a company and the three anti-scam steps: [checklist](https://gzchenhao.github.io/openhire/checklist.html).

## What the commands are built on

Sixteen MCP tools, usable on their own from any client:

| | |
|---|---|
| Find | `search_jobs` · `get_job` · `read_board` (any employer's public board, live) · `add_employer` / `remove_employer` · `list_portals` |
| Check | `check_posting` (the posting check) · `check_employer` · `get_company_info` · `salary_benchmark` · `refresh_index` |
| Follow | `watch_intent` · `check_watches` · `manage_watch` · `check_applications` |
| Apply | `authorize_application`: returns the employer's own application URL. It cannot accept a résumé |

What each one takes and returns, how to read the three dates on a posting, and how the employer check works are in the [reference](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md). The same things from a terminal: `pipx install openhire`, then `ohp search`, `ohp card <job_id>`, `ohp dashboard`, `ohp check-company`, `ohp doctor`.

**Building a job-search skill pack or agent of your own?** [docs/integrate.md](https://github.com/gzchenhao/openhire/blob/main/docs/integrate.md) is a block you can paste into your skill so it uses OpenHire when the user has it and carries on as before when they do not.

<a id="works-with"></a>

## Works with

Any MCP client: ChatGPT (through the hosted address), Claude Desktop, Claude Code, 豆包 Doubao (through a local HTTP port), DeepSeek (inside an MCP client such as Cherry Studio or Chatbox), Cursor, 腾讯 WorkBuddy, VS Code (GitHub Copilot), TRAE, Windsurf, Cline. Per-client paths, the hosted endpoint, self-hosting, and networks where GitHub is unreachable: [reference → Works with](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md#works-with). Stuck? Run `ohp doctor`.

Sources: Greenhouse, Lever, Ashby, 北森 Beisen, Moka, Workable, SmartRecruiters, Workday, Rippling, Personio, Comeet, and first-party employer career sites such as Li Auto's. AI infrastructure, autonomous driving, embodied AI and robotics across the US, Europe and China, plus Hong Kong finance middle and back office as a pilot. Employers whose postings no adapter can read (Feishu Recruitment, BOSS直聘 only) are listed with their own careers pages in the [portal directory](https://gzchenhao.github.io/openhire/portals.html).

<a id="employers"></a>

## For employers: claim your tenant

If your company is in this index, the listings came from your own public ATS — we did not
ask, because we did not need to. What we cannot know is your side of it: whether a role is
an evergreen talent pool rather than a stale req, or how fast you actually reply.

[Claim it](https://github.com/gzchenhao/openhire/issues/new?template=employer_claim.yml)
（[中文表单](https://github.com/gzchenhao/openhire/issues/new?template=employer_claim_zh.yml)）.
Free, verified by corporate identity — a GitHub org membership or a reply from a corporate
domain — and **never by payment**. We answer within 3 business days, claiming leads to no
paid follow-up of any kind, and your proof is used to verify and then nothing else.

No GitHub account? **Email gdchenhao@qq.com** with "Employer claim" and your company name in the
subject — sending from your corporate domain is the first step of verification (enough for a claim; a self-reported roster is also checked against the company register, the ICP record and a callback to your public number) — or have anyone
file the form on your behalf, since what we verify is the company and not the filer.

No ATS, or on Feishu Recruitment? Then your postings are not in the index yet and there is
nothing to claim: the index reads employers' own systems only. Three read-only, free ways in,
none of which touch ranking. The simplest needs no IT staff: fill in
[one spreadsheet](https://gzchenhao.github.io/openhire/openhire-岗位表.xlsx) and email it from
your corporate domain (we then check the company register, the ICP record, the domain's age and call the public number on your own site); each posting is marked `employer_self_reported`, carries
`date_signal: self_reported`, and expires after 90 days unless you send the sheet again. The
other two: grant the two read-only Feishu scopes (`hire:site:readonly`,
`hire:site_job_post:readonly`), or put machine-readable postings on your own careers page
(schema.org `JobPosting` JSON-LD or a static JSON file). The claim form has a field for which
of these fits you, and [the employer page](https://gzchenhao.github.io/openhire/employers.html)
walks through all three.

A claim gets you:

- **Your own note, attributed to you, beside the roles you name.** We can see how long a
  role has been open; we cannot see why. An evergreen talent pool, a genuinely hard-to-fill
  role, and a neglected one look identical from outside, and only you can tell them apart.
- `evergreen` / `hard to fill` / `closed` status on specific titles. A `closed` role stays
  visible while your ATS still serves it — we do not hide what your own site returns — but
  it is marked closed on your word so nobody else applies.
- A correction if your ATS's date field means "requisition opened", not "went live". That
  one misreading makes every role you have look years old, and it is not your fault.
- `response_sla_days` on every one of your postings, including ones you post later
- `claimed: true` on your company, with the date

It does **not** get you rank, and it does **not** lower your `ghost_score`. Ordering is a
locked pure function of (match, freshness) and the score is a pure function of (relist
count, posting age); tests freeze both and assert the claim path touches neither. Your note
sits beside the score and explains it. We would rather show a high score with your
explanation than a quiet score somebody paid for.

Asking to be removed entirely is also fine, and we will not argue about it.

Verified claims live in [`src/openhire/seed/claims.py`](https://github.com/gzchenhao/openhire/blob/main/src/openhire/seed/claims.py) — in
the repo, not in a private database — so each one is a reviewable diff, and the weekly
rebuild re-applies them instead of quietly dropping them.

## Every number here is checkable

[Open-duration report](https://gzchenhao.github.io/openhire/report/) (per-employer medians, named, monthly) · [numbers.json](https://gzchenhao.github.io/openhire/numbers.json) (the provenance of every figure we quote, regenerated each refresh) · [raw report data](https://gzchenhao.github.io/openhire/report-data.json).

## Privacy Policy

Short version: **there is no résumé field in the protocol**, matching is done on your side (your own assistant, or the CLI), and the only user-originated value the server ever stores is an anonymous client-generated fingerprint. No analytics, no telemetry, no third-party sharing. Full policy: [docs/PRIVACY.md](https://github.com/gzchenhao/openhire/blob/main/docs/PRIVACY.md).

## Three rules this project will never break

1. Your résumé never reaches us: it never transits the server, and we never store it.
2. Ranking is not for sale: it is only `f(match_quality, freshness)`, a locked pure function.
3. Employers pay only for authorized, delivered outcomes, never for exposure. (There is no billing code at all today.)

These are enforced by CI (`tests/test_privacy.py`, `tests/test_ranking.py`, `tests/test_snapshot.py`).

## FAQ

**Where does the job data come from?**
Directly from employers' own public ATS APIs and career sites, the same endpoints that power their careers pages. No third-party job boards. `verified_at` records the last time each posting was confirmed live, and the public index is refreshed every week.

**Does my résumé go through the server?**
No. There is no résumé anywhere in the protocol. `authorize_application` has no résumé or file parameter, matching is done on your side (your own assistant, or the CLI), and the only thing that transits the server is an anonymous fingerprint. `tests/test_privacy.py` enforces it, and the published snapshot carries zero user data.

**Does it tell me a posting is fake?**
No, and nothing honest can. It reports what was measured: still up or taken down, days up, how that compares with the employer's other postings. A long-open role can be a standing talent pool, a hard-to-fill role or one nobody took down; from outside they look the same.

**Does it support China?**
Yes. Employers on 北森 Beisen and Moka are indexed (宇树 Unitree, 优必选 UBTECH, 梅卡曼德 Mech-Mind, 速腾聚创 RoboSense, 元戎启行 DeepRoute and more). Feishu Recruitment is not: it signs its list requests and gates them behind a captcha, and this project does not break access controls. Those employers are in the portal directory with their own careers pages.

**How do I get a company added?**
Tell your assistant to add its careers URL (`add_employer`): it goes into the index on your own machine at once. To propose it for the public index, open a Company inclusion request issue with the company and its careers URL.

More in the [reference FAQ](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md#faq).

## Development

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest        # privacy red lines + ranking + snapshot must be green
```

The eight commands are written by `scripts/build_skills.py` (edit it, then run it); `tests/test_skills.py` fails when a file on disk differs.

## License

MIT © OpenHire Protocol · PRs welcome.

---

*Built by a deep-tech headhunter who does not write code, pair-programming with Claude Code. Full acceptance reports, including the mistakes, in [`reports/`](https://github.com/gzchenhao/openhire/tree/main/reports).*

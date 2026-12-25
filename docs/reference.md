# OpenHire reference

The [README](https://github.com/gzchenhao/openhire#readme) is the short version. This page keeps the detail: every client's configuration, the hosted endpoint, networks where GitHub is unreachable, all the tools, how to read the dates, the employer check, employers outside the index, the protocol fields and the FAQ.

**Contents:** [Works with](#works-with) · [Tools](#tools) · [Keeping it current](#keeping-it-current) · [Reading the three dates](#reading-the-three-dates) · [Is this employer what it says it is?](#is-this-employer-what-it-says-it-is) · [An employer outside the index](#an-employer-outside-the-index) · [Asking about one employer](#asking-about-one-employer) · [The five protocol fields](#the-five-protocol-fields) · [Privacy model](#privacy-model) · [First-run data](#first-run-data--the-snapshot-vs-fresh) · [FAQ](#faq)

---

## Works with

All clients use the same MCP entry. The config below works in every MCP client and pulls
the package on demand — but it does need [uv](https://docs.astral.sh/uv/) present first.

> **New to MCP? Two shortcuts before the config below.**
> **Claude Desktop**: download the `.mcpb` file from [the latest release](https://github.com/gzchenhao/openhire/releases/latest)
> and double-click it. No terminal, no Python.
> **Cursor** — [![Install MCP Server in Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/install-mcp?name=openhire&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJvcGVuaGlyZUBsYXRlc3QiLCJzZXJ2ZSJdfQ==) (needs `uv` installed).
> **腾讯 WorkBuddy / Cursor / Claude Code / TRAE** — paste the one-block prompt from the [README](https://github.com/gzchenhao/openhire#quickstart--under-a-minute): it installs, checks the tools are callable, and does the first search.
> **ChatGPT** (paid plans) — Settings → Connectors → Advanced → Developer mode → Create, name
> `OpenHire`, URL `https://openhire-vlny.onrender.com/mcp`, no authentication. Nothing to install;
> that host sees only tool arguments, never a résumé (see [PRIVACY.md](PRIVACY.md) §3).
> In the ChatGPT desktop app's work mode (ChatGPT Work): Settings → Plugins → Add → Add MCP server,
> type Streamable HTTP, same name and URL; it works in work mode only, not in a normal chat.
> **豆包（豆包工作）** — its custom connectors take an HTTP address, not a command: run
> `ohp serve --transport streamable-http --port 8000` on your machine, then add
> `http://127.0.0.1:8000/mcp` as a 自定义连接器 (see the 豆包 entry under Works with).
> **DeepSeek** — the DeepSeek app has no MCP slot; use DeepSeek inside an MCP client
> (Cherry Studio, Chatbox, Cline, WorkBuddy, TRAE) and give that client the config below.
> **VS Code (GitHub Copilot)** — [Install in VS Code](vscode:mcp/install?%7B%22name%22%3A%22openhire%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22openhire%40latest%22%2C%22serve%22%5D%7D)
> (needs `uv`), or the `.vscode/mcp.json` under Works with below.

**Prerequisite:** `uvx` ships with [uv](https://docs.astral.sh/uv/). Without it the config
below fails with nothing but "server failed to start" in your client — install uv first:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # macOS / Linux
irm https://astral.sh/uv/install.ps1 | iex          # Windows PowerShell
```

```json
{ "mcpServers": { "openhire": { "command": "uvx", "args": ["openhire@latest", "serve"] } } }
```

First start downloads a ~50 MB index in the background; searches fill in within a few minutes.

> **Stuck? Run `ohp doctor`.** It checks the three things that all look identical from the
> chat window — `uv` missing, no index yet, server configured but not enabled — and reads
> every client config it can find. It runs in your terminal, which matters: if the client
> never started our server, nothing we wrote inside it can reach you.
>
> **Editing the config may not be the last step.** Several clients require you to enable or
> trust a newly added server before its tools load — the config is saved, the server never
> starts, and the only symptom is that your assistant does not seem to know about the tools.
> If a search does nothing, open your client's MCP/connectors panel and check that
> **openhire** is listed *and* switched on. (Claude Desktop needs a full quit and reopen;
> Cursor and Windsurf pick it up on reload; some clients show a per-server toggle.)
> 改完配置不一定就完事：**部分客户端需要你在设置里手动「信任 / 启用」这个 server**，
> 工具才会加载。症状是配置明明在、助手却完全不知道有这些工具。

**What `uvx` costs you, every time.** `uvx` resolves the package on each invocation — measured
at **7–8 s** per call even with a warm cache. That is paid on every MCP session start and every
CLI command. It buys you never having to manage an install. If you would rather pay once:

```bash
pipx install openhire     # then use "command": "ohp", "args": ["serve"] — process-start latency
```

`@latest` also means your tool surface can change under you without warning. Pin it when that
matters: `"args": ["openhire==<version>", "serve"]`.

The server **auto-downloads the public job snapshot on first run** if the index is empty, so
`ohp bootstrap` is optional. If you ran `pipx install openhire`, `"command": "ohp"` works too.

**Claude Desktop** — `%APPDATA%\Claude\claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`); quit & reopen after editing:
```json
{ "mcpServers": { "openhire": { "command": "ohp", "args": ["serve"] } } }
```

**Cursor** — `~/.cursor/mcp.json` (or a project `.cursor/mcp.json`):
```json
{ "mcpServers": { "openhire": { "command": "uvx", "args": ["openhire", "serve"] } } }
```

**Windsurf** — `~/.codeium/windsurf/mcp_config.json`:
```json
{ "mcpServers": { "openhire": { "command": "uvx", "args": ["openhire", "serve"] } } }
```

**VS Code (GitHub Copilot)** — `.vscode/mcp.json` in your project (VS Code's own `servers` shape),
or the one-click link in the shortcuts above:
```json
{ "servers": { "openhire": { "type": "stdio", "command": "uvx", "args": ["openhire@latest", "serve"] } } }
```
Open the file and click *Start* above the JSON, switch Copilot Chat to *Agent* mode and tick
`openhire` in the tools list; then paste the one-block prompt from the [README](https://github.com/gzchenhao/openhire#quickstart--under-a-minute).

**Claude Code** — this repo is also a plugin marketplace, so two commands inside Claude Code do
the whole setup (still needs `uv` on PATH):
```
/plugin marketplace add gzchenhao/openhire
/plugin install openhire@openhire
```

**Cursor plugin / Agent Plugins** — the repo carries `.cursor-plugin/plugin.json` and the
vendor-neutral `plugin.json` + `mcp.json` (agent-plugins.org), so any client that loads Agent
Plugins can install it from the repo URL.

**TRAE（字节）** — one-click import links (TRAE asks you to confirm the config before adding it):
[TraeCode 国内版](trae-cn://trae.ai-ide/mcp-import?type=stdio&name=openhire&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJvcGVuaGlyZUBsYXRlc3QiLCJzZXJ2ZSJdfQ%3D%3D) ·
[TRAE international](trae://trae.ai-ide/mcp-import?type=stdio&name=openhire&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJvcGVuaGlyZUBsYXRlc3QiLCJzZXJ2ZSJdfQ%3D%3D).
Or paste the `uvx` config above into TRAE's MCP settings by hand.

**腾讯 WorkBuddy** — `~/.workbuddy/mcp.json`, same `mcpServers` shape. WorkBuddy reads the
file when it starts, so after editing it quit and reopen the app (or add the server through
the app's 专家·技能·连接器 → 自定义连接器 button instead); a hand-written entry does not appear in
the list until then. No `uv` on the machine? `pip install openhire` into any Python ≥ 3.11 environment and
point `command` at that environment's `ohp` executable with `"args": ["serve"]`.

**豆包 · 豆包工作（字节）** — 豆包的「技能·连接器·伙伴 → 新建 → 新建自定义连接器」只收 HTTP 地址，
不收命令行。先在本机起一个 HTTP 端：
```bash
pipx install openhire
ohp serve --transport streamable-http --port 8000      # 本机 http://127.0.0.1:8000/mcp
```
然后在豆包里新建自定义连接器：传输类型 HTTP，服务器 URL `http://127.0.0.1:8000/mcp`，Headers 留空，保存后打开开关。
索引、指纹和匹配都在你自己的电脑上，豆包只是通过本机端口调用它。
（2026-10-12 在豆包工作里实测通过：新建连接器后直接问「用 openhire 搜香港的岗位」就有结果。）

**DeepSeek** — DeepSeek 自己的 App 没有 MCP 入口。把 DeepSeek 当模型用在任何支持 MCP 的客户端里
（Cherry Studio、Chatbox、Cline、腾讯 WorkBuddy、TRAE 都行），再把上面那段 `uvx` 配置填进该客户端的
MCP 设置即可；Cherry Studio 里是「设置 → MCP 服务器 → 添加 → 类型 STDIO，命令 `uvx`，参数 `openhire@latest serve`」。

> First start downloads the ~50 MB public snapshot (jobs/companies only) — give it a moment.
> To refresh later run `ohp bootstrap --force` or `ohp ingest`. On Windows Claude Desktop from
> the Microsoft Store, the config is under `…\Packages\<Claude package>\LocalCache\Roaming\Claude\`.
>
> **Hosted endpoint, for ChatGPT and any client that only takes a URL:**
> the maintainer runs a copy of this server at `https://openhire-vlny.onrender.com/mcp`
> (streamable HTTP, no authentication; a Render web service built from `hosted/` via
> `render.yaml`, same package, same public index; `/healthz` tells you it is up and which
> version. It is a free instance: the first request after a quiet spell can take up to a
> minute).
> **ChatGPT** (paid plans): Settings → Connectors → Advanced → turn on *Developer mode* →
> Create: name `OpenHire`, URL above, authentication *none*; then ask in a new chat with the
> connector enabled. What that host receives is only what the tools take (search filters, a
> company name or domain, a board URL, the anonymous fingerprint), never a résumé; it keeps no
> query log; watches live in its index keyed by your fingerprint and are deleted whenever the host is
> redeployed for a release (often several times a week). The local install above
> remains the recommended path, because there nothing of a search reaches us.
> Details in [PRIVACY.md](PRIVACY.md) §3.
>
> **Self-host the same thing:** `OPENHIRE_HOSTED=1 ohp serve --transport streamable-http --host 0.0.0.0 --port 8000`
> exposes `http://host:8000/mcp` plus a landing page, `/healthz`, a per-address rate limit and
> a worker that picks up the weekly snapshot (also `--transport sse`). A `Dockerfile` is included.
>
> **GitHub unreachable from your network** (mainland China without a proxy, some sandboxes)?
> When the GitHub download of the index snapshot fails, the server and `ohp bootstrap` try a
> copy on CNB, Tencent's code hosting, under the same checks (the copy is refreshed from
> GitHub every 6 hours by the repository's `.cnb.yml`; direct link https://cnb.cool/gzchenhao/openhire/-/releases/download/snapshot/openhire-index.db.gz , and
> `OPENHIRE_SNAPSHOT_URL` set to it skips GitHub altogether). The package itself comes from PyPI; a PyPI mirror makes the install fast, e.g. add
> `"env": {"UV_DEFAULT_INDEX": "https://pypi.tuna.tsinghua.edu.cn/simple"}` to the server's
> config (older uv: `UV_INDEX_URL`), or `pip install -i https://pypi.tuna.tsinghua.edu.cn/simple openhire`.
> The code is mirrored at https://cnb.cool/gzchenhao/openhire . `ohp bootstrap --fresh`
> skips the snapshot entirely and crawls the employers' own ATS (20+ minutes, no GitHub).
> An empty index caused by a failed download says so in the tool result (`bootstrap_error`)
> instead of looking like "no matches".
> 国内网络：GitHub 下载快照失败时，服务器和 `ohp bootstrap` 会改试国内镜像 CNB 上的副本（每 6 小时与 GitHub 同步，校验相同）。
> 镜像直链：https://cnb.cool/gzchenhao/openhire/-/releases/download/snapshot/openhire-index.db.gz ；在 MCP 配置的 `env` 里把 `OPENHIRE_SNAPSHOT_URL` 设成它，就完全不走 GitHub。
> 装包慢就用 PyPI 镜像：在 MCP 配置里加 `"env": {"UV_DEFAULT_INDEX": "https://pypi.tuna.tsinghua.edu.cn/simple"}`
> （旧版 uv 用 `UV_INDEX_URL`），或 `pip install -i https://pypi.tuna.tsinghua.edu.cn/simple openhire`。
> 代码镜像：https://cnb.cool/gzchenhao/openhire 。

---

## Tools

Sixteen tools. None of them takes a résumé, a name, an email or a file: an undeclared argument such as `resume` or `cv` is refused, and CI pins it.

| Tool | What it gives you |
|------|-------------------|
| `search_jobs` | Hard-filter the live index; every result carries `verified_at`, `datePosted`, `days_open`, `ghost_score`, `remote_scope`, `eligible_regions`, `apply_channel`. Filter by `required_skills` (AND), `role_family` (engineering, data, product, design, marketing, sales, `hr` for recruiting / HRBP / people roles, ops, other), `sector`, `remote_scope`, `min_salary` + `currency`, `company`, `location` (bilingual city aliases: 香港 = Hong Kong, 广州 reaches 天河区), `title` (words in the job title, e.g. `招聘` / `recruit`: the filter for HR, finance and other roles no skill tag names), `title_exclude`, `entry_level`, `posted_within_days` (only postings the employer published in the last N days) and `seniority` (`ic` / `management`, or intern, junior, senior, staff, lead, manager, director, unknown: the level the title names, so an engineer's search does not open with a Senior Manager). Each row also carries `seniority`, `requirements`, `date_source`, `dates_in_words` (the dates as one sentence, zh and en) and `check_before_apply` (what to confirm before applying, from measured facts). `envelope: true` returns the total matched, paging and a headline. |
| `check_posting` | The posting check for one `job_id`, in one call and one fixed shape: whether it is still up, how long it has been up and where that sits among the employer's own live postings, the same role in other places, what the employer published and took down in the last 30 days, the stated pay beside what comparable live postings state, what it requires, what to confirm before applying, what nobody outside the employer can see, and the apply link. Returns the facts as fields and a ready card in Chinese and English. Facts with dates, never a score or a verdict. 岗位体检单。 |
| `get_job` | One posting by `job_id` with the employer's own description as the index holds it (paged with `max_chars` / `offset`), plus `status`: live, closed, or not seen for 30 days. Use it to answer "what does this role actually involve". 读一条岗位的职位描述全文。 |
| `watch_intent` | Register a standing intent once; new matching postings are waiting the next time you check, even after you close the terminal. Accepts the same filters as a search, or a `board_url` to watch one employer's board live. Returns `matching_now` and `what_happens_next`: OpenHire never pushes; you ask the assistant to check, and the first check is a baseline of postings already live. `fingerprint: "new"` has the server issue the anonymous key. |
| `check_watches` | Pull the matches that are new since your last check (client-pull; stdio has no push). |
| `manage_watch` | List, change or delete your watches. A change gets a new id and a new baseline. |
| `check_applications` | An answer to "I applied and heard nothing": follows the postings you applied to (add their `job_id`s; authorized ones are included) and says, from the employer's own system, which are closed (stop waiting), which have not been seen for 30 days, and which are still live. Only job ids and your anonymous fingerprint are stored. An authorization recorded by mistake is taken back here (`withdraw_job_ids`): it stops counting and stays listed as withdrawn. |
| `salary_benchmark` | What employers themselves publish as pay for comparable live postings: low and high ends separately (p25 / median / p75), by currency, role family, level, years asked, sector and place; no quantiles under 20 postings. Published ranges, not offers; most Chinese postings publish none. 同类岗位雇主自己标的薪资范围，下限和上限分开报。 |
| `get_company_info` | Aggregate, anonymous signals for one employer (`ghost_score_avg`, `active_jobs`, `index_built_at`, and `hiring_trend`: postings published in the last 30 days against the 30 before, and postings taken down). Never any candidate data. |
| `check_employer` | Facts about one employer with sources and times: whether its own system is in the index, domain age (RDAP; the .hk registry's whois for a .hk domain), site history (Wayback), the ICP record on its homepage, scam red flags in a pasted posting, the OFAC sanctions lists, the organisational and financing events on EarlyTip's public record, and the company register with **your own** 天眼查 key (`TIANYANCHA_API_KEY`, never ours). A checklist, never a score. |
| `read_board` | Read any employer's public board live from its careers URL (Greenhouse, Lever, Ashby, Moka, 北森, Workable, SmartRecruiters, Workday, Rippling, Personio; any sector; indexed or not): the board's own dates, direct apply links, `location` / `title` filters. Nothing stored; closed portals refused with the reason. |
| `add_employer` / `remove_employer` | Put any board the adapters can read into the index on your own machine, or take it out. Such employers never enter the public snapshot. |
| `list_portals` | Employers in these sectors whose postings no adapter can read (Feishu Recruitment, BOSS直聘 only, self-built sites), each with a link to its own careers portal and the reason. |
| `refresh_index` | Re-read one employer's system now (at most once per employer per six hours). |
| `authorize_application` | One explicit confirmation per job. It records your authorization and returns the employer's **own** application URL; you apply as yourself. It **cannot** accept a résumé. |

The CLI has the same things for a terminal: `ohp search`, `ohp card <job_id>` (the posting check, `--html` writes a page), `ohp dashboard` (one local page with every posting you noted and every watch), `ohp watch`, `ohp check-company`, `ohp read-board`, `ohp add-employer`, `ohp portals`, `ohp refresh`, `ohp doctor`.

In Claude Code, the `job-track` command builds the dashboard by running `uvx openhire dashboard`. To approve that command ahead of time, allow it for both shell tools: `Bash(uvx openhire dashboard:*)` and, on Windows, `PowerShell(uvx openhire dashboard *)`. A rule for one tool does not cover the other, and on Windows the assistant often runs commands through PowerShell (Claude Code's permissions and tools reference, read 2026-12-08).

Optional, entirely local: `ohp init --scan <dir>` derives a **skill fingerprint** from your
own repos. You never write a résumé; the code never leaves your machine — only an anonymous
vector does.

## Keeping it current

The index refreshes weekly, so a search can be up to seven days behind. When the user is
about to act on one employer and wants today's truth:

```bash
ohp refresh unitree          # ~1 minute · at most one crawl per employer per 6 hours
```

Over MCP this is the `refresh_index` tool. Three rules are built in, not advisory:

* **One employer per call.** A full crawl is 20+ minutes and no client waits that long. An
  ambiguous word (`robot` → 11 matches) is refused with the candidate list, never fanned out.
* **Six-hour throttle per employer**, checked *before* any network call, so a too-soon
  request costs the ATS nothing and returns `last_refreshed_at` instead of an error.
* **Not for speculative or looped calls.** Each one hits somebody else's public endpoint.

That last point is the whole design constraint: our own crawl is a weekly batch we control,
and handing refresh to callers turns it into *our users* hitting *their* endpoint on our
behalf. The throttle is what keeps that boundary ours to keep rather than ours to spend.

**A board read only in part.** An employer's system sometimes stops a read part-way: a
rate limit after the first pages, or a list that ends before the count the board itself
reports. What was read is stored, and nothing is marked closed on the strength of a partial
list. `refresh_index` then carries `partial_read`, `read_board` carries `complete: false`
with the reason, and a watched board reports no closures for that check. A posting the read
did not reach keeps the last day the employer's system returned it, and stops counting as
live once that is more than 30 days old.

## Reading the three dates

Every row carries three timestamps that answer three different questions. Read together they
separate an abandoned requisition from one somebody is still tending:

| field | question it answers |
|---|---|
| `verified_at` | did the employer's ATS still return this the last time we looked? |
| `datePosted` / `days_open` | how long has it been open? `ghost_score` ages off this. The employer's own date where its system reports one; otherwise the day this index first saw the posting, and the row carries `date_signal: "not_reported_by_ats"` (Li Auto's first-party mirror reports no date), so read it as a lower bound |
| `updated_at` / `days_since_update` | when did the employer last touch it? **Null when their ATS does not report one** (Ashby, Lever and Beisen do not; Greenhouse and Moka do) — read null as "unknown", never as "abandoned" |

`ghost_score = 1.0` alone is not a verdict. Open 367 days and untouched for 367 days reads as
abandoned; open 327 days but touched 13 days ago reads as a tended evergreen req. Among the rows where the ATS actually reports a last-touched date,
**67% of `ghost_score >= 0.99` postings were touched by the employer within the last 30 days** (measured 2026-09-19; the live figure is `pct_ghost_hi_touched_within_30d` in [numbers.json](numbers.json), which is regenerated every refresh).
`ghost_reason` spells out which input drove the score ("age only: open 367d, never relisted").

None of these measure intent. A long-open role can equally mean hard-to-fill — treat the
numbers as a reason to ask, not a verdict.

## Is this employer what it says it is?

`check_employer` (CLI: `ohp check-company 宇树 --domain unitree.com --jd posting.txt`) returns a
checklist, each item `verified` / `not_verified` / `unavailable` / `not_applicable` /
`pending_user` with its source and time: whether the employer's own system is in the index
and what it shows, the domain's registration date, the earliest Wayback capture, the ICP
备案号 on the homepage, and the recruitment-scam red flags in a posting you paste (or, with
`job_id`, in the posting as this index holds it, so the assistant can check the role it just
found without copying text). The company register (成立日期, 经营状态, 参保人数) costs money:
set `TIANYANCHA_API_KEY` on your own machine and the tool fetches it with your 天眼查
account, or follow the free manual links it lists; for a Hong Kong or overseas employer
those are the HK Companies Registry e-Services search, the HK Police Scameter (a phone
number, URL or receiving account against the police scam database) and OpenCorporates.
It also screens the name against the OFAC SDN and consolidated sanctions lists, downloaded
to your machine daily and matched locally, because a live registration proves little on its
own: Prince Group's Hong Kong companies were on the register the day they were sanctioned.
It also reads EarlyTip's public export of organisational and financing events
(executive departures, restructurings, funding rounds, acquisitions, bankruptcies;
`earlytip.com/data/org_events.json`), downloaded whole to your machine once a day and matched
there by the export's own published `company_key`, and lists what is on record for the employer
as a type, a date, the amount where recorded, a source domain and a plain link: never the headline, no link at all where
the source site's terms list linking among the prohibited acts, retracted events dropped, and a
note that EarlyTip checked its values against its own published headline and summary, not the
source article.
There is no total and no verdict on purpose: a young domain or a missing ICP record is a
fact to weigh, not a sentence. An `unavailable` item says whether the source was reached
and had no record, or whether this query never reached it (`reason: network`), because a
check that could not run says nothing about the employer.

## An employer outside the index

`read_board` (CLI: `ohp read-board https://jobs.ashbyhq.com/uipath --location "Hong Kong"`)
reads one employer's public board live, whether or not the employer is in the index and
whatever its sector, as long as the board sits on a vendor the adapters already read:
Greenhouse, Lever, Ashby, Moka, 北森, Workable, SmartRecruiters, Workday, Rippling or Personio. The assistant pastes the careers URL and gets the
board's own postings with the board's own posting date and `days_open` where it reports one
(`date_signal: not_reported_by_ats` otherwise), a direct apply link on the employer's own
tenant and a description excerpt. No skills, no `ghost_score`, no relist history and no
watches, because those need repeated observation, and nothing is stored. A Feishu Hire
portal, SuccessFactors, LinkedIn or a job site is refused with the reason: those
are access controls or other people's sites, and this index never looks for another way in.
One live read per board per 15 minutes per server process; a repeat is answered from memory.

**Your own employers.** The public index is a curated list for three sectors; the
employers one person targets are wider than that. `add_employer(url)` (CLI `ohp add-employer`)
puts any board the adapters can read into the index **on your machine** and crawls it at once:
from then on `search_jobs(company=...)`, `watch_intent`, `refresh_index` and `ghost_score`
cover it exactly like a seeded employer, and the weekly refresh keeps it. Such employers are
flagged `user_added`, never enter the public snapshot (they say where you are looking), and
`remove_employer` takes them out. The result also carries a prefilled GitHub issue link to
propose the employer for the public index, which sends nothing unless you open it.
A board can also be watched: `watch_intent` with `board_url` (plus `location` / `title`)
makes `check_watches` read it live on every pull and report what appeared and what
disappeared since the last pull.

**Employers OpenHire cannot read.** Some employers in these sectors post where no
adapter can read: Feishu Recruitment (飞书招聘, a signed list API), BOSS直聘 only, or a careers
page without a list. `list_portals` (CLI `ohp portals`) lists them with a link to each one's
own careers portal, what a browser shows there without logging in, and the day it was last
checked. The same list is a page you can click through:
[gzchenhao.github.io/openhire/portals.html](https://gzchenhao.github.io/openhire/portals.html).
An employer the index does read that also posts on such a portal (星动纪元 reads through
Moka and also lists roles on Feishu) carries `also_posts_on` in `get_company_info`, because
the roles that are only there are missing from search results.

## Asking about one employer

`search_jobs(company=...)` takes whatever the user actually said — an id (`unitree`), or any
part of the name in either language (`宇树`, `Unitree`, `XPeng`). A name this index does not
carry comes back as the empty-result object naming the company, never as an unfiltered search.

```bash
ohp search --company 宇树 --role-family engineering
ohp search --company waymo --distinct          # one row per role, not one per city
```

`--distinct` (`collapse_role_group` over MCP) keeps one row per `role_group` and adds
`role_group_size`. About 20% of a page is the same role listed once per city; folding is
opt-in because each city row has its own `job_id` and `apply_channel`, which matters under a
location or visa constraint.

**An employer this index no longer reads.** `get_company_info` carries `no_longer_read`
when the weekly crawl has stopped asking an employer's board: the board is gone from the
address it had (`why: board_gone`, with the last day it returned postings), or the employer's
system refuses the weekly read (`why: stopped_reading`, with the link to its own portal).
The numbers beside it describe postings as last read, not the employer today.

## The five protocol fields

Every listing is valid `schema.org/JobPosting`, plus:

- `verified_at` — last moment confirmed live on the employer's own site
- `source` — `employer_site | ats_public_api` (never a job board)
- `ghost_score` — 0–1 listing-activity signal, aged off the **real** posting date (lower =
  fresher). A noise filter, not an accusation: long-open listings are often evergreen talent
  pools or slow pipelines — the score simply lets agents down-rank low-activity noise
- `response_sla_days` — the employer's OWN committed reply window. **Null on almost every
  row, and that null is meaningful**: it is set only when an employer claims their tenant.
  We never infer or estimate it, because we cannot observe a reply even in principle — the
  application deep-links to the employer and never touches this server. Read null as "no
  employer has claimed this tenant", not as "missing" or "slow".
  [Employers: claim yours](https://github.com/gzchenhao/openhire/issues/new?template=employer_claim.yml)
  — free, verified by corporate identity, never by payment. It buys a verified badge, the
  ability to correct listing status (an evergreen pool carrying an unfair staleness score,
  say), and this field. It does not buy rank: ranking is a locked pure function of
  (match, freshness), and a test freezes that signature.
- `apply_channel` — always the employer's own application URL, deep-linked to the specific job

## Privacy model

| | |
|---|---|
| **Résumé / PII upload** | **never**: matching is done on your side (your own assistant, or the CLI); a résumé never transits the server, and we never store one |
| **What the server sees** | one anonymous, client-generated fingerprint + hard filters |
| **Repo scan** | local-only · personal projects · explicit consent · opt-out anytime |
| **Job sources** | first-party only: employer career pages + public ATS APIs (Greenhouse / Lever / Ashby) |

## First-run data — the snapshot vs. fresh

`ohp bootstrap` (default) downloads the **public** index snapshot (a GitHub Release
asset — `companies` + `jobs` only, **zero** user data), which a scheduled workflow rebuilds
from the employers' own systems every week. `--refresh` then reads every employer's board
again from your machine (20+ minutes); `--fresh` skips the snapshot and crawls the public ATS
from scratch with the free offline heuristic extractor. Either way: no account, no PII.

Three things worth knowing:

- **The download is the whole first run.** Until 0.9.10 `ohp bootstrap` went on to read every
  board from your machine: 20+ minutes for data the weekly rebuild had read days earlier. To
  bring one employer up to the minute, use `ohp refresh <company>` (or the `refresh_index`
  tool); `ohp bootstrap --force --refresh` or `ohp ingest --all` reads them all.
- **The snapshot URL is pinned to the `v0.1.0` tag on purpose.** It looks stale; it is not.
  That asset is overwritten in place every Monday by a scheduled workflow, so the URL is a
  stable address for always-current data. Pinning it to the newest tag would break every
  client the moment a release is cut.
- **A closed posting keeps its row, and its text for 30 days.** The snapshot holds every
  posting the index has seen, closed ones included: repost detection, hiring trends and "is
  the posting I applied to still up" all read them. The description stays for 30 days after
  the employer took the posting down; after that `get_job` returns the row with
  `text_not_kept` in place of the text. The full history, every text included, is the archive
  beside it, `openhire-archive.db.gz` on the same Release
  (`ohp bootstrap --force --snapshot-url https://github.com/gzchenhao/openhire/releases/download/v0.1.0/openhire-archive.db.gz`
  installs it as your index).

## FAQ

**Where does the job data come from?**
Directly from employers' own public ATS APIs (Greenhouse, Lever, Ashby, 北森 Beisen, Moka, Workable, SmartRecruiters, Workday, Rippling, Personio, Comeet, plus
first-party employer career sites such as Li Auto's), the same endpoints that power their careers
pages. No third-party job boards. `source` is
always `ats_public_api`, and `verified_at` records the last time we confirmed each posting live.
The public index is auto-refreshed weekly, so a fresh `ohp bootstrap` starts from recent data.

**Why should I trust `ghost_score`?**
It's a pure, open, unpurchasable function — `min(1, 0.15·relist_count + staleness)` aged off the
**real** ATS posting date, not our crawl date. The formula lives in `pipeline/ghost_score.py`,
is unit-tested, and takes no money as input (red line #2). Long-open, repeatedly-relisted
postings score higher; you can always re-rank client-side. Read it as **signal-to-noise, not
bad faith**: plenty of high-scoring listings are legitimate evergreen talent pools. Employers
who want their listing activity represented accurately can [claim their tenant](https://github.com/gzchenhao/openhire#for-employers-claim-your-tenant).

**Does my résumé actually go through the server — really?**
No. There is no résumé anywhere in the protocol. `authorize_application` has no résumé/file
parameter (it structurally cannot accept one), matching is done on your side (your own assistant, or the CLI), and the only thing
that ever transits the server is an anonymous fingerprint the client generates, like `#a3f9-k2p7-x8q1`. This is enforced by
`tests/test_privacy.py`, and the published snapshot carries **zero** user data (`tests/test_snapshot.py`).

**Does it support China (中国区)?**
Yes — this is what sets OpenHire apart. Employers on **北森 Beisen** (`<tenant>.zhiye.com`) and
**Moka** (`app.mokahr.com`) are indexed: 20+ autonomous-driving / robotics / embodied-AI
companies including 宇树 Unitree, 小鹏 XPeng, 优必选 UBTECH, 梅卡曼德 Mech-Mind, 速腾聚创 RoboSense,
元戎启行 DeepRoute, 星海图 Galaxea, 傅利叶 Fourier, 普渡 Pudu. Pay published as 月薪 keeps its real
period (`salary_period`), so a salary floor no longer silently drops Chinese roles.

**飞书招聘 (Feishu Hire) is not supported and won't be**: it signs its job-list requests with a
ByteDance `_signature` and gates them behind a captcha SDK, so its listings are not publicly
readable. We don't break anti-bot measures.

**How do I get a company added?**
Open a **Company inclusion request** issue (title it with the company + its ATS URL) — this is
the best way to contribute. If you code, add it to `src/openhire/seed/candidates.py` (company
slug + ATS vendor/tenant) and open a PR; the seeder validates tenants against the live API.

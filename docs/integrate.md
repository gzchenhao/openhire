# Use OpenHire from your own job-search skill or agent

You maintain a job-search skill pack, a prompt collection or an agent. It evaluates postings, tailors CVs, tracks applications. What it cannot know by itself is whether the posting it is working on is still open today, because a web search returns the page as it was last fetched.

OpenHire can tell it. It is an MCP server that reads employers' own hiring systems every week and keeps the dates. It is free and MIT licensed, needs no key and no account, and never receives a CV. This page is the block to paste into your skill so that it uses OpenHire when the user has it and carries on exactly as before when they do not.

## What your pack gets

| Your pack's step | OpenHire tool | What comes back |
|---|---|---|
| The user pastes a posting to evaluate | `search_jobs` (by `company` and `title`), then `check_posting` | Still up or taken down, days up, where that sits among the employer's own live postings, what the employer published and took down in the last 30 days, the stated pay beside comparable postings, the lowest degree and fewest years it requires, what to confirm before applying. Fields, plus a ready card in Chinese and English |
| Reading the full description | `get_job` | The employer's own text as the index holds it, paged |
| Scanning employers' careers pages | `read_board` | One employer's public board, read live: its own dates and apply links (Greenhouse, Lever, Ashby, Moka, 北森, Workable, SmartRecruiters, Workday, Rippling, Personio) |
| "I applied and heard nothing" | `check_applications` | Which of the noted postings were taken down, which have not been seen for 30 days, which are still up |
| Checking the company | `check_employer` | A checklist with sources: domain age, site history, ICP record, sanctions lists, scam wording in the posting |
| Pay | `salary_benchmark` | Ranges employers themselves publish for comparable live postings, low and high ends separately |
| New postings for a saved target | `watch_intent`, `check_watches` | What appeared since the last check |

All sixteen tools are described in the [reference](reference.md#tools).

## How your users add it

Either is enough. Nothing here needs your pack to ship code.

- Nothing to install: an MCP server of type streamable HTTP at `https://openhire-vlny.onrender.com/mcp`, no token. A free hosted copy; it sees only tool arguments.
- On the user's machine: command `uvx`, arguments `openhire serve` (needs uv). Nothing of a search leaves the computer.

## The block to paste into your skill

```markdown
## Optional: check the posting with OpenHire first

If the OpenHire MCP tools are available in this session (`search_jobs`, `check_posting`), use them before you evaluate a posting or tailor a CV to it:

1. Find the posting in the employer's own system: `search_jobs` with `company` and `title`. Take the `job_id` of the row that matches. If several rows fit and nothing in the posting (city, team, text) tells them apart, show them and say the posting could not be pinned down; do not pick one. If the search comes back empty with `recently_closed`, those are this employer's postings with that title taken down in the last 30 days: use the matching `job_id` in step 2. If it comes back empty without it, say the posting was not found in the index and its status could not be confirmed; never say it was taken down.
2. Call `check_posting` with that `job_id` and show its `card` in the user's language as it is: whether the posting is still up, how long it has been up, the employer's last 30 days, the stated pay beside comparable postings, what it requires and what to confirm before applying. The index is read weekly: state today's date (`checked_on`) and the last day the employer's system returned the posting (`dates.verified_at`) separately, and say "live as of that day, today's status not confirmed" unless they are the same day. `days_open` counts days since the posting date: call it "N days since posting", not "open for N days", because nobody read the board on the days between two readings. `dates.date_source` says whose date `dates.datePosted` is: `employer_ats` is the employer's posting date, `employer_self_reported` is a date the employer reported itself, and `index_first_seen` means the employer's system gave no date, so say "employer posting date unknown, first seen by the index on that day" and call the count "N days since the index first saw it".
3. If the status is `closed`, say so before anything else: it is not an opening. What is known is the last day the employer's system returned it and the day the index first found it gone; the day it was taken down lies between the two and is not known, so do not state one. A tool error, an `index_status` of `preparing` or `unavailable`, or no match in the index means "could not be confirmed", never "closed" or "does not exist"; carry on with your own steps.
4. Never pass the CV, the user's name, email, phone or any file to an OpenHire tool. They take a job id, a company name or search filters only.
5. Report what the card says. Do not turn it into a score, and do not call a posting fake: a long time open is a measured fact, and nobody outside the employer can see the reason.

If the employer is not in the index and the user has its careers-page URL, `read_board` reads that board live.

If the tools are not available, skip this section and carry on. To add them, the user adds an MCP server of type streamable HTTP at https://openhire-vlny.onrender.com/mcp (no token), or runs `uvx openhire serve` on their own machine.
```

中文技能包用这一段：

```markdown
## 可选：先用 OpenHire 查一遍这个岗位

如果这个会话里能调用 OpenHire 的 MCP 工具（`search_jobs`、`check_posting`），在评估岗位或按岗位改简历之前先做：

1. 在雇主自己的系统里找到这个岗位：用 `company` 和 `title` 调 `search_jobs`，取匹配那一行的 `job_id`。有几行都像、按城市、部门和正文也分不出是哪一条时，列出来并写明「无法确认是哪一条」，不要自己挑一条。搜索结果为空但带 `recently_closed` 时，里面是这家雇主近 30 天下架的同名岗位：取对得上的那条 `job_id` 进第 2 步。为空又没有这一项时，写「未在索引中找到，无法确认是否在架」，不要写成已下架。
2. 用这个 `job_id` 调 `check_posting`，把返回的 `card` 按用户的语言原样给出：岗位还在不在，挂了多久，这家公司近 30 天新发和下架了多少，雇主标的薪资和同类参照，启事的要求，投之前要确认什么。索引每周读一次雇主系统，所以把查询日期（`checked_on`）和最后核验日期（`dates.verified_at`）分开写；两个不是同一天时写「截至最后核验日期在架，今天的状态没有确认」。`days_open` 是发布日期距今的天数：写「距发布 N 天」，不要写「已在架 N 天」，两次读取之间的那些天没有人看过这块招聘板。`dates.date_source` 说明 `dates.datePosted` 是谁的日期：`employer_ats` 是雇主发布日期，`employer_self_reported` 是雇主自报的发布日期，`index_first_seen` 表示雇主系统没有给出日期，这时写「雇主发布日期未知，索引首次发现于那一天」，天数写「距索引首次发现 N 天」。
3. 状态是 `closed`（已下架）时，先说这一点：它已经不是一个在招的岗位。知道的只有两个日期：最后一次读到它的那天，和索引首次发现它不再返回的那天；雇主具体哪天撤下的在这两天之间，不知道，不要写出一个下架日期。工具报错、`index_status` 是 `preparing` 或 `unavailable`、索引里找不到，都只写「无法确认」，不要说成已下架或不存在，接着做原来的流程。
4. 不要把简历、姓名、邮箱、电话或任何文件传给 OpenHire 的工具。它们只收岗位编号、公司名和搜索条件。
5. 体检单说什么就报什么。不要把它变成一个分数，也不要说岗位是假的：挂得久是量到的事实，原因只有雇主自己知道。

雇主不在索引里、而用户有它的招聘页网址时，用 `read_board` 现读那个招聘页。

工具不可用时跳过这一节，照原来的流程做。要加上它：在助手的设置里添加 MCP 服务器，类型选流式 HTTP，地址 https://openhire-vlny.onrender.com/mcp ，不用令牌；或者在用户自己的电脑上运行 `uvx openhire serve`。
```

## What it covers, and what it does not

- Employers' own hiring systems and career sites, not job boards: AI infrastructure, autonomous driving, embodied AI and robotics in the US, Europe and China, plus Hong Kong finance middle and back office as a pilot. The live counts and their dates are in [numbers.json](numbers.json).
- Employers whose postings sit behind an access control (Feishu Recruitment, BOSS直聘 only) are not read. `list_portals` returns their own careers pages instead.
- The public index is refreshed weekly; `refresh_index` re-reads one employer on request.
- It never applies for the user, never takes a CV, and its ranking cannot be bought. Those three are enforced by tests in the repository.

## Credit

None is required. If you want one line for your README: "Posting status and dates from employers' own hiring systems, read by [OpenHire](https://github.com/gzchenhao/openhire)."

Questions, or a tool your pack needs that is not here: open an issue at https://github.com/gzchenhao/openhire/issues.

---
name: job-check
description: "Check a posting before applying (投前体检): is it still up, how long has it been up, what the employer published and took down lately, the stated pay beside comparable postings, what it requires, and whether the company is what it says. Use when the user pastes a posting, a link, or a company and a title and asks \"这个岗位还在招吗\", \"靠谱吗\", \"投之前帮我查一下\", \"is this job still open\", \"check this posting\". Facts with dates, never a verdict."
argument-hint: "[job_id, or company and title, or a careers-page URL]"
---

# Check a posting before applying (投前体检)

## Before you start

This skill uses the OpenHire MCP tools (`search_jobs`, `check_posting` and the others named below). If they are not available in this session, stop and tell the user to add the server once, then start a new chat:

- nothing to install: an MCP server of type streamable HTTP at `https://openhire-vlny.onrender.com/mcp`, no token;
- or on this machine: command `uvx`, arguments `openhire serve` (needs uv).

Do not put a web search in a tool's place. A search result is a photo of a page, often an old one; it cannot say whether a posting is still up today.

Answer in the language the user writes in. When the message gives no language to go by (only a job id or a link), use the language of `openhire/profile.md`; with no profile, the language the posting is written in. Keep the whole answer in that one language: put any sentence you take from a tool result or from these instructions into it, and leave only names, ids, commands and file paths as they are.

## Two rules that never bend

1. Never pass the CV, its text, the user's name, email, phone, address or any file to an OpenHire tool. Tools take only a `job_id`, a company name, search filters, a careers-page URL or an anonymous fingerprint. If a step seems to need the CV on a server, it does not: do it yourself, from the file in the user's folder.
2. Report what was measured, never a verdict. Do not give a posting a score, do not tell the user to apply or not to, and never call a posting fake, a ghost or 僵尸岗. A long time open is a measured fact; the reason is not something anyone outside the employer can see.

## Files (in the folder the user is working in)

| File | What it is | Who writes it |
|---|---|---|
| `cv.md` | The user's real CV. The source of truth. | The user. You never invent anything in it. |
| `openhire/profile.md` | Target role, city, level, sectors, exclusions, and the anonymous fingerprint. | You, from what the user says. |
| `openhire/applications.md` | One line per posting the user applied to. | You, when the user says they applied. |
| `openhire/` (everything else) | Saved checks, fit tables, tailored CVs, stories. | You. |

The fingerprint is an anonymous key for watches and noted postings. Read it from `openhire/profile.md`. If there is none, pass `"new"` to `watch_intent` and save the one the server returns; never make one up. If a file this skill needs does not exist yet, say which one and offer `job-setup`.

## Steps

1. Find the posting in the employer's own system.
   - A `job_id`: go to step 2.
   - A company and a title: `search_jobs` with `company` and `title`. Several rows: show them and ask which.
   - A link on a job site (LinkedIn, BOSS直聘, 猎聘 and the like): do not open it through OpenHire. Take the company and the title from what the user pasted and search the employer's own system as above.
   - Not in the index: `get_company_info` or `list_portals` says where the employer's own careers page is and why it is not read. If the user has a careers URL on a board OpenHire reads (Greenhouse, Lever, Ashby, Moka, 北森, Workable, SmartRecruiters, Workday, Rippling, Personio), `read_board` reads it now: report the board's own date and apply link, and say that the comparison with the employer's other postings and its last 30 days needs the employer in the index (`add_employer` does that on this machine).
2. Call `check_posting` with the `job_id` and print `card` in the user's language exactly as it comes back. Do not reorder it, do not boil it down to a score, do not add advice. The card's own date is today; `dates.verified_at` is the last day the employer's system returned the posting, up to a week earlier. Never say "still up today" unless the two are the same day.
3. If the status is not live, say that first. Closed: it is not an opening. Not seen for 30 days: run `refresh_index` for that employer once, then `check_posting` again.
4. The company: `check_employer` with the same `job_id`. List every item with its status and source. For `pending_user` items give the free official lookups it lists. An item that is `unavailable` with `reason: network` did not run; it says nothing about the employer.
5. Save the card to `openhire/checks/<job_id>.md` (write `-` for `:` in the file name).
6. Close with three lines: is it still up; what the company checks found and which did not run; the apply link, which is the employer's own page. The user decides. Offer `job-fit`.

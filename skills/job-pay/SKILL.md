---
name: job-pay
description: "Pay for a role (谈薪): what the employer itself states, beside what comparable live postings state, low and high ends separately. Use for \"这个薪资合理吗\", \"帮我看看薪资\", \"谈薪\", \"what does this role pay\", \"salary range for this job\". Employer-published ranges only, not offers, and never a verdict."
argument-hint: "[job_id, or role, level and currency]"
---

# Pay, from what employers publish (谈薪)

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

1. One posting: `check_posting` with the `job_id` and quote the pay section of its card as it is.
2. A market question: `salary_benchmark`. `currency` is required and currencies are never mixed. Narrow with `role_family`, `seniority`, `sector`, `location`, `years_min`, `years_max`. Report the low ends and the high ends separately (p25, median, p75). Under 20 postings there are no quantiles: give the count and say so.
3. Say the limits every time: these are ranges employers publish, not offers; most postings in China state none; a monthly figure is multiplied by 12 and a 13th or 14th month is not added; groups follow the level in the title and the years the posting asks for, not a company's internal grade.
4. Never "below market, do not apply". Give the numbers, then what to ask: bonus, equity, the 13th month, the level the offer is at.
5. If the user wants to keep it, write it to `openhire/pay-<job_id>.md`.

---
name: job-scan
description: "What is new for my job search (扫岗). Use when the user says \"检查一下\", \"这周有什么新岗位\", \"有新岗位吗\", \"any new postings\", or on a routine check. Pulls what appeared in employers' own hiring systems since the last check, at most five at a time, with the employer's real posting date and days open."
---

# What is new (扫岗)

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

1. Read `openhire/profile.md` for the fingerprint and the targets. No profile: offer `job-setup`.
2. Call `check_watches` with the fingerprint and quote its `summary`. A first pull is a baseline of postings that were already live: say so, and never report it as "N new postings appeared".
3. If the result says there is no watch under this fingerprint, the hosted server was redeployed and lost it (`hosted_reset_note`): register it again from the profile with `watch_intent` and the same fingerprint, and tell the user the next check starts from a fresh baseline.
4. Show at most five postings, each as six items: title; company and location; pay (say so when the employer states none); why it matches; what to confirm before applying (the row's `check_before_apply`); the apply link. Give the dates as the row's `dates_in_words` sentence, not as field names. Then offer more.
5. For "what did employers publish this week": `search_jobs` with the profile's filters plus `posted_within_days: 7` and `envelope: true`; quote `matched`.
6. List postings that have been up unusually long separately, with the number of days, without concluding anything from it.
7. When the user changes what they want, change the watch with `manage_watch` (`update`), not a second `watch_intent`. Offer `job-check` on any posting they like.

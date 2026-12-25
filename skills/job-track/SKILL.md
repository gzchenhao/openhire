---
name: job-track
description: "Follow what I applied to (追踪): record applications, then tell me which postings were taken down so I can stop waiting, and build a local dashboard page. Use for \"我投了这几个\", \"我投的岗位还在吗\", \"已读不回\", \"投了没回音\", \"which of my applications are still open\", \"生成求职看板\". Says whether a posting is still up, never whether the employer read the application."
argument-hint: "[job_ids applied to]"
---

# Follow what I applied to (追踪)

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

1. Record. When the user says they applied, append a line to `openhire/applications.md` (date, `job_id`, company, title) and call `check_applications` with the fingerprint and `add_job_ids`. Only postings from the index have a `job_id`; keep the others in the file and say OpenHire cannot follow them.
2. Status. `check_applications` with the fingerprint. Quote its `summary`, then a table: closed first (stop waiting on these), then not seen for 30 days, then still up with the days. Still up does not mean a reply is coming, only that the posting was not withdrawn.
3. If the result lists fewer postings than the file, the hosted server was redeployed and lost them: add them again from the file and say so.
4. A posting still up, noted ten days ago or more, no reply: offer to draft a short follow-up for the user to send themselves. Never say the employer ignored them; nobody can see an employer's inbox.
5. The dashboard. When a shell is available and OpenHire runs on this machine, run `uvx openhire dashboard --fingerprint "<fingerprint>" --out openhire/dashboard.html` and tell the user to open the file: one page with every noted posting and every watch, built locally, uploaded nowhere. Use whichever shell tool this session has (on Windows that is often PowerShell, not Bash; the command is the same). If the session will not let you run it, do not try another way: give the user that one line to run themselves, and write the same table to `openhire/dashboard.md` meanwhile. When the tools come from the hosted address (results carry `hosted_reset_note`), the records are not on this machine: write the same table to `openhire/dashboard.md` instead.
6. Note each status change in `openhire/applications.md` with its date.
7. An authorization the user says they never gave, or gave for the wrong posting: confirm which posting with them, then call `check_applications` with `withdraw_job_ids`. It is marked withdrawn, not deleted, and it does not recall anything they already sent on the employer's site.

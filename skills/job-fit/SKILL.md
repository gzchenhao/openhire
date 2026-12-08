---
name: job-fit
description: "How a posting fits my CV (匹配), as an evidence table: each requirement in the posting's own words, whether it is required or only preferred, and the line of my CV that shows it or \"not shown\". Use for \"我适合这个岗位吗\", \"帮我评估这个岗位\", \"how well do I fit\", \"evaluate this job\". The assistant reads the CV, no OpenHire tool receives it; no score, no pass or fail."
argument-hint: "[job_id]"
---

# How a posting fits my CV (匹配)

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

## Before you read the CV for the first time

OpenHire never receives the CV: no tool takes it. You, the assistant, do read it, and if you run on a cloud model its text is processed by your provider like any message the user sends you. The user hears that from you first, not from someone else later.

If `openhire/profile.md` has no line starting `cv_notice:`, say this once, in the user's language, before you open `cv.md` or take a pasted CV, and go on only when they agree:

> 做这一步我要读你的 `cv.md`。OpenHire 收不到它：它的工具不收简历，也不收姓名、电话、邮箱。读到它的是我。如果我是云端的 AI 助手，简历内容会像你平时发给我的消息一样，交给我背后的模型处理，保存不保存按这家助手的隐私设置。不想让电话、邮箱、住址经过我，可以先从 `cv.md` 里删掉，导出后自己填上。要继续吗？

> To do this I need to read your `cv.md`. OpenHire never receives it: its tools take no CV, name, phone or email. I am the one who reads it. If I am a cloud AI assistant, its text is processed by the model behind me like any message you send me, and kept or not according to this assistant's privacy settings. If you would rather keep your phone, email and address away from me, delete them from `cv.md` first and add them to the exported page yourself. Shall I go on?

When they agree, add the line `cv_notice: shown <today's date>` to `openhire/profile.md` (create the file if it is not there) and do not ask again. If they decline, do not read the file, and offer the commands that need no CV: `job-check`, `job-scan`, `job-track`, `job-pay`.

## Steps

1. `cv.md` must exist. If not, ask the user to put their CV there; do not upload it to read it.
2. The facts: `get_job` with the `job_id` for the employer's own text (follow `description_next_offset` until it is null), and `check_posting` for `requirements` and the status. A closed posting: say so before anything else.
3. Hard gates first, as a short table of what the posting says against what the CV shows: lowest required degree, fewest years, hiring track (campus or experienced), place and on-site or remote, and visas (the posting's own sentence in `visa_quote`, or "the posting does not say").
4. The evidence table, one row per requirement:

   | Requirement, in the posting's words | Required or preferred | Evidence in my CV (quoted) | Shown, partly shown, or not shown |
   |---|---|---|---|

   Quote the CV; do not paraphrase it into a better fit. What sits under a "preferred" or "nice to have" heading is preferred, not required.
5. Questions to ask the recruiter: from the card's "confirm before you apply" items and from every row marked not shown.
6. Write the section to `openhire/evaluations.md`, headed with the title, the company, the `job_id` and today's date.
7. No total, no "apply" or "do not apply". Say what is shown and what is not; the user decides. Offer `job-tailor`.

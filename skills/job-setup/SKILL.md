---
name: job-setup
description: "Set up a local job search on OpenHire (建档). Use when the user starts looking for a job, says \"帮我开始找工作\", \"我想换工作\", \"set up my job search\", or has no openhire/profile.md yet. Asks the target once, writes a profile, registers a watch on employers' own hiring systems and shows the first five postings. No OpenHire tool takes the CV."
argument-hint: "[target role and city]"
---

# Set up the job search (建档)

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

1. Look for `cv.md`. If it is missing, ask the user to save their CV there as Markdown or plain text (they can paste it into the chat and you write the file locally). Do not upload it anywhere to convert it. The search can start without it; `job-fit` and `job-tailor` need it.
2. Ask once, in one message, only what you do not already know: the role or direction; the city or cities, or remote; individual contributor or management, and how many years; which sectors (the index is strongest in autonomous driving, embodied AI and robotics, and AI infrastructure, with Hong Kong finance middle and back office as a pilot); what to leave out; whether they are a new graduate; whether they need a work visa.
3. Write `openhire/profile.md` from the answers. No name, phone or email goes in it.
4. Register the watch with `watch_intent`: the fingerprint from the profile, or `"new"`; filters from the answers (`title`, `location`, `seniority` as `ic` or `management` or a level, `sector`, `role_family`, `title_exclude`, `entry_level`). Save the returned fingerprint and `watch_id` in the profile. Tell the user what `what_happens_next` says: OpenHire never pushes; they ask you to check.
5. First look: `search_jobs` with the same filters, `envelope: true`, `limit: 5`. Show five postings, each as six items: title; company and location; pay (say so when the employer states none); why it matches; what to confirm before applying (the row's `check_before_apply`); the apply link. Give the dates as the row's `dates_in_words` sentence, not as field names. Say how many match in all (`matched`).
6. Nothing found: read the result's `headline` and `relax` counts and say which single filter to loosen. An employer the index does not carry: `list_portals` gives its own careers page; if that page is on a board OpenHire reads, `read_board` reads it now and `add_employer` keeps it in the user's own index.
7. Close with what the user can say next: check what is new (`job-scan`), check a posting before applying (`job-check`), see how it fits the CV (`job-fit`), tailor the CV (`job-tailor`), follow what was applied to (`job-track`), prepare an interview (`job-interview`), look at pay (`job-pay`).

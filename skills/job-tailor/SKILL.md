---
name: job-tailor
description: "Tailor my CV to one posting and export a clean one-page web page that prints to PDF (改简历). Use for \"按这个岗位改简历\", \"帮我改简历\", \"导出简历 PDF\", \"tailor my CV\", \"make a resume for this job\". Reorders and rewords what is already in cv.md and never fabricates. The assistant reads the CV; no OpenHire tool receives it."
argument-hint: "[job_id]"
---

# Tailor the CV and export it (改简历)

## Before you start

This skill uses the OpenHire MCP tools (`search_jobs`, `check_posting` and the others named below). If they are not available in this session, stop and tell the user to add the server once, then start a new chat:

- nothing to install: an MCP server of type streamable HTTP at `https://openhire-vlny.onrender.com/mcp`, no token;
- or on this machine: command `uvx`, arguments `openhire serve` (needs uv).

Do not put a web search in a tool's place. A search result is a photo of a page, often an old one; it cannot say whether a posting is still up today.

Answer in the language the user writes in. When the message gives no language to go by (only a job id or a link), use the language of `openhire/profile.md`; with no profile, the language the posting is written in.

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

1. Read the posting (`get_job` with the `job_id`; for a board outside the index, `read_board` with `ats_job_id`) and read `cv.md`.
2. From `cv.md` only: put the evidence the posting asks for first, and use the posting's own terms where the CV truly supports them.
3. Reformulate, never fabricate: no new employer, title, date, number or skill. When the posting asks for something the CV does not show, leave it out and tell the user.
4. Write `openhire/cv-<job_id>.md` (write `-` for `:` in the file name). Show what changed: what moved up, what was reworded, what was left out and why.
5. Export. Read the template that ships with this skill: `${CLAUDE_SKILL_DIR}/templates/cv-zh.html` for a Chinese CV, `${CLAUDE_SKILL_DIR}/templates/cv-en.html` for an English one (if that variable shows unfilled, the `templates` folder sits beside this file). Replace every `{{...}}` with the tailored content, delete any block that has nothing to hold, search the result for `{{` so that no placeholder is left, and write `openhire/cv-<job_id>.html`. If `cv.md` carries no phone, email or address, do not ask for them: put `（电话 · 邮箱：导出后自己填）` or `(phone · email: add yours here)` on the contact line and tell the user to type them into the file before printing. Tell the user: open it in a browser, print, save as PDF; it is laid out for one A4 page and prints on Letter too.
6. On request, a note of under 300 characters to a recruiter or hiring manager, built on one true match between the CV and the posting, written to `openhire/outreach.md`. The user sends it. You never send it, never open a platform, never log in.

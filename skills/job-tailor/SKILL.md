---
name: job-tailor
description: "Tailor my CV to one posting and export a clean one-page web page that prints to PDF (改简历). Use for \"按这个岗位改简历\", \"帮我改简历\", \"导出简历 PDF\", \"tailor my CV\", \"make a resume for this job\". Reorders and rewords what is already in cv.md, never fabricates, and the file never leaves the machine."
argument-hint: "[job_id]"
---

# Tailor the CV and export it (改简历)

## Before you start

This skill uses the OpenHire MCP tools (`search_jobs`, `check_posting` and the others named below). If they are not available in this session, stop and tell the user to add the server once, then start a new chat:

- nothing to install: an MCP server of type streamable HTTP at `https://openhire-vlny.onrender.com/mcp`, no token;
- or on this machine: command `uvx`, arguments `openhire serve` (needs uv).

Do not put a web search in a tool's place. A search result is a photo of a page, often an old one; it cannot say whether a posting is still up today.

Answer in the language the user writes in.

## Two rules that never bend

1. Never pass the CV, its text, the user's name, email, phone, address or any file to an OpenHire tool. Tools take only a `job_id`, a company name, search filters, a careers-page URL or an anonymous fingerprint. If a step seems to need the CV on a server, it does not: do it here, on this machine.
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

1. Read the posting (`get_job` with the `job_id`; for a board outside the index, `read_board` with `ats_job_id`) and read `cv.md`.
2. From `cv.md` only: put the evidence the posting asks for first, and use the posting's own terms where the CV truly supports them.
3. Reformulate, never fabricate: no new employer, title, date, number or skill. When the posting asks for something the CV does not show, leave it out and tell the user.
4. Write `openhire/cv-<job_id>.md` (write `-` for `:` in the file name). Show what changed: what moved up, what was reworded, what was left out and why.
5. Export. Read the template that ships with this skill: `${CLAUDE_SKILL_DIR}/templates/cv-zh.html` for a Chinese CV, `${CLAUDE_SKILL_DIR}/templates/cv-en.html` for an English one (if that variable shows unfilled, the `templates` folder sits beside this file). Replace every `{{...}}` with the tailored content, delete any block that has nothing to hold, search the result for `{{` so that no placeholder is left, and write `openhire/cv-<job_id>.html`. Tell the user: open it in a browser, print, save as PDF; it is laid out for one A4 page and prints on Letter too.
6. On request, a note of under 300 characters to a recruiter or hiring manager, built on one true match between the CV and the posting, written to `openhire/outreach.md`. The user sends it. You never send it, never open a platform, never log in.

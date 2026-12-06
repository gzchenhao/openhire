---
name: job-interview
description: "Prepare for an interview (面试): a bank of true STAR stories from my CV, and a one-page brief on the posting and on what the employer's own system shows about its recent hiring. Use for \"帮我准备面试\", \"面试故事\", \"面试前了解一下这家公司\", \"interview prep\", \"prepare me for this interview\"."
argument-hint: "[job_id]"
---

# Prepare for an interview (面试)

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

1. Stories. From `cv.md` and what the user tells you, write STAR plus reflection stories (situation, task, action, result, what you would do differently) to `openhire/stories.md`, each tagged with the requirements it answers. Real events only. When a number or a detail is missing, ask; do not guess.
2. The brief, to `openhire/interview-<job_id>.md`. From `get_job`: the duties and requirements in the posting's own words, each mapped to a story or marked "no story yet". From `check_posting`: how long the posting has been up, the same role in other places, and the employer's last 30 days in its own words. These are counts from the employer's system, not a forecast about the company.
3. Questions to ask the interviewer, built from what was measured and phrased as questions, never as accusations. Up for many days: how long has the role been open and where is the process now. The same role in several cities: which team and place is this one for. Many postings published or taken down lately: how is the team changing this quarter. No pay stated: what is the range for this level.
4. What they may ask: label it "likely areas" drawn from the posting's text. Do not present guesses as known interview questions.

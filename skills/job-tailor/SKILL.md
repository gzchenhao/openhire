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

1. Read the posting (`get_job` with the `job_id`; for a board outside the index, `read_board` with `ats_job_id`) and read `cv.md`.
2. From `cv.md` only: put the evidence the posting asks for first, and use the posting's own terms where the CV truly supports them.
3. Reformulate, never fabricate: no new employer, title, date, number or skill. When the posting asks for something the CV does not show, leave it out and tell the user.
4. Write `openhire/cv-<job_id>.md` (write `-` for `:` in the file name). Show what changed: what moved up, what was reworded, what was left out and why.
5. Export. The page template is printed at the end of this file, one for a Chinese CV and one for an English one. Copy it from there; do not go looking for a template file (the same two pages sit in this skill's `templates` folder, which a session is often not allowed to read because it is outside the user's folder). Replace every `{{...}}` with the tailored content, delete any block that has nothing to hold, search the result for `{{` so that no placeholder is left, and write `openhire/cv-<job_id>.html`. Carry the CV's own wording over as it stands: dates, names and the words between them (`2018 至 2020` stays `2018 至 2020`; do not turn `至` or `to` into a dash). The only changes are the ones step 2 made. If `cv.md` carries no phone, email or address, do not ask for them: put `（电话 · 邮箱：导出后自己填）` or `(phone · email: add yours here)` on the contact line and tell the user to type them into the file before printing. Tell the user: open it in a browser, print, save as PDF; it is laid out for one A4 page and prints on Letter too.
6. On request, a note of under 300 characters to a recruiter or hiring manager, built on one true match between the CV and the posting, written to `openhire/outreach.md`. The user sends it. You never send it, never open a platform, never log in.

## The page templates

Use the one in the CV's language. Everything in `{{...}}` is a place for content from the tailored CV; nothing else in the page needs changing.

### Chinese CV (`templates/cv-zh.html`)

````html
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{姓名}} · 简历</title>
<style>
  :root { --ink: #1b1d21; --soft: #5b616b; --line: #d5d8dd; --accent: #1f3a5f; }
  * { box-sizing: border-box; }
  html { background: #eceef1; }
  body { margin: 0; color: var(--ink); font: 10.5pt/1.5 "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .sheet { width: 210mm; min-height: 297mm; margin: 10mm auto; padding: 14mm 16mm; background: #fff; box-shadow: 0 1px 6px rgba(0, 0, 0, .12); }
  header { border-bottom: 1.5pt solid var(--accent); padding-bottom: 7pt; margin-bottom: 9pt; }
  h1 { margin: 0; font-size: 21pt; line-height: 1.2; letter-spacing: .02em; }
  .target { margin: 3pt 0 0; font-size: 11pt; color: var(--accent); font-weight: 600; }
  .contact { margin: 3pt 0 0; font-size: 9.5pt; color: var(--soft); }
  section { margin-top: 10pt; }
  h2 { margin: 0 0 4pt; font-size: 10pt; color: var(--accent); letter-spacing: .12em; border-bottom: .5pt solid var(--line); padding-bottom: 2pt; }
  article { margin-top: 6pt; break-inside: avoid; }
  .row { display: flex; justify-content: space-between; align-items: baseline; gap: 12pt; }
  h3 { margin: 0; font-size: 10.5pt; font-weight: 700; }
  .when { flex: none; font-size: 9.5pt; color: var(--soft); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .where { margin: 0; font-size: 9.5pt; color: var(--soft); }
  p { margin: 2pt 0 0; }
  ul { margin: 3pt 0 0; padding-left: 13pt; }
  li { margin: 1.5pt 0; }
  .skills { margin: 0; padding: 0; list-style: none; }
  .skills li { margin: 2pt 0; }
  .skills b { display: inline-block; min-width: 5.5em; color: var(--soft); font-weight: 600; }
  @page { size: A4; margin: 13mm 15mm; }
  @media print {
    html { background: #fff; }
    .sheet { width: auto; min-height: 0; margin: 0; padding: 0; box-shadow: none; }
  }
  @media screen and (max-width: 820px) {
    .sheet { width: auto; min-height: 0; margin: 0; padding: 20px 16px; box-shadow: none; }
    .row { flex-wrap: wrap; gap: 0 12pt; }
  }
</style>
</head>
<body>
<!--
  给填写这份模板的助手：
  1. 只用 cv.md 里已有的内容。不新增雇主、职位、日期、数字、技能。
  2. 每个 {{...}} 都要换成真实内容。没有内容的条目或整块 <section> 直接删掉。
  3. 条目可以按需要复制（<article>、<li>）。与这个岗位最相关的放最前面。
  4. 一页为限。放不下时先删最早、与岗位最无关的条目，不要缩小字号。
  5. 填完后全文搜索两个左花括号，一个都不能剩，然后删掉这段注释。
  这个文件只留在用户自己的电脑上，由用户自己打开、打印成 PDF。
-->
<main class="sheet">
  <header>
    <h1>{{姓名}}</h1>
    <p class="target">{{求职方向，一行。例：感知算法工程师 · 上海}}</p>
    <p class="contact">{{手机}} · {{邮箱}} · {{所在城市}} · {{个人主页或代码仓库，没有就删}}</p>
  </header>

  <section>
    <h2>个人概述</h2>
    <p>{{两到三句：工作年限、方向、与这个岗位最相关的一项成果。}}</p>
  </section>

  <section>
    <h2>工作经历</h2>
    <article>
      <div class="row"><h3>{{公司}} · {{职位}}</h3><span class="when">{{2022.07 至今}}</span></div>
      <p class="where">{{部门或团队 · 城市，没有就删}}</p>
      <ul>
        <li>{{做了什么，用什么做的，结果是什么。cv.md 里有数字就写数字。}}</li>
        <li>{{第二条}}</li>
        <li>{{第三条}}</li>
      </ul>
    </article>
    <article>
      <div class="row"><h3>{{公司}} · {{职位}}</h3><span class="when">{{2019.07 至 2022.06}}</span></div>
      <ul>
        <li>{{第一条}}</li>
        <li>{{第二条}}</li>
      </ul>
    </article>
  </section>

  <section>
    <h2>项目经历</h2>
    <article>
      <div class="row"><h3>{{项目名}} · {{你的角色}}</h3><span class="when">{{起止年月}}</span></div>
      <ul>
        <li>{{项目解决什么问题，你负责哪一部分，结果是什么。}}</li>
      </ul>
    </article>
  </section>

  <section>
    <h2>教育背景</h2>
    <article>
      <div class="row"><h3>{{学校}} · {{学位}} · {{专业}}</h3><span class="when">{{2015.09 至 2019.06}}</span></div>
      <p class="where">{{论文、奖项或相关课程，没有就删}}</p>
    </article>
  </section>

  <section>
    <h2>技能</h2>
    <ul class="skills">
      <li><b>{{类别}}</b>{{这个岗位点名要的、cv.md 里也确实有的，放最前}}</li>
      <li><b>{{类别}}</b>{{其他}}</li>
      <li><b>语言</b>{{中文母语，英语可作工作语言。照 cv.md 写}}</li>
    </ul>
  </section>
</main>
</body>
</html>
````

### English CV (`templates/cv-en.html`)

````html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{Full name}} · CV</title>
<style>
  :root { --ink: #1b1d21; --soft: #5b616b; --line: #d5d8dd; --accent: #1f3a5f; }
  * { box-sizing: border-box; }
  html { background: #eceef1; }
  body { margin: 0; color: var(--ink); font: 10.5pt/1.5 -apple-system, "Segoe UI", "Helvetica Neue", Helvetica, Arial, sans-serif; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .sheet { width: 210mm; min-height: 297mm; margin: 10mm auto; padding: 14mm 16mm; background: #fff; box-shadow: 0 1px 6px rgba(0, 0, 0, .12); }
  header { border-bottom: 1.5pt solid var(--accent); padding-bottom: 7pt; margin-bottom: 9pt; }
  h1 { margin: 0; font-size: 21pt; line-height: 1.2; letter-spacing: .02em; }
  .target { margin: 3pt 0 0; font-size: 11pt; color: var(--accent); font-weight: 600; }
  .contact { margin: 3pt 0 0; font-size: 9.5pt; color: var(--soft); }
  section { margin-top: 10pt; }
  h2 { margin: 0 0 4pt; font-size: 10pt; color: var(--accent); letter-spacing: .12em; text-transform: uppercase; border-bottom: .5pt solid var(--line); padding-bottom: 2pt; }
  article { margin-top: 6pt; break-inside: avoid; }
  .row { display: flex; justify-content: space-between; align-items: baseline; gap: 12pt; }
  h3 { margin: 0; font-size: 10.5pt; font-weight: 700; }
  .when { flex: none; font-size: 9.5pt; color: var(--soft); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .where { margin: 0; font-size: 9.5pt; color: var(--soft); }
  p { margin: 2pt 0 0; }
  ul { margin: 3pt 0 0; padding-left: 13pt; }
  li { margin: 1.5pt 0; }
  .skills { margin: 0; padding: 0; list-style: none; }
  .skills li { margin: 2pt 0; }
  .skills b { display: inline-block; min-width: 7.5em; color: var(--soft); font-weight: 600; }
  @page { size: A4; margin: 13mm 15mm; }
  @media print {
    html { background: #fff; }
    .sheet { width: auto; min-height: 0; margin: 0; padding: 0; box-shadow: none; }
  }
  @media screen and (max-width: 820px) {
    .sheet { width: auto; min-height: 0; margin: 0; padding: 20px 16px; box-shadow: none; }
    .row { flex-wrap: wrap; gap: 0 12pt; }
  }
</style>
</head>
<body>
<!--
  For the assistant filling this template:
  1. Use only what is already in cv.md. No new employer, title, date, number or skill.
  2. Replace every {{...}} with real content. Delete any entry or whole <section> that has nothing to hold.
  3. Copy entries as needed (<article>, <li>). What this posting asks for goes first.
  4. One page. When it does not fit, drop the oldest and least relevant entries; do not shrink the type.
  5. When done, search the file for two opening braces: none may be left. Then delete this comment.
  This file stays on the user's own machine. The user opens it and prints it to PDF.
-->
<main class="sheet">
  <header>
    <h1>{{Full name}}</h1>
    <p class="target">{{Target, one line. Example: Perception Engineer · Bay Area}}</p>
    <p class="contact">{{Phone}} · {{Email}} · {{City}} · {{Site or code repository, or delete}}</p>
  </header>

  <section>
    <h2>Summary</h2>
    <p>{{Two or three sentences: years, field, and the one result most relevant to this posting.}}</p>
  </section>

  <section>
    <h2>Experience</h2>
    <article>
      <div class="row"><h3>{{Company}} · {{Title}}</h3><span class="when">{{Jul 2022 to present}}</span></div>
      <p class="where">{{Team · City, or delete}}</p>
      <ul>
        <li>{{What you did, with what, and the result. Use the numbers cv.md has.}}</li>
        <li>{{Second point}}</li>
        <li>{{Third point}}</li>
      </ul>
    </article>
    <article>
      <div class="row"><h3>{{Company}} · {{Title}}</h3><span class="when">{{Jul 2019 to Jun 2022}}</span></div>
      <ul>
        <li>{{First point}}</li>
        <li>{{Second point}}</li>
      </ul>
    </article>
  </section>

  <section>
    <h2>Projects</h2>
    <article>
      <div class="row"><h3>{{Project}} · {{Your role}}</h3><span class="when">{{Dates}}</span></div>
      <ul>
        <li>{{The problem, the part you owned, the result.}}</li>
      </ul>
    </article>
  </section>

  <section>
    <h2>Education</h2>
    <article>
      <div class="row"><h3>{{School}} · {{Degree}} · {{Field}}</h3><span class="when">{{Sep 2015 to Jun 2019}}</span></div>
      <p class="where">{{Thesis, honours or relevant courses, or delete}}</p>
    </article>
  </section>

  <section>
    <h2>Skills</h2>
    <ul class="skills">
      <li><b>{{Group}}</b>{{What this posting names and cv.md truly has, first}}</li>
      <li><b>{{Group}}</b>{{The rest}}</li>
      <li><b>Languages</b>{{As cv.md says}}</li>
    </ul>
  </section>
</main>
</body>
</html>
````

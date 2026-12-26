"""Write skills/<name>/SKILL.md for the eight job-search commands (0.9.0, reports/161).

The eight skills share three blocks word for word (what to do when the OpenHire tools are
missing, the two rules that never bend, the files in the user's folder). They are written
from this one script so the shared blocks cannot drift; tests/test_skills.py fails when a
file on disk differs from what this script writes.

    python scripts/build_skills.py          # rewrite skills/
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOSTED = "https://openhire-vlny.onrender.com/mcp"

BEFORE = f"""## Before you start

This skill uses the OpenHire MCP tools (`search_jobs`, `check_posting` and the others named below). If they are not available in this session, stop and tell the user to add the server once, then start a new chat:

- nothing to install: an MCP server of type streamable HTTP at `{HOSTED}`, no token;
- or on this machine: command `uvx`, arguments `openhire serve` (needs uv).

Do not put a web search in a tool's place. A search result is a photo of a page, often an old one; it cannot say whether a posting is still up today.

Answer in the language the user writes in. When the message gives no language to go by (only a job id or a link), use the language of `openhire/profile.md`; with no profile, the language the posting is written in. Keep the whole answer in that one language: put any sentence you take from a tool result or from these instructions into it, and leave only names, ids, commands and file paths as they are.
"""

RULES = """## Two rules that never bend

1. Never pass the CV, its text, the user's name, email, phone, address or any file to an OpenHire tool. Tools take only a `job_id`, a company name, search filters, a careers-page URL or an anonymous fingerprint. If a step seems to need the CV on a server, it does not: do it yourself, from the file in the user's folder.
2. Report what was measured, never a verdict. Do not give a posting a score, do not tell the user to apply or not to, and never call a posting fake, a ghost or 僵尸岗. A long time open is a measured fact; the reason is not something anyone outside the employer can see.
"""

FILES = """## Files (in the folder the user is working in)

| File | What it is | Who writes it |
|---|---|---|
| `cv.md` | The user's real CV. The source of truth. | The user. You never invent anything in it. |
| `openhire/profile.md` | Target role, city, level, sectors, exclusions, and the anonymous fingerprint. | You, from what the user says. |
| `openhire/applications.md` | One line per posting the user applied to. | You, when the user says they applied. |
| `openhire/` (everything else) | Saved checks, fit tables, tailored CVs, stories. | You. |

The fingerprint is an anonymous key for watches and noted postings. Read it from `openhire/profile.md`. If there is none, pass `"new"` to `watch_intent` and save the one the server returns; never make one up. If a file this skill needs does not exist yet, say which one and offer `job-setup`.
"""

CV_NOTICE = """## Before you read the CV for the first time

OpenHire never receives the CV: no tool takes it. You, the assistant, do read it, and if you run on a cloud model its text is processed by your provider like any message the user sends you. The user hears that from you first, not from someone else later.

If `openhire/profile.md` has no line starting `cv_notice:`, say this once, in the user's language, before you open `cv.md` or take a pasted CV, and go on only when they agree:

> 做这一步我要读你的 `cv.md`。OpenHire 收不到它：它的工具不收简历，也不收姓名、电话、邮箱。读到它的是我。如果我是云端的 AI 助手，简历内容会像你平时发给我的消息一样，交给我背后的模型处理，保存不保存按这家助手的隐私设置。不想让电话、邮箱、住址经过我，可以先从 `cv.md` 里删掉，导出后自己填上。要继续吗？

> To do this I need to read your `cv.md`. OpenHire never receives it: its tools take no CV, name, phone or email. I am the one who reads it. If I am a cloud AI assistant, its text is processed by the model behind me like any message you send me, and kept or not according to this assistant's privacy settings. If you would rather keep your phone, email and address away from me, delete them from `cv.md` first and add them to the exported page yourself. Shall I go on?

When they agree, add the line `cv_notice: shown <today's date>` to `openhire/profile.md` (create the file if it is not there) and do not ask again. If they decline, do not read the file, and offer the commands that need no CV: `job-check`, `job-scan`, `job-track`, `job-pay`.
"""

# The commands that have the assistant read cv.md.
READS_CV = ("job-setup", "job-fit", "job-tailor", "job-interview")

SIX_ITEMS = ("each as six items: title; company and location; pay (say so when the employer states none); why it matches; "
             "what to confirm before applying (the row's `check_before_apply`); the apply link. Give the dates as the row's "
             "`dates_in_words` sentence, not as field names")

SKILLS: dict[str, dict[str, str]] = {
    "job-setup": {
        "description": (
            "Set up a local job search on OpenHire (建档). Use when the user starts looking for a job, says "
            "\"帮我开始找工作\", \"我想换工作\", \"set up my job search\", or has no openhire/profile.md yet. Asks the target once, "
            "writes a profile, registers a watch on employers' own hiring systems and shows the first five postings. "
            "No OpenHire tool takes the CV."),
        "hint": "[target role and city]",
        "title": "Set up the job search (建档)",
        "body": f"""## Steps

1. Look for `cv.md`. If it is missing, ask the user to save their CV there as Markdown or plain text (they can paste it into the chat and you write the file locally). Do not upload it anywhere to convert it. The search can start without it; `job-fit` and `job-tailor` need it.
2. Ask once, in one message, only what you do not already know: the role or direction; the city or cities, or remote; individual contributor or management, and how many years; which sectors (the index is strongest in autonomous driving, embodied AI and robotics, and AI infrastructure, with Hong Kong finance middle and back office as a pilot); what to leave out; whether they are a new graduate; whether they need a work visa.
3. Write `openhire/profile.md` from the answers. No name, phone or email goes in it.
4. Register the watch with `watch_intent`: the fingerprint from the profile, or `"new"`; filters from the answers (`title`, `location`, `seniority` as `ic` or `management` or a level, `sector`, `role_family`, `title_exclude`, `entry_level`). Save the returned fingerprint and `watch_id` in the profile. Tell the user what `what_happens_next` says: OpenHire never pushes; they ask you to check.
5. First look: `search_jobs` with the same filters, `envelope: true`, `limit: 5`. Show five postings, {SIX_ITEMS}. Say how many match in all (`matched`).
6. Nothing found: read the result's `headline` and `relax` counts and say which single filter to loosen. An employer the index does not carry: `list_portals` gives its own careers page; if that page is on a board OpenHire reads, `read_board` reads it now and `add_employer` keeps it in the user's own index.
7. Close with what the user can say next: check what is new (`job-scan`), check a posting before applying (`job-check`), see how it fits the CV (`job-fit`), tailor the CV (`job-tailor`), follow what was applied to (`job-track`), prepare an interview (`job-interview`), look at pay (`job-pay`).
""",
    },
    "job-scan": {
        "description": (
            "What is new for my job search (扫岗). Use when the user says \"检查一下\", \"这周有什么新岗位\", \"有新岗位吗\", "
            "\"any new postings\", or on a routine check. Pulls what appeared in employers' own hiring systems since the last "
            "check, at most five at a time, with the employer's real posting date and days open."),
        "hint": "",
        "title": "What is new (扫岗)",
        "body": f"""## Steps

1. Read `openhire/profile.md` for the fingerprint and the targets. No profile: offer `job-setup`.
2. Call `check_watches` with the fingerprint and quote its `summary`. A first pull is a baseline of postings that were already live: say so, and never report it as "N new postings appeared".
3. If the result says there is no watch under this fingerprint, the hosted server was redeployed and lost it (`hosted_reset_note`): register it again from the profile with `watch_intent` and the same fingerprint, and tell the user the next check starts from a fresh baseline.
4. Show at most five postings, {SIX_ITEMS}. Then offer more.
5. For "what did employers publish this week": `search_jobs` with the profile's filters plus `posted_within_days: 7` and `envelope: true`; quote `matched`.
6. List postings that have been up unusually long separately, with the number of days, without concluding anything from it.
7. When the user changes what they want, change the watch with `manage_watch` (`update`), not a second `watch_intent`. Offer `job-check` on any posting they like.
""",
    },
    "job-check": {
        "description": (
            "Check a posting before applying (投前体检): is it still up, how long has it been up, what the employer published "
            "and took down lately, the stated pay beside comparable postings, what it requires, and whether the company is "
            "what it says. Use when the user pastes a posting, a link, or a company and a title and asks \"这个岗位还在招吗\", "
            "\"靠谱吗\", \"投之前帮我查一下\", \"is this job still open\", \"check this posting\". Facts with dates, never a verdict."),
        "hint": "[job_id, or company and title, or a careers-page URL]",
        "title": "Check a posting before applying (投前体检)",
        "body": """## Steps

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
""",
    },
    "job-fit": {
        "description": (
            "How a posting fits my CV (匹配), as an evidence table: each requirement in the posting's own words, whether it is "
            "required or only preferred, and the line of my CV that shows it or \"not shown\". Use for \"我适合这个岗位吗\", "
            "\"帮我评估这个岗位\", \"how well do I fit\", \"evaluate this job\". The assistant reads the CV, no OpenHire tool receives it; no score, no pass or fail."),
        "hint": "[job_id]",
        "title": "How a posting fits my CV (匹配)",
        "body": """## Steps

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
""",
    },
    "job-tailor": {
        "description": (
            "Tailor my CV to one posting and export a clean one-page web page that prints to PDF (改简历). Use for "
            "\"按这个岗位改简历\", \"帮我改简历\", \"导出简历 PDF\", \"tailor my CV\", \"make a resume for this job\". Reorders and rewords "
            "what is already in cv.md and never fabricates. The assistant reads the CV; no OpenHire tool receives it."),
        "hint": "[job_id]",
        "title": "Tailor the CV and export it (改简历)",
        "body": """## Steps

1. Read the posting (`get_job` with the `job_id`; for a board outside the index, `read_board` with `ats_job_id`) and read `cv.md`.
2. From `cv.md` only: put the evidence the posting asks for first, and use the posting's own terms where the CV truly supports them.
3. Reformulate, never fabricate: no new employer, title, date, number or skill. When the posting asks for something the CV does not show, leave it out and tell the user.
4. Write `openhire/cv-<job_id>.md` (write `-` for `:` in the file name). Show what changed: what moved up, what was reworded, what was left out and why.
5. Export. The page template is printed at the end of this file, one for a Chinese CV and one for an English one. Copy it from there; do not go looking for a template file (the same two pages sit in this skill's `templates` folder, which a session is often not allowed to read because it is outside the user's folder). Replace every `{{...}}` with the tailored content, delete any block that has nothing to hold, search the result for `{{` so that no placeholder is left, and write `openhire/cv-<job_id>.html`. Carry the CV's own wording over as it stands: dates, names and the words between them (`2018 至 2020` stays `2018 至 2020`; do not turn `至` or `to` into a dash). The only changes are the ones step 2 made. If `cv.md` carries no phone, email or address, do not ask for them: put `（电话 · 邮箱：导出后自己填）` or `(phone · email: add yours here)` on the contact line and tell the user to type them into the file before printing. Tell the user: open it in a browser, print, save as PDF; it is laid out for one A4 page and prints on Letter too.
6. On request, a note of under 300 characters to a recruiter or hiring manager, built on one true match between the CV and the posting, written to `openhire/outreach.md`. The user sends it. You never send it, never open a platform, never log in.
""",
    },
    "job-track": {
        "description": (
            "Follow what I applied to (追踪): record applications, then tell me which postings were taken down so I can stop "
            "waiting, and build a local dashboard page. Use for \"我投了这几个\", \"我投的岗位还在吗\", \"已读不回\", \"投了没回音\", "
            "\"which of my applications are still open\", \"生成求职看板\". Says whether a posting is still up, never whether the "
            "employer read the application."),
        "hint": "[job_ids applied to]",
        "title": "Follow what I applied to (追踪)",
        "body": """## Steps

1. Record. When the user says they applied, append a line to `openhire/applications.md` (date, `job_id`, company, title) and call `check_applications` with the fingerprint and `add_job_ids`. Only postings from the index have a `job_id`; keep the others in the file and say OpenHire cannot follow them.
2. Status. `check_applications` with the fingerprint. Quote its `summary`, then a table: closed first (stop waiting on these), then not seen for 30 days, then still up with the days. Still up does not mean a reply is coming, only that the posting was not withdrawn.
3. If the result lists fewer postings than the file, the hosted server was redeployed and lost them: add them again from the file and say so.
4. A posting still up, noted ten days ago or more, no reply: offer to draft a short follow-up for the user to send themselves. Never say the employer ignored them; nobody can see an employer's inbox.
5. The dashboard. When a shell is available and OpenHire runs on this machine, run `uvx openhire dashboard --fingerprint "<fingerprint>" --out openhire/dashboard.html` and tell the user to open the file: one page with every noted posting and every watch, built locally, uploaded nowhere. Use whichever shell tool this session has (on Windows that is often PowerShell, not Bash; the command is the same). If the session will not let you run it, do not try another way: give the user that one line to run themselves, and write the same table to `openhire/dashboard.md` meanwhile. When the tools come from the hosted address (results carry `hosted_reset_note`), the records are not on this machine: write the same table to `openhire/dashboard.md` instead.
6. Note each status change in `openhire/applications.md` with its date.
7. An authorization the user says they never gave, or gave for the wrong posting: confirm which posting with them, then call `check_applications` with `withdraw_job_ids`. It is marked withdrawn, not deleted, and it does not recall anything they already sent on the employer's site.
""",
    },
    "job-interview": {
        "description": (
            "Prepare for an interview (面试): a bank of true STAR stories from my CV, and a one-page brief on the posting and "
            "on what the employer's own system shows about its recent hiring. Use for \"帮我准备面试\", \"面试故事\", \"面试前了解一下这家公司\", "
            "\"interview prep\", \"prepare me for this interview\"."),
        "hint": "[job_id]",
        "title": "Prepare for an interview (面试)",
        "body": """## Steps

1. Stories. From `cv.md` and what the user tells you, write STAR plus reflection stories (situation, task, action, result, what you would do differently) to `openhire/stories.md`, each tagged with the requirements it answers. Real events only. When a number or a detail is missing, ask; do not guess.
2. The brief, to `openhire/interview-<job_id>.md`. From `get_job`: the duties and requirements in the posting's own words, each mapped to a story or marked "no story yet". From `check_posting`: how long the posting has been up, the same role in other places, and the employer's last 30 days in its own words. These are counts from the employer's system, not a forecast about the company.
3. Questions to ask the interviewer, built from what was measured and phrased as questions, never as accusations. Up for many days: how long has the role been open and where is the process now. The same role in several cities: which team and place is this one for. Many postings published or taken down lately: how is the team changing this quarter. No pay stated: what is the range for this level.
4. What they may ask: label it "likely areas" drawn from the posting's text. Do not present guesses as known interview questions.
""",
    },
    "job-pay": {
        "description": (
            "Pay for a role (谈薪): what the employer itself states, beside what comparable live postings state, low and high "
            "ends separately. Use for \"这个薪资合理吗\", \"帮我看看薪资\", \"谈薪\", \"what does this role pay\", \"salary range for this job\". "
            "Employer-published ranges only, not offers, and never a verdict."),
        "hint": "[job_id, or role, level and currency]",
        "title": "Pay, from what employers publish (谈薪)",
        "body": """## Steps

1. One posting: `check_posting` with the `job_id` and quote the pay section of its card as it is.
2. A market question: `salary_benchmark`. `currency` is required and currencies are never mixed. Narrow with `role_family`, `seniority`, `sector`, `location`, `years_min`, `years_max`. Report the low ends and the high ends separately (p25, median, p75). Under 20 postings there are no quantiles: give the count and say so.
3. Say the limits every time: these are ranges employers publish, not offers; most postings in China state none; a monthly figure is multiplied by 12 and a 13th or 14th month is not added; groups follow the level in the title and the years the posting asks for, not a company's internal grade.
4. Never "below market, do not apply". Give the numbers, then what to ask: bonus, equity, the 13th month, the level the offer is at.
5. If the user wants to keep it, write it to `openhire/pay-<job_id>.md`.
""",
    },
}


TEMPLATES = (("Chinese CV", "cv-zh.html"), ("English CV", "cv-en.html"))


def templates_block() -> str:
    """The two CV pages, printed into the tailor command itself. The files in
    skills/job-tailor/templates are the source; a session run without permission to read
    outside the user's folder could not open them from the plugin cache (the local test of
    2026-12-08, plugin 0.9.5), so the command carries their text."""
    out = ["## The page templates\n",
           "Use the one in the CV's language. Everything in `{{...}}` is a place for content from the tailored CV; "
           "nothing else in the page needs changing.\n"]
    for label, name in TEMPLATES:
        page = (ROOT / "skills" / "job-tailor" / "templates" / name).read_text(encoding="utf-8").rstrip("\n")
        out.append(f"### {label} (`templates/{name}`)\n\n````html\n{page}\n````\n")
    return "\n".join(out)


def render(name: str) -> str:
    s = SKILLS[name]
    # The description is written as a JSON string, which is also a YAML double-quoted scalar:
    # several of them contain ": " and quotes, which a plain YAML scalar cannot hold.
    front = ["---", f"name: {name}", "description: " + json.dumps(s["description"], ensure_ascii=False)]
    if s["hint"]:
        front.append(f'argument-hint: "{s["hint"]}"')
    front.append("---")
    notice = CV_NOTICE + "\n" if name in READS_CV else ""
    tail = "\n" + templates_block() if name == "job-tailor" else ""
    return "\n".join(front) + f"\n\n# {s['title']}\n\n" + BEFORE + "\n" + RULES + "\n" + FILES + "\n" + notice + s["body"] + tail


def main() -> None:
    for name in SKILLS:
        path = ROOT / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(name), encoding="utf-8")
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()

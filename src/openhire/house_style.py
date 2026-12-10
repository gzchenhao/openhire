"""One look for every OpenHire page, taken from EarlyTip's layout spec (2026-11-01).

The 查公司 page was restyled first, to match EarlyTip's daily brief; the maintainer then asked
for every page to carry the same look ("they are the same gene"). This module is the single
copy: scripts/apply_house_style.py writes it into the static pages under docs/ (and their
packaged twins), portals_page.py and hosted.landing_html() embed it when they render, and
tests/test_house_style.py fails when any page drifts from it.

What it is: the spec's colours as variables, system Chinese fonts at 15px / 1.75, an 860px
column, a sticky top bar with the current page as a brick-red pill, section headings with a
3px red bar, thin #e0e0d8 rules, #1a6496 links without underline, white cards with one shade
of shadow for code and tables. Brick red is for the brand, the bar, the pill and headings,
never for body text. No dark mode (EarlyTip has none). On a phone, table rows stack so no
column is squeezed to one character per line.
"""

from __future__ import annotations

import html

CSS = """/* house style: EarlyTip layout spec (2026-11-01); edit src/openhire/house_style.py, then run scripts/apply_house_style.py */
:root{--bg:#f6f6f0;--bg2:#ffffff;--fg:#1a1a1a;--fg-dim:#888;--accent:#c0392b;--link:#1a6496;--border:#e0e0d8;--max-w:860px}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:"PingFang SC","Microsoft YaHei",-apple-system,BlinkMacSystemFont,sans-serif;font-size:15px;line-height:1.75}
nav.house{position:sticky;top:0;z-index:100;background:var(--bg);border-bottom:1px solid var(--border);padding:12px 24px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
nav.house .brand{font-size:14px;font-weight:700;color:var(--fg);letter-spacing:.05em;text-decoration:none}
nav.house .brand span{color:var(--accent)}
nav.house .links{display:flex;flex-wrap:wrap;gap:14px;align-items:center;font-size:11px}
nav.house .links a{color:var(--accent);text-decoration:none}
nav.house .links .here{color:var(--accent);border:1px solid var(--accent);border-radius:12px;padding:3px 11px;background:var(--bg2)}
main{max-width:var(--max-w);margin:0 auto;padding:48px 24px 80px;counter-reset:sec}
h1{font-size:26px;font-weight:700;line-height:1.3;margin:0 0 8px}
h1+p,h1+p.dim{font-size:13px;font-weight:400;color:var(--fg-dim);line-height:1.75;margin:0 0 36px;padding:0 0 28px;border:0;border-bottom:1px solid var(--border)}
h2{font-size:15px;font-weight:700;margin:48px 0 16px;line-height:1.6}
h2::before{counter-increment:sec;content:counter(sec,decimal-leading-zero);font-size:11px;color:var(--accent);letter-spacing:.1em;font-weight:600;margin-right:10px}
h2.log::before{content:none}
h3,p.lead{font-size:13px;font-weight:700;color:var(--accent);border-left:3px solid var(--accent);padding-left:10px;margin:18px 0 8px;line-height:1.7}
p{margin:0 0 12px}
ul{list-style:none;margin:0 0 16px;padding:0}
ul>li{padding:8px 0;border-bottom:1px solid var(--border)}
ul>li:last-child{border-bottom:none}
ol{margin:0 0 16px;padding-left:1.3em}
ol>li{margin:4px 0}
li{font-size:14px;line-height:1.7}
li p{margin:0 0 4px}
a{color:var(--link);text-decoration:none;overflow-wrap:anywhere}
a:hover{text-decoration:underline}
b,strong{font-weight:700}
.dim{color:var(--fg-dim)}
p.dim{font-size:12px;color:#555;line-height:1.7;padding-left:8px;border-left:2px solid var(--border)}
.if,.c,.stop{font-size:12px;color:#555;line-height:1.7;padding-left:8px;border-left:2px solid var(--border);margin:0}
.if{margin-top:5px}
.stop{font-size:13px;font-weight:700;color:var(--accent);padding-bottom:2px;margin-bottom:12px}
hr{border:0;border-top:1px solid var(--border);margin:32px 0}
code{font-size:13px;background:var(--bg2);border:1px solid var(--border);border-radius:4px;padding:0 4px}
pre{background:var(--bg2);border:1px solid var(--border);border-radius:4px;padding:14px 18px;margin:0 0 16px;font-size:13px;line-height:1.7;white-space:pre-wrap;overflow:auto;position:relative}
pre code{background:none;border:0;padding:0;font-size:inherit}
table{width:100%;border-collapse:collapse;margin:0 0 20px;font-size:14px;line-height:1.6}
th{text-align:left;font-size:12px;font-weight:600;color:var(--fg-dim);padding:10px 12px;border-bottom:1px solid var(--border)}
td{padding:10px 12px;border-bottom:1px solid var(--border);vertical-align:top}
tr:last-child td{border-bottom:none}
button{font:inherit;font-size:12px;color:var(--accent);background:var(--bg2);border:1px solid var(--border);border-radius:12px;padding:3px 11px;cursor:pointer}
button[aria-pressed="true"]{border-color:var(--accent);font-weight:600}
.switch{display:inline-flex;gap:4px;margin-left:6px;padding-left:12px;border-left:1px solid var(--border)}
.switch button{font-size:11px;padding:2px 8px}
p.lead a{color:inherit}
.page-date{font-size:11px;color:var(--fg-dim);letter-spacing:.15em;margin:0 0 12px}
.lang-en{display:none}
html[data-lang="en"] .lang-zh{display:none}
html[data-lang="en"] .lang-en{display:block}
footer.house{border-top:1px solid var(--border);padding:24px;text-align:center;font-size:11px;color:var(--fg-dim);line-height:2}
@media (max-width:600px){
  nav.house{padding:10px 16px}
  .switch{border-left:0;padding-left:0;margin-left:0}
  main{padding:28px 16px 60px}
  h1{font-size:20px}
  thead{display:none}
  table,tbody,tr,td{display:block;width:100%}
  tr{border-bottom:1px solid var(--border);padding:6px 0}
  td{border:0;padding:4px 12px}
  td:first-child{font-weight:700}
}"""

# The top bar: (label, link, page key). Relative links resolve on github.io (/openhire/...) and
# on the hosted endpoint (which serves /connect.html, /checklist.html, ... and / for the home
# page); the employer page lives on github.io only, so it is linked absolutely.
NAV = (
    ("首页", "./", "index"),
    ("连接向导", "connect.html", "connect"),
    ("求职清单", "checklist.html", "checklist"),
    ("查公司", "check-company.html", "check-company"),
    ("读不到的门户", "portals.html", "portals"),
    ("给雇主", "https://gzchenhao.github.io/openhire/employers.html", "employers"),
)


def nav(current: str, home: str = "./", switch: bool = False) -> str:
    """The top bar, with `current` shown as the pill. `home` is where the brand links.

    With `switch`, the 中文 / English buttons sit at the right end of the bar, as EarlyTip's
    daily brief keeps everything but the page itself in the bar (reports/134)."""
    items = []
    for label, href, key in NAV:
        if key == "index":
            href = home
        if key == current:
            items.append(f'<span class="here">{html.escape(label)}</span>')
        else:
            # The company-check page keeps a bar of its own with no way back (the conditions
            # its EarlyTip column sets, tests/test_hosted.py), so it opens beside the page the
            # visitor came from instead of replacing it (issue #5).
            aside = ' target="_blank" rel="noopener"' if key == "check-company" else ""
            items.append(f'<a href="{html.escape(href, quote=True)}"{aside}>{html.escape(label)}</a>')
    if switch:
        items.append(SWITCH)
    return (f'<nav class="house"><a class="brand" href="{html.escape(home, quote=True)}">Open<span>Hire</span></a>'
            f'<span class="links">{"".join(items)}</span></nav>')


# The 中文 / English switch every bilingual page carries (reports/131: the maintainer found
# the portal directory, the employer page and the home pages had none). The choice is kept
# under the same localStorage key as the checklist and the connect guide, so picking English
# once carries across every page. Without JavaScript both blocks show and the switch hides.
SWITCH = ('<span class="switch" role="group" aria-label="语言 · Language">'
          '<button type="button" data-set="zh" aria-pressed="true">中文</button>'
          '<button type="button" data-set="en" aria-pressed="false">EN</button>'
          '</span>')
NOSCRIPT = '<noscript><style>.lang-en{display:block}.switch{display:none}</style></noscript>'


def lang_script(title_zh: str, title_en: str) -> str:
    """?lang= first, then the reader's last choice, then the browser language."""
    titles = '{zh:"%s",en:"%s"}' % (title_zh.replace('"', ""), title_en.replace('"', ""))
    return """<script>
(function(){
  var html=document.documentElement;
  var titles=%s;
  function apply(l,save){
    html.setAttribute("data-lang",l);
    html.setAttribute("lang",l==="en"?"en":"zh-CN");
    document.title=titles[l];
    var bs=document.querySelectorAll(".switch button");
    for(var i=0;i<bs.length;i++){bs[i].setAttribute("aria-pressed",bs[i].getAttribute("data-set")===l?"true":"false");}
    if(save){try{localStorage.setItem("openhire-lang",l);}catch(e){}}
  }
  var q=null;
  try{q=new URLSearchParams(location.search).get("lang");}catch(e){}
  var saved=null;
  try{saved=localStorage.getItem("openhire-lang");}catch(e){}
  var nav=(navigator.language||"").toLowerCase();
  var l=(q==="en"||q==="zh")?q:(saved==="en"||saved==="zh")?saved:(/^(zh|yue)/.test(nav)?"zh":"en");
  apply(l,false);
  var sw=document.querySelector(".switch");
  if(sw){sw.addEventListener("click",function(ev){
    var b=ev.target.closest?ev.target.closest("button"):null;
    if(b&&b.getAttribute("data-set")){apply(b.getAttribute("data-set"),true);}
  });}
})();
</script>""" % titles


# The repository is the product's front door (0.9.0, reports/161): the two home pages list the
# eight commands, and the seeker pages end with one line asking for a star. That line is on pages
# a person reads. It is never in a tool result or in the server instructions, and never on the
# 查公司 page, whose footer carries a feedback link and nothing else (tests/test_readme.py).
REPO_URL = "https://github.com/gzchenhao/openhire"
STAR_ZH = (f'<p class="dim">OpenHire 开源、免费。它帮到你的话，到 <a href="{REPO_URL}">GitHub 仓库</a>点一颗星：'
           "下一个找工作的人靠它才找得到这里。</p>")
STAR_EN = (f'<p class="dim">OpenHire is open source and free. If it helped, <a href="{REPO_URL}">star the repository on GitHub</a>: '
           "that is how the next job seeker finds it.</p>")
COMMANDS_ZH = (f'<li><p class="lead"><a href="{REPO_URL}/blob/main/README.zh-CN.md">八个求职命令</a></p>'
               "<p>找岗、投前体检、看匹配、改简历、追踪投递、备面试、看薪资。装进你的 AI 助手，每个答案都来自雇主自己的系统。</p></li>")
COMMANDS_EN = (f'<li><p class="lead"><a href="{REPO_URL}#eight-commands">Eight job-search commands</a></p>'
               "<p>Find postings, check one before you apply, see how it fits your CV, tailor the CV, follow what you applied to, "
               "prepare the interview, look at pay. Every answer comes from the employer's own system.</p></li>")

"""The repository's front door (0.9.0, reports/161). The README is two files, English and
Chinese, and its first screen is the product: the promise, a picture, eight commands, three
ways in, one line asking for a star. Pinned here: the two files stay in step, quoted numbers
are the ones in docs/numbers.json, only README.md carries version numbers, and the star line
is on pages a person reads and nowhere a tool or the server speaks."""
import asyncio
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EN = (ROOT / "README.md").read_text(encoding="utf-8")
ZH = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
COMMANDS = ["job-setup", "job-scan", "job-check", "job-fit", "job-tailor", "job-track", "job-interview", "job-pay"]
HOSTED = "https://openhire-vlny.onrender.com/mcp"


def test_the_two_readmes_link_to_each_other():
    assert EN.startswith("<!-- mcp-name: io.github.gzchenhao/openhire -->")
    assert "README.zh-CN.md" in EN.split("# OpenHire")[0]
    assert "github.com/gzchenhao/openhire#readme" in ZH.split("# OpenHire")[0]


@pytest.mark.parametrize("text", [EN, ZH], ids=["en", "zh"])
def test_first_screen_has_the_commands_and_the_three_ways_in(text):
    for name in COMMANDS:
        assert f"`{name}`" in text, name
    assert "/plugin marketplace add gzchenhao/openhire" in text and "/plugin install openhire@openhire" in text
    assert HOSTED in text
    assert '"command": "uvx", "args": ["openhire@latest", "serve"]' in text
    assert "npx skills add gzchenhao/openhire" in text
    for assistant in ("ChatGPT", "Claude", "豆包", "DeepSeek", "Cursor", "WorkBuddy"):
        assert assistant in text, assistant
    assert text.index("ChatGPT") < text.index("Cursor"), "ChatGPT is named first (copy rule 7)"
    first_screen = text.split("\n## ")[0]
    assert "docs/img/posting-check-" in first_screen, "the picture is on the first screen"
    assert "docs/integrate.md" in text


def test_the_main_sentence_is_the_fixed_one():
    # The second half was 「简历不出你的电脑」 until 0.9.7. The commands that read a CV have the
    # user's own assistant read it, so that half was not true to the letter. The sentence now
    # says what OpenHire itself can keep to in every case (reports/162 §4, reports/167).
    assert "让 AI 助手直接从雇主自己的系统里替你找工作，简历不经过我们。" in ZH
    assert "岗位还在不在，公司真不真，投之前先查一遍。" in ZH
    assert "已读不回？先看岗位还在不在。" in ZH
    assert "Let your AI assistant find jobs straight from employers' own systems. Your résumé never reaches us." in EN
    assert "Companies screen you with AI. Screen them back." in EN


def test_chinese_readme_follows_the_copy_rules():
    for banned in ("——", "—", "幽灵", "贵司", "深科技", "小公司", "僵尸岗"):
        assert banned not in ZH, banned
    assert "贵公司" in ZH and "deep tech" in ZH


def test_quoted_numbers_are_the_ones_in_numbers_json():
    n = json.loads((ROOT / "docs" / "numbers.json").read_text(encoding="utf-8"))
    day = n["generated_at"][:10]
    employers, live, grads = n["employers_with_live_postings"], n["live_postings"], n["live_postings_open_to_new_grads"]
    assert f"{employers} employers and {live:,} live postings on the {day} index" in EN
    assert f"employers%20hiring-{employers}-" in EN
    assert f"{grads} such live postings on the {day} index" in EN
    assert f"{day} 的索引里有 {employers} 家雇主、{live:,} 条在架岗位" in ZH
    assert f"{day} 的索引里这样的在架岗位有 {grads} 条" in ZH


def test_only_the_english_readme_carries_version_numbers():
    """A version in a second file is a thirteenth place to bump. README.md names the .mcpb
    (tests/test_release.py pins it); the Chinese README and the docs link to the latest release."""
    for name in ("README.zh-CN.md", "docs/reference.md", "docs/integrate.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"openhire-\d+\.\d+\.\d+\.mcpb|openhire==\d", text), name


def test_pictures_exist_and_are_referenced_by_absolute_url():
    """PyPI renders README.md too, and a relative image path is broken there."""
    for text in (EN, ZH):
        shots = re.findall(r'src="(https://raw\.githubusercontent\.com/gzchenhao/openhire/main/(docs/img/[\w.-]+))"', text)
        assert len(shots) == 3
        for _url, rel in shots:
            assert (ROOT / rel).is_file() and (ROOT / rel).stat().st_size < 600_000, rel
        assert not re.search(r'<img src="(?!https://)', text)


def test_anchors_other_pages_link_to_are_still_there():
    for anchor in ('<a id="quickstart--under-a-minute"></a>', '<a id="works-with"></a>', '<a id="employers"></a>',
                   "## For employers: claim your tenant", "## FAQ", "## Three rules this project will never break",
                   "## Eight commands"):
        assert anchor in EN, anchor
    assert "## 给雇主：认领贵公司" in ZH and "(#给雇主认领贵公司)" in ZH


def test_one_line_asks_for_a_star_in_each_readme():
    assert EN.count("give the repo a star") == 1
    assert ZH.count("点一颗星") == 1


def test_the_star_line_is_on_the_seeker_pages_and_not_on_check_company():
    from starlette.testclient import TestClient

    from openhire import hosted, house_style
    from openhire.mcp_server import mcp

    for name in ("index.html", "checklist.html", "connect.html"):
        page = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert house_style.STAR_ZH in page and house_style.STAR_EN in page, name
    home = TestClient(hosted.build_app(mcp)).get("/").text
    assert house_style.STAR_ZH in home and house_style.STAR_EN in home
    assert house_style.COMMANDS_ZH in home and house_style.COMMANDS_EN in home
    index = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert house_style.COMMANDS_ZH in index and house_style.COMMANDS_EN in index
    for name in ("docs/check-company.html", "src/openhire/pages/check-company.html"):
        page = (ROOT / name).read_text(encoding="utf-8")
        assert "点一颗星" not in page and "star the repository" not in page, name


def test_no_tool_and_no_instruction_asks_for_a_star():
    """The ask is made to a person reading a page. An assistant relaying 'please star us' inside
    an answer about jobs would be an advertisement in a tool result."""
    from openhire import cards, dashboard, hosted, prompts, service
    from openhire.mcp_server import mcp

    ask = re.compile(r"give (the|this) repo a star|star the repo|点一颗星|点个星|⭐", re.I)
    assert not ask.search(mcp.instructions or "")
    for tool in asyncio.run(mcp.list_tools()):
        assert not ask.search(tool.description or ""), tool.name
    import inspect
    for mod in (service, cards, dashboard, prompts):
        assert not ask.search(inspect.getsource(mod)), mod.__name__
    assert not ask.search(hosted.STATE_RESET_NOTE if isinstance(hosted.STATE_RESET_NOTE, str) else json.dumps(hosted.STATE_RESET_NOTE, ensure_ascii=False))


def test_integration_page_names_real_tools_and_the_real_address():
    from openhire import hosted
    from openhire.mcp_server import mcp

    page = (ROOT / "docs" / "integrate.md").read_text(encoding="utf-8")
    assert f"{hosted.DEFAULT_PUBLIC_URL}/mcp" in page and "—" not in page
    tools = {t.name for t in asyncio.run(mcp.list_tools())}
    for name in ("search_jobs", "check_posting", "get_job", "read_board", "check_applications", "check_employer",
                 "salary_benchmark", "watch_intent", "check_watches", "list_portals", "refresh_index"):
        assert name in tools and f"`{name}`" in page, name
    assert "Never pass the CV" in page and "不要把简历" in page


# --- The résumé promise is about OpenHire, and the page says who does read the CV (0.9.1) ---

# Outward text says what OpenHire receives, never what leaves the user's computer: the assistant
# that reads a CV or carries a search is the user's own, and most of them are cloud models.
OUTWARD = (
    "README.md", "README.zh-CN.md", "pyproject.toml", "server.json", "plugin.json",
    ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".cursor-plugin/plugin.json",
    "mcpb/manifest.json", "hosted/README.md",
    "docs/index.html", "docs/connect.html", "docs/checklist.html", "docs/employers.html",
    "docs/reference.md", "docs/PRIVACY.md", "docs/integrate.md",
    "src/openhire/hosted.py", "src/openhire/mcp_server.py", "src/openhire/prompts.py",
    "src/openhire/pages/connect.html", "src/openhire/pages/checklist.html",
)
STAYS_ON_THE_COMPUTER = (
    "简历不出你的电脑", "简历留在你的电脑", "搜索内容不出你的电脑", "搜索的内容不出你的电脑",
    "搜索也不出电脑", "匹配在你自己的电脑上做", "比对简历只在你电脑上做", "在本机对照",
    "résumé stays on your", "résumé never leaves your", "résumé never leaving your",
    "résumés never leave", "no résumé ever leaves", "résumé local",
    "nothing of a search leaves your", "searches stay on your", "keep searches on your computer",
    "matching runs on your machine", "matching runs locally", "only on your computer",
)


def test_no_outward_text_promises_that_the_cv_or_a_search_stays_on_the_computer():
    for name in OUTWARD:
        text = (ROOT / name).read_text(encoding="utf-8").lower()
        for claim in STAYS_ON_THE_COMPUTER:
            assert claim.lower() not in text, (name, claim)


def test_the_new_half_sentence_is_on_every_front_page():
    zh = "让 AI 助手直接从雇主自己的系统里替你找工作，简历不经过我们。"
    en = "Your résumé never reaches us."
    for name in ("docs/index.html", "docs/connect.html", "docs/checklist.html", "src/openhire/hosted.py"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert zh in text and en in text, name
    assert en in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_readmes_say_who_reads_the_cv():
    en = (ROOT / "README.md").read_text(encoding="utf-8")
    zh = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
    assert "have your own assistant read your CV" in en and "A cloud assistant processes what it reads" in en
    assert "say so before the first read. OpenHire still receives nothing." in en
    assert "会让你自己的助手读简历" in zh and "命令在第一次读之前会先告诉你。OpenHire 仍然什么都收不到。" in zh
    for text in (en, zh):
        assert "file never leaves your machine" not in text.lower() and "文件不出你的电脑" not in text
        assert "助手在本机读" not in text and "read on your machine" not in text


def test_privacy_policy_names_the_assistant_as_the_reader():
    pol = (ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    assert "Your assistant is the one that reads the CV" in pol
    assert "a cloud assistant processes its text on its provider's servers" in pol
    assert "before\n  the first read" in pol or "before the first read" in pol.replace("\n  ", " ")


def test_the_stated_download_size_is_the_current_one():
    """The public snapshot was 63 MB on 2026-11-30 (58.9 MB on 11-16); the READMEs, the reference
    and two messages still said 30 MB. One figure everywhere; change them together.

    55 MB (50 from 0.9.10 to 0.9.19): the snapshot no longer carries the text of postings closed more than
    30 days before (68.0 MB became 50.3 MB on the 2026-12-08 data, reports/171)."""
    places = {
        "README.md": "about 55 MB",
        "README.zh-CN.md": "约 55 MB",
        "docs/reference.md": "~55 MB",
        "src/openhire/cli.py": "约 55MB",
        "src/openhire/service.py": "~55 MB",
        "src/openhire/mcp_server.py": "about 55 MB",
        "mcpb/manifest.json": "~55 MB",
    }
    for rel, said in places.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert said in text, rel
        for stale in ("30 MB", "30MB", "60 MB", "60MB"):
            assert stale not in text, (rel, stale)


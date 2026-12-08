<p align="right"><a href="https://github.com/gzchenhao/openhire#readme">English</a> · <b>简体中文</b></p>

# OpenHire · 开聘

> **已读不回？先看岗位还在不在。** 公司用 AI 筛你，你也用 AI 筛公司。
>
> **让 AI 助手直接从雇主自己的系统里替你找工作，简历不经过我们。** 岗位还在不在，公司真不真，投之前先查一遍。

[![GitHub stars](https://img.shields.io/github/stars/gzchenhao/openhire?style=flat&color=E3B341)](https://github.com/gzchenhao/openhire/stargazers) ![MCP 1.0](https://img.shields.io/badge/MCP-1.0-58A6FF) ![privacy: local-first](https://img.shields.io/badge/privacy-local--first-3FB950) ![license: MIT](https://img.shields.io/badge/license-MIT-C9D1D9)

**OpenHire 是一套自带一手岗位数据的求职命令。** 八个命令，装进你的 AI 助手（ChatGPT、Claude、豆包、DeepSeek、Cursor、腾讯 WorkBuddy）：找岗、投前体检、看匹配、改简历、追踪投递、备面试、看薪资。

别的求职技能包帮你改简历。OpenHire 先告诉你：这个岗位还在不在，挂了多久，这家公司近 30 天新发了几条、撤了几条。每个答案都来自雇主自己的招聘系统，带雇主自己的日期，不是网页搜索的结果。2026-12-08 的索引里有 223 家雇主、28,404 条在架岗位（[numbers.json](https://gzchenhao.github.io/openhire/numbers.json)），每周重读一遍。不用注册，不用登录，不上传简历。

<p align="center"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/posting-check-zh.png" alt="岗位体检单：在架，已挂 76 天，这家公司近 30 天的新发与下架，雇主标的薪资和同类参照" width="660"></p>
<p align="center"><sub><b>岗位体检单</b>（命令 <code>job-check</code>，或者直接问「这个岗位还在招吗」）。2026-11-30 索引里的一条真实岗位；图下面还有三栏：要求、投之前要确认、我们看不到的。只列带日期的事实，不下结论。</sub></p>

> **雇主请看：** 贵公司的岗位出现在这里，是因为贵公司自己的招聘页公开提供它们。[免费认领](#给雇主认领贵公司)，可以用自己的话说明某个岗位为什么挂得久；也可以要求移除，我们照办，不争辩。

## 八个命令

| 命令 | 你说 | 你得到 |
|---|---|---|
| `job-setup` 建档 | 「帮我开始找工作」 | 问一次你的目标，在雇主自己的系统上登记盯岗，给出头五条岗位 |
| `job-scan` 扫岗 | 「有新岗位吗」 | 上次检查之后雇主新发的岗位，一次最多五条，带雇主自己的发布日期 |
| `job-check` 投前体检 | 「这个岗位还在招吗」 | 上面那张体检单，再加公司查证：域名注册时间、工商登记、制裁名单、骗局话术 |
| `job-fit` 匹配 | 「我适合这个岗位吗」 | 一张证据表：启事原话的每条要求，对应你简历里的哪一行。不打分 |
| `job-tailor` 改简历 | 「按这个岗位改简历」 | 用你真实的简历重排、改写，不编造，导出一页网页，打印成 PDF |
| `job-track` 追踪 | 「投了没回音」 | 你投的岗位哪些已经下架、不用再等，外加一张在你电脑上生成的看板 |
| `job-interview` 面试 | 「帮我准备面试」 | 从你简历里整理的真实 STAR 故事，加一页岗位和公司近期招聘情况的简报 |
| `job-pay` 谈薪 | 「这个薪资合理吗」 | 雇主自己标的薪资，和同类在架岗位标的范围放在一起。是公开标注，不是成交价 |

在 Claude Code 里它们是斜杠命令（`/openhire:job-check`）。其他支持技能的助手，运行 `npx skills add gzchenhao/openhire` 就能装上同样的八个。别的助手不用记命令，直接说中间那一栏的话就行：命令背后的工具在所有支持 MCP 的助手里都能用。

你的简历是你自己文件夹里的一个文件（`cv.md`），由你自己的助手来读。OpenHire 的工具只收岗位编号、公司名和搜索条件；多传一个叫 `resume` 或 `cv` 的参数会被拒绝，测试钉死。

## 安装：三选一

**1. Claude Code：两条命令，八个命令和工具一起装好**

```
/plugin marketplace add gzchenhao/openhire
/plugin install openhire@openhire
```

装完输入 `/openhire:job-setup`。电脑上要有 [uv](https://docs.astral.sh/uv/)。

**2. 什么都不装：给助手一个地址**

在助手的设置里添加 MCP 服务器，类型选流式 HTTP，地址填 `https://openhire-vlny.onrender.com/mcp`，不用令牌。ChatGPT（付费档）在 设置 → 连接器 → 高级 → 开发者模式 里新建连接器。这个托管端点是免费实例：一段时间没人用之后，第一次请求可能要等一分钟；存在它上面的盯岗和投递记录，每次重新部署都会清空。它只看得到工具参数，看不到简历（[隐私说明](https://github.com/gzchenhao/openhire/blob/main/docs/PRIVACY.md)第 3 节）。

**3. 装在自己电脑上：任何支持 MCP 的助手（推荐，搜索的内容不经过我们）**

```json
{ "mcpServers": { "openhire": { "command": "uvx", "args": ["openhire@latest", "serve"] } } }
```

电脑上要有 [uv](https://docs.astral.sh/uv/)。第一次启动时服务器自己下载公开索引（约 60 MB）。Claude Desktop 可以到[最新发布页](https://github.com/gzchenhao/openhire/releases/latest)下载 `.mcpb` 文件，双击安装，不用终端。豆包走本机 HTTP 端口，DeepSeek 经 Cherry Studio、Chatbox 这类支持 MCP 的客户端，腾讯 WorkBuddy 写 `~/.workbuddy/mcp.json`。

不确定自己该走哪一步？[连接向导](https://openhire-vlny.onrender.com/connect)先问你用哪个助手（ChatGPT、Claude、豆包、DeepSeek、Cursor、腾讯 WorkBuddy、VS Code），只给那一种的步骤。每个助手的配置写在[参考文档（英文）](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md#works-with)里。

**或者把下面这一段整段贴给助手，让它自己装、自己做第一次搜索。** 中间那道检查不能省：助手刚装完服务，这一轮往往还用不上，放着不管它会拿网页搜索凑一个结果。

```text
帮我装一个 MCP 服务：名字 openhire，启动命令 uvx openhire@latest serve。如果电脑上没有 uv，先帮我装 uv。

装好后检查：你现在能不能调用 openhire 的工具（比如 search_jobs）？
- 如果能，直接接着做下面的找工作任务。
- 如果不能（需要重启或开新对话才能加载），就停下来，告诉我该怎么重启，不要用网页搜索或别的办法代替。我重启后会把这整段再贴一次。
- 如果你在这个窗口里根本装不了软件（比如普通聊天窗口），就停下来，告诉我在你自己的设置里怎么添加 MCP 服务器：类型选 HTTP（流式 HTTP），地址填 https://openhire-vlny.onrender.com/mcp ，不用令牌。不确定菜单在哪就直说，不要编菜单名。我加好后会开新对话把这整段再贴一次。

找工作任务：我的情况：[目标城市]，想做[岗位方向，例如 AI 产品经理 / 感知算法 / 机器人运营]，[几年]经验，会[3 到 5 个技能]，不考虑[不要的方向]。
1. 用 OpenHire 搜索匹配的在架岗位，每条带公司、地点、原始发布日期、在架天数和投递链接，最近发布的排前面。
2. 在架时间特别长的岗位单独列出来提醒我，但不要替我下结论说它不招了。
3. 搜不到的公司，用门户目录告诉我它们的招聘页在哪里。
4. 帮我把这个求职意向设成盯岗，以后我说「检查一下」，就告诉我新出现了哪些岗位。
5. 我挑中哪家，就用企业背景查证帮我把这家公司查一遍。

我的简历只留在我电脑上，不要发给任何服务器。投递由我自己点链接去做。
```

**如果体检单帮你少等了一个已经下架的岗位，请给[这个仓库](https://github.com/gzchenhao/openhire)点一颗星：下一个找工作的人靠它才找得到这里。**

## 长什么样

<table>
<tr>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/dashboard-zh.png" alt="本机求职看板：投过的岗位哪些下架、哪些还在，盯岗有什么新岗位"></td>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/gzchenhao/openhire/main/docs/img/cv-zh.png" alt="用模板导出的一页简历，可以直接打印成 PDF"></td>
</tr>
<tr>
<td valign="top"><sub><b>求职看板</b>（命令 <code>job-track</code>，或终端里 <code>ohp dashboard</code>）：投过的岗位哪些还在、哪些已下架，盯岗有什么新岗位。它是你电脑上的一个文件，不上传到任何地方。图里是演示用的指纹，岗位和日期是 2026-11-30 索引里的真实数据。</sub></td>
<td valign="top"><sub><b>改好的简历</b>（命令 <code>job-tailor</code>）：助手用你自己的 <code>cv.md</code> 填好随附的模板，你打印成 PDF。OpenHire 收不到它：读文件的是你自己的助手，没有任何工具收简历。图里是示例内容，人物是虚构的。</sub></td>
</tr>
</table>

## 为什么不直接让 AI 上网搜

网页搜索是一张照片，而且常常是旧照片：搜索引擎给你的是它上次抓到的那一页，可能是昨天，也可能是几个月前。搜得到，不等于今天还在。OpenHire 是一段录像：每周去雇主自己的系统看一遍，记下每个岗位哪天出现、哪周还在、哪天撤下。所以它答得出搜索答不出的三个问题：这个岗位挂了多久？你投的那个还在不在？这周新出了哪些？

它只说岗位在不在，不说雇主看没看：谁也看不到雇主的收件箱。

## 三不原则

1. **不存简历。** 简历不经过我们。过网的只有一个匿名指纹和岗位号；协议里没有简历字段，多传一个 `resume` 参数会被拒绝，测试钉死。匹配、改简历、面试三个命令（`job-fit`、`job-tailor`、`job-interview`）会让你自己的助手读简历。云端的助手按它自己的隐私设置处理读到的内容，命令在第一次读之前会先告诉你。OpenHire 仍然什么都收不到。
2. **不刷假单。** 它只把你送到雇主自己的投递页，从不向任何招聘系统提交申请。
3. **不追踪。** 不埋点，不统计谁看了什么。服务器只记一条匿名授权（指纹加岗位号），没有你是谁；索引本身跑在你自己的机器上。

还有一条同样锁死：**排序买不到**。它是（匹配度，新鲜度）的纯函数，测试锁住了函数签名。

## 可以这样对它说

不用记工具名，说人话就行：

```text
帮我找上海的感知算法岗，列出原始发布日期和在架天数
投之前帮我查一遍这个岗位：<公司名> <岗位名>
我投过的那几个岗位，哪些已经下架了，不用再等？
盯住 OKX 的招聘页，有新岗告诉我
把 https://jobs.lever.co/<公司> 加进我的索引，以后每周帮我刷新
哪些具身公司的岗位在飞书上？把它们的招聘页给我
查一下这家公司靠不靠谱：<公司名>
我是 2027 届应届生，帮我找具身公司收应届的岗位，写清学历要求
别让我海投：帮我挑 10 个值得认真投的智驾岗，剔掉的说明原因
智驾和具身公司现在在招哪些 HR 和招聘岗？列出公司、城市和发布日期
```

- **应届生：** 说出你是哪一届。助手只留写明校招、实习、经验不限的岗位，每条都写出启事要求的最低学历和最少年限（只写「优先」的不算要求）。2026-12-08 的索引里这样的在架岗位有 1084 条。没写的就是没写，不等于不要求。
- **HR 和招聘岗**单独成类，做 HR 的人也能直接搜自己的岗。
- **国内网络不用代理：** GitHub 打不开时，索引自动从腾讯 CNB 镜像下载，同一份数据。装包慢可以用清华 PyPI 镜像，写法见[参考文档](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md#works-with)。
- **免费的求职清单：** 从定目标到拿录用，每一步该做什么、哪步能让 AI 替你做、查公司和防骗去哪个官网，一页写全：[求职清单](https://openhire-vlny.onrender.com/checklist)。

## 命令背后的工具

十六个 MCP 工具，任何助手都可以单独调用：

| | |
|---|---|
| 找 | `search_jobs` · `get_job` · `read_board`（现读任何雇主的公开招聘页）· `add_employer` / `remove_employer` · `list_portals` |
| 查 | `check_posting`（岗位体检单）· `check_employer` · `get_company_info` · `salary_benchmark` · `refresh_index` |
| 盯 | `watch_intent` · `check_watches` · `manage_watch` · `check_applications` |
| 投 | `authorize_application`：返回雇主自己的投递链接，它收不了简历 |

每个工具收什么、返回什么，三个日期怎么读，企业背景查证怎么用，都在[参考文档（英文）](https://github.com/gzchenhao/openhire/blob/main/docs/reference.md)里。喜欢用终端：`pipx install openhire`，然后 `ohp search`、`ohp card <岗位编号>`、`ohp dashboard`、`ohp check-company`、`ohp doctor`。

**你也在做求职技能包或求职助手？** [docs/integrate.md](https://github.com/gzchenhao/openhire/blob/main/docs/integrate.md) 里有一段可以直接贴进你的技能：用户装了 OpenHire 就用它查岗位在不在，没装就照原来的做。

## 数据从哪来

雇主自己的招聘系统和官网：Greenhouse、Lever、Ashby、北森、Moka、Workable、SmartRecruiters、Workday、Rippling、Personio、Comeet，以及理想汽车这类雇主自建的招聘站。覆盖 AI 基础设施、智驾、具身与机器人，中美欧都有，另有香港金融中后台试点。不读第三方招聘网站。

读不了的雇主（岗位只发在飞书招聘、BOSS直聘，或官网没有岗位列表）不在索引里。[门户目录](https://openhire-vlny.onrender.com/portals)列出它们各自的招聘页和读不了的原因。飞书招聘的列表接口要签名，那是访问控制，我们不破解。

我们引用的每个数字都能核：[岗位在架时长月报](https://gzchenhao.github.io/openhire/report/) · [numbers.json](https://gzchenhao.github.io/openhire/numbers.json)。

## 给雇主：认领贵公司

贵公司的岗位在索引里，是因为贵公司自己的招聘系统公开提供它们。我们量得到一个岗位挂了多久，量不到为什么：长期储备、确实难招、还是没及时撤下，从外面看是一样的，只有贵公司说得清。

**认领免费，凭企业身份核实，永远不收费。** 填[中文认领表单](https://github.com/gzchenhao/openhire/issues/new?template=employer_claim_zh.yml)，或者用贵公司的企业邮箱发邮件到 gdchenhao@qq.com，标题写「雇主认领」和公司名。三个工作日内答复。

认领之后贵公司可以：

- 在指定岗位旁边加一段署名说明，用自己的话解释它为什么挂得久；
- 把具体岗位标为长期储备、难招或已关闭；
- 更正日期口径（有的招聘系统的日期是「编制批下来那天」，不是「岗位上线那天」）；
- 公开承诺回复时限（`response_sla_days`）。

认领**换不到**排序，也不会改动在架时长的计算：两者都是锁死的纯函数，测试保证认领流程碰不到它们。

没有招聘系统，或者用的是飞书招聘？那贵公司的岗位还不在索引里。三条只读、免费的进入路径：填一张[岗位表](https://gzchenhao.github.io/openhire/openhire-岗位表.xlsx)用企业邮箱发来（不需要 IT 人员）；在飞书开放平台授权两个只读权限；或者在官网放机器可读的岗位页。详见[雇主页](https://gzchenhao.github.io/openhire/employers.html)。

要求整体移除也可以，我们不争辩。

## 常见问题

**简历真的不过服务器吗？**
不过。协议里没有简历字段，`authorize_application` 没有简历或文件参数，匹配由你自己的助手或命令行来做，不经过我们，过网的只有一个匿名指纹。`tests/test_privacy.py` 强制检查，公开的索引快照里没有任何用户数据。

**它能告诉我哪个岗位是假的吗？**
不能，也没有谁能诚实地做到。它只报告量到的事实：还在架还是已下架，挂了多少天，和这家公司其他岗位比处在什么位置。挂得久的原因从外面看不出来，所以它不替雇主下结论。

**国内公司有吗？**
有。用北森和 Moka 的雇主在索引里，比如宇树、优必选、梅卡曼德、速腾聚创、元戎启行。用飞书招聘的雇主读不了，在门户目录里能找到它们自己的招聘页。

**怎么加一家公司？**
让助手把这家公司的招聘页网址加进索引（`add_employer`），它马上进入你自己电脑上的索引。想让它进公开索引，到仓库提一个收录请求，写上公司名和招聘页网址。

**薪资数据准吗？**
只用雇主自己公开标的范围，不收集任何人的录用薪资。国内岗位大多不标薪资，这类岗位就没有参照。月薪按 12 个月折算，不加第 13、14 个月。

## 许可

MIT。欢迎提交改进。

---

*作者是 deep tech 猎头，覆盖智驾与具身；代码用 AI 结对写成。每一次验收的完整汇报（包括犯过的错）都在 [`reports/`](https://github.com/gzchenhao/openhire/tree/main/reports) 里。*

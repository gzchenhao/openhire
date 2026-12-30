"""Seed roster — remote-friendly AI / Infra employers on public ATSes.

Every (vendor, tenant) below was **verified live** (HTTP 200 + well-formed jobs array)
during seed-list construction, but is re-verified at runtime by `ohp seed`: a tenant
only enters `companies` when its public API currently returns jobs. Slugs drift as
companies migrate ATS, so `ohp seed` is the source of truth, not this file.

Discovery method (per handoff §数据源): ATS board-URL fingerprints
(boards.greenhouse.io/x · jobs.lever.co/x · jobs.ashbyhq.com/x) + reverse lookup from
the careers pages of well-known AI/Infra companies.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..ats.self_reported import SELF_REPORTED_EMPLOYERS


@dataclass(frozen=True)
class Candidate:
    vendor: str
    tenant: str
    name: str
    # Our own stable slug for the employer, used as `companies.id` and therefore as the
    # prefix of every job PK. Normally identical to the ATS tenant — but when a company
    # migrates ATS (or its board slug drifts) the tenant changes while this must NOT, or
    # the whole job history would be orphaned under a dead company row. Defaults to the
    # tenant so the ordinary case stays a two-tuple.
    company_id: str | None = None

    @property
    def slug(self) -> str:
        return self.company_id or self.tenant


# --- Greenhouse ---------------------------------------------------------------
_GREENHOUSE = [
    ("anthropic", "Anthropic"),
    ("gatikaiinc", "Gatik", "gatik"),  # 2026-11-03 (reports/135): 67 live, all dated
    # Back from BOARDS_GONE, 2026-12-09: its Ashby board answered 404 from 2026-11-23; every
    # "Apply" on browserbase.com/careers now links to this Greenhouse board (local session,
    # browser as a visitor), read from the cloud the same day: 16, complete, all dated.
    ("browserbaseinc", "Browserbase", "browserbase"),
    ("databricks", "Databricks"),
    ("datadog", "Datadog"),
    ("mongodb", "MongoDB"),
    ("waymo", "Waymo"),
    # v0.2 autonomous-driving / embodied-AI expansion (each verified live).
    # NOTE: Aurora moved to Ashby (see _ASHBY) — its Greenhouse board is gone.
    ("kodiak", "Kodiak Robotics"),
    ("motional", "Motional"),
    ("torcrobotics", "Torc Robotics"),
    ("botauto", "Bot Auto"),
    ("figureai", "Figure"),
    ("agilityrobotics", "Agility Robotics"),
    # 2026-10-08 embodied-AI startups found by the SME careers-page survey (reports/060);
    # each board answered the public API with its postings on that day.
    ("skildai-careers", "Skild AI", "skildai"),
    ("apptronik", "Apptronik"),
    ("pathrobotics", "Path Robotics"),
    ("nebius", "Nebius"),
    ("samsara", "Samsara"),
    ("verkada", "Verkada"),
    ("coreweave", "CoreWeave"),
    ("brex", "Brex"),
    ("cloudflare", "Cloudflare"),
    ("elastic", "Elastic"),
    ("scaleai", "Scale AI"),
    ("reddit", "Reddit"),
    ("affirm", "Affirm"),
    ("figma", "Figma"),
    ("twilio", "Twilio"),
    ("gitlab", "GitLab"),
    ("instacart", "Instacart"),
    ("coinbase", "Coinbase"),
    ("gleanwork", "Glean"),
    ("fivetran", "Fivetran"),
    ("robinhood", "Robinhood"),
    ("grafanalabs", "Grafana Labs"),
    ("cresta", "Cresta"),
    ("nuro", "Nuro"),
    ("gusto", "Gusto"),
    ("faire", "Faire"),
    ("chainguard", "Chainguard"),
    ("sofi", "SoFi"),
    ("vercel", "Vercel"),
    ("togetherai", "Together AI"),
    ("newrelic", "New Relic"),
    ("mercury", "Mercury"),
    ("discord", "Discord"),
    ("fastly", "Fastly"),
    ("tailscale", "Tailscale"),
    ("dropbox", "Dropbox"),
    ("airtable", "Airtable"),
    ("mixpanel", "Mixpanel"),
    ("huntress", "Huntress"),
    ("cockroachlabs", "Cockroach Labs"),
    ("striveworks", "Striveworks"),
    ("honeycomb", "Honeycomb"),
    ("labelbox", "Labelbox"),
    ("starburst", "Starburst"),
    ("planetscale", "PlanetScale"),
    ("imply", "Imply"),
    ("assemblyai", "AssemblyAI"),
    ("netlify", "Netlify"),
    ("stabilityai", "Stability AI"),
    # 2026-10-21, the maintainer: Hong Kong employers in, plus every Hong Kong employer in our
    # sectors with a readable board (reports/086). Each read live that day, dates on every row.
    ("aift", "AIFT"),                       # Hong Kong insurtech AI: 27 postings, 10 in Hong Kong
    ("lynxanalytics", "Lynx Analytics"),    # AI / graph analytics: 7 postings
    ("cssmerge", "Atoms", "atoms"),         # the board is named "ATOMS Careers page": robotics (Lab37), autonomous haulage (Pronto) and food-tech brands; 333 postings, Sheung Wan office
    # 2026-10-30, the AV / embodied survey (reports/119): found on the employers' own careers
    # pages and read live with this adapter the same day.
    ('stackav', 'Stack AV'),  # 13 live
    ('maymobility', 'May Mobility'),  # 38 live
    ('avride', 'Avride'),  # 46 live
    ('andurilindustries', 'Anduril', 'anduril'),  # 2555 live
    ('wing', 'Wing'),  # 56 live
    ('viamrobotics', 'Viam', 'viam'),  # 8 live
    ('diligentrobotics', 'Diligent Robotics'),  # 10 live
    ('braincorporation', 'Brain Corp', 'braincorp'),  # 10 live
    ('nimblerobotics', 'Nimble Robotics'),  # 40 live
    ('formic', 'Formic'),  # 41 live
]

# --- Lever --------------------------------------------------------------------
_LEVER = [
    # 2026-11-03 (reports/135): Lever's EU instance, keyed eu.<site>; 182 live, all dated.
    ("eu.mobileye", "Mobileye", "mobileye"),
    ("palantir", "Palantir"),
    ("matchgroup", "Match Group"),
    ("weride", "文远知行 WeRide"),
    # v0.2 autonomous-driving / embodied-AI expansion (each verified live).
    ("zoox", "Zoox"),
    ("waabi", "Waabi"),
    ("dexterity", "Dexterity"),
    ("field-ai", "Field AI", "fieldai"),  # 2026-10-08, see reports/060
    ("ambirobotics", "Ambi Robotics"),
    ("outsight", "Outsight"),  # 2026-10-21 (reports/086): lidar perception software, France; 11 postings
    # 2026-10-30, the AV / embodied survey (reports/119): found on the employers' own careers
    # pages and read live with this adapter the same day.
    ('plus-2', 'PlusAI', 'plusai'),  # 45 live
    ('aeva', 'Aeva'),  # 45 live
    ('picklerobot', 'Pickle Robot'),  # 9 live
    ('mujininc', 'Mujin', 'mujin'),  # 88 live
    ('MachinaLabs', 'Machina Labs', 'machinalabs'),  # 28 live
    ('SimbeRobotics', 'Simbe Robotics', 'simberobotics'),  # 17 live
]

# --- Ashby --------------------------------------------------------------------
# (tenant, name) or (tenant, name, company_id) — the third element pins our slug when
# the ATS tenant has drifted away from it (2026-08-31 migrations, each verified live).
_ASHBY = [
    ("openai", "OpenAI"),
    # Greenhouse -> Ashby. Board name found via aurora.tech's own `ashbyOrgSlug`.
    ("aurora-operations-inc", "Aurora", "aurorainnovation"),
    # Greenhouse -> Ashby. Confirmed: job UUIDs on temporal.io/careers are in this board.
    ("temporal", "Temporal", "temporaltechnologies"),
    # Greenhouse -> Ashby, 2026-10 (the Greenhouse boards 404 since September; found by the
    # local session on each careers page and read live 2026-10-28: ClickHouse 207, Wayve 180,
    # Amplitude 43, Carbon Robotics 3). Same company ids, so their history stays attached and
    # the stale Greenhouse rows are delisted on the first Ashby crawl (reports/102).
    ("clickhouse", "ClickHouse"),
    ("wayve", "Wayve"),
    ("amplitude", "Amplitude"),
    ("carbon-robotics", "Carbon Robotics", "carbonrobotics"),
    # Greenhouse / Lever -> Ashby, 2026-12-08 (reports/166). The old boards went quiet (Cribl's
    # Greenhouse board 404; Webflow's answers with no postings; Shield AI's and Tutor
    # Intelligence's Lever boards answer empty). Each Ashby board was read live with this
    # adapter on 2026-12-08 and its own postings name the employer: Cribl 72, Webflow 31,
    # Tutor Intelligence 76, Shield AI 703. Same company ids, so history stays attached and
    # the old rows are delisted on the first Ashby crawl. Each board was then confirmed from
    # the employer's own careers page (local session, 2026-12-09, browser as a visitor): the
    # apply links on cribl.io, webflow.com, tutorintelligence.com and shield.ai lead to these.
    ("cribl", "Cribl"),
    ("webflow", "Webflow"),
    ("tutor-intelligence", "Tutor Intelligence", "tutorintelligence"),
    ("shield", "Shield AI", "shieldai"),
    # Back from BOARDS_GONE, 2026-12-09. Their old boards answered 404 from 2026-11-23 /
    # 2026-12-07; the local session followed each employer's own careers page to where it
    # posts now (abnormal.ai/careers/open-roles embeds this Ashby board; mistral.ai/careers
    # links "Apply now" here), and the cloud read both with this adapter the same day:
    # Abnormal Security 83, Mistral AI 287, complete, every posting dated. Same company ids.
    # The board name is spelled as the employer registered it, capital and dot included.
    ("Abnormal.ai", "Abnormal Security", "abnormalsecurity"),
    ("mistral.ai", "Mistral AI", "mistral"),
    # v0.2 autonomous-driving / embodied-AI expansion (each verified live).
    ("1x", "1X Technologies"),
    # 2026-10-08 embodied-AI startups (reports/060), each verified live on the public board API.
    ("dyna-robotics", "Dyna Robotics", "dynarobotics"),
    ("generalist", "Generalist AI"),
    ("standardbots", "Standard Bots"),
    ("saronic", "Saronic"),
    ("cobot", "Collaborative Robotics"),
    ("crusoe", "Crusoe"),
    ("harvey", "Harvey"),
    ("elevenlabs", "ElevenLabs"),
    ("sierra", "Sierra"),
    ("cohere", "Cohere"),
    ("ramp", "Ramp"),
    ("decagon", "Decagon"),
    ("langchain", "LangChain"),
    ("etched", "Etched"),
    ("replit", "Replit"),
    ("perplexity", "Perplexity"),
    ("baseten", "Baseten"),
    ("deepgram", "Deepgram"),
    ("mercor", "Mercor"),
    ("suno", "Suno"),
    ("writer", "Writer"),
    ("reflectionai", "Reflection AI"),
    ("abridge", "Abridge"),
    # Ashby board slug shortened: fireworksai -> fireworks (same ATS, same company).
    ("fireworks", "Fireworks AI", "fireworksai"),
    ("modal", "Modal Labs"),
    ("linear", "Linear"),
    ("physicalintelligence", "Physical Intelligence"),
    ("normalcomputing", "Normal Computing"),
    ("tavus", "Tavus"),
    ("poolside", "Poolside"),
    ("lightning", "Lightning AI"),
    ("pika", "Pika"),
    ("ideogram", "Ideogram"),
    ("lancedb", "LanceDB"),
    ("runway", "Runway"),
    ("weaviate", "Weaviate"),
    # 2026-10-21 (reports/086), each read live that day.
    ("uipath", "UiPath"),                    # agentic automation: 107 postings, 3 in Hong Kong
    ("ekarobotics", "Eka"),                  # robotics, Boston: 11 postings
    ("generalrobotics", "General Robotics"), # robot intelligence platform, Redmond + Singapore: 14 postings
    # 2026-10-30, the AV / embodied survey (reports/119): found on the employers' own careers
    # pages and read live with this adapter the same day.
    ('applied', 'Applied Intuition', 'appliedintuition'),  # 327 live
    ('skydio', 'Skydio'),  # 185 live
    ('thebotcompany', 'The Bot Company'),  # 7 live
    ('humanoid', 'Humanoid'),  # 96 live
    ('robco', 'RobCo'),  # 32 live
    ('serverobotics', 'Serve Robotics'),  # 27 live
    ('cocodelivery', 'Coco Robotics', 'cocorobotics'),  # 7 live
    ('gecko-robotics', 'Gecko Robotics'),  # 21 live
    ('ReflexRobotics', 'Reflex Robotics', 'reflexrobotics'),  # 8 live
    ('bedrock-robotics', 'Bedrock Robotics'),  # 58 live
    ('persona.ai', 'Persona AI', 'personaai'),  # 27 live
]

# --- Beisen 北森 (`<tenant>.zhiye.com`) — domestic CN autonomous-driving / embodied AI ---
# Added in v0.2 to cover the target industry inside China. Feishu Hire (飞书招聘) covers more
# CN employers but signs its job-list requests with a ByteDance `_signature`, so it is not
# publicly crawlable and is deliberately absent — see reports/014.
_BEISEN = [
    ("unitree", "宇树科技 Unitree"),
    ("galaxea", "星海图 Galaxea"),
    ("ubtrobot", "优必选 UBTECH"),
    ("dobot", "越疆 Dobot"),
    ("jaka", "节卡机器人 JAKA"),
    ("mechmind", "梅卡曼德 Mech-Mind"),
    ("megarobo", "镁伽 MegaRobo"),
    ("pudutech", "普渡科技 Pudu Robotics"),
    ("hairobotics", "海柔创新 Hai Robotics"),
    ("siasun", "新松机器人 SIASUN"),
    ("seyond", "图达通 Seyond"),
    # Re-checked in 020: the 014 "non-JSON" reading no longer reproduces — the tenant
    # answers the standard endpoint with 134 postings. Its sibling `zhito` (挚途科技) is
    # still absent on purpose: that portal runs Beisen's legacy CmsPortal build, which has
    # no JSON endpoint at all, and it currently lists 无任何在招职位.
    ("yijiahe", "亿嘉和 YIJIAHE"),
    # Added 2026-09-06: tactile-sensor + dexterous-hand maker, core embodied-AI supply
    # chain (probe hit: 122 social postings on paxini.zhiye.com).
    ("paxini", "帕西尼 PaXini"),
    # 2026-10-20: found from the employers' own careers pages by the maintainer's local
    # session (reports/084) and read live with this adapter the same day.
    ("magiclab", "魔法原子 MagicLab"),        # 73 live, humanoid robots
    ("mthreads", "摩尔线程 Moore Threads"),   # 206 live, GPU / AI compute (AI infra)
    # 2026-10-21, the Hong Kong survey (reports/086): read live that day, dates on every row.
    ("iflytek", "科大讯飞 iFLYTEK"),                  # 719 live, Spark LLM / speech AI; 4 in Hong Kong (Cyberport international HQ)
    ("bsthr", "黑芝麻智能 Black Sesame", "blacksesame"),  # 100 live, ADAS / autonomous-driving chips, HK-listed
    ("kunlunxin1", "昆仑芯 Kunlunxin", "kunlunxin"),      # 32 live, AI chips
    ("estun1", "埃斯顿 Estun", "estun"),                  # 43 live, industrial robots
    # 2026-10-30, the AV / embodied survey (reports/119): found on the employers' own careers
    # pages and read live with this adapter the same day.
    ('dreame', '追觅 Dreame'),  # 2000 live
    # 2026-12-27, the first domestic deep tech census (reports/168 step 3, reports/176): a
    # Default-environment session found each board on the employer's own site, and this adapter
    # read every one live the same day (postings on the board in the comment). None of these is
    # ever sent to a paid extractor (seed/sectors.ZERO_EXTRACTION_EMPLOYERS).
    ("bfhc3", "北方华创 NAURA", "naura"),                 # 10, fab equipment
    ("cxmt", "长鑫存储 CXMT"),                            # 1815, DRAM
    ("ymtc", "长江存储 YMTC"),                            # 699, NAND
    ("efort", "埃夫特 EFORT"),                            # 32, industrial robots
    ("gotion", "国轩高科 Gotion"),                        # 343, batteries
    ("sunwoda", "欣旺达 Sunwoda"),                        # 126, batteries
    ("svolt", "蜂巢能源 SVOLT"),                          # 74, batteries
    ("farasisenergy", "孚能科技 Farasis", "farasis"),     # 46, batteries
    ("leadchina", "先导智能 LEAD"),                       # 115, battery equipment
    ("btrchina", "贝特瑞 BTR", "btr"),                    # 28, battery materials
    ("sokon", "赛力斯 SERES", "seres"),                   # 157, EVs (the tenant is its old name)
    ("cas-space", "中科宇航 CAS Space"),                  # 121, rockets
    ("minospace", "微纳星空 MinoSpace"),                  # 20, satellites
    ("jouav", "纵横股份 JOUAV"),                          # 42, industrial drones
    ("intellif1", "云天励飞 Intellifusion", "intellif"),  # 56, vision AI and AI chips
    ("unisound", "云知声 Unisound"),                      # 34, speech AI
    ("mininglamp", "明略科技 Mininglamp"),                # 19, enterprise AI
    ("intsig", "合合信息 INTSIG"),                        # 21, document AI
    # 2026-12-29, the second census (reports/179), found and read the same way; zero paid
    # extraction as above.
    ("maxscend", "卓胜微 Maxscend"),                      # 292, RF front-end chips
    ("bestechnic", "恒玄科技 Bestechnic"),                # 30, audio SoCs
    ("xinje", "信捷电气 Xinje"),                          # 24, PLCs and servo drives
    ("invt", "英威腾 INVT"),                              # 40, drives and industrial automation
    ("navinfo102", "四维图新 NavInfo", "navinfo"),        # 23, maps and driving chips
    ("huace", "华测导航 CHC Navigation", "chcnav"),       # 1, high-precision positioning
    ("westwell-lab", "西井科技 Westwell", "westwell"),    # 20, autonomous port trucks
    ("ronbay", "容百科技 Ronbay"),                        # 66, cathode materials
    ("cosmx", "珠海冠宇 Cosmx"),                          # 121, batteries
    ("ginlong", "锦浪科技 Ginlong Solis"),                # 67, solar and storage inverters
    ("shukun", "数坤科技 Shukun"),                        # 17, medical imaging AI
    ("wondershare", "万兴科技 Wondershare"),              # 34, creative software
    ("irootech", "树根互联 Rootcloud", "rootcloud"),      # 89, industrial internet
    # 2026-12-30: read through in the second census and held back for its size (a tenth of
    # the index); Howard said to take it. A carmaker, labelled like SERES.
    ("chery", "奇瑞汽车 Chery"),                          # 3299, cars
]


# --- Moka 摩卡 (`app.mokahr.com/apply/<org>/<siteId>`) — the second domestic vendor ---
# Added in 020. `tenant` is the org/siteId pair because that pair *is* the portal address;
# `company_id` stays the bare org slug so a site-id change never orphans job history.
# Every entry below was verified live on 2026-09-02 (portal page carries an `org` record
# and the public roster endpoint returns jobs) — a bogus slug also answers HTTP 200, so
# the org record, not the status code, is the existence test. See reports/020.
_MOKA = [
    ("robosense/77883", "速腾聚创 RoboSense", "robosense"),
    ("deeproute/143885", "元戎启行 DeepRoute", "deeproute"),
    ("minieye/118570", "佑驾创新 MINIEYE", "minieye"),
    # 2026-09-23: three Moka portals found while mapping Feishu-hosted employers (reports/053).
    # All three verified with this adapter: plain init-data, posted_at present, JD present.
    ("yinhetongyong/165929", "银河通用 Galbot", "galbot"),          # 118 live, 具身 (social hiring; campus is on Feishu)
    ("moonshot/148506", "月之暗面 Moonshot AI", "moonshot"),        # 105 live, AI lab
    ("step/94904", "阶跃星辰 StepFun", "stepfun"),                   # 217 live, AI lab
    ("freetech/42354", "福瑞泰克 Freetech", "freetech"),
    ("yushi/3774", "驭势科技 UISEE", "yushi"),
    ("rino/165980", "白犀牛 Rino.ai", "rino"),
    ("trunk/39504", "主线科技 Trunk Tech", "trunk"),
    ("robotera/163877", "星动纪元 Robot Era", "robotera"),
    ("fftai/126181", "傅利叶 Fourier", "fftai"),
    ("zvision/43353", "一径科技 ZVISION", "zvision"),
    ("geekplus/5030", "极智嘉 Geek+", "geekplus"),
    ("keenon/24672", "擎朗智能 Keenon", "keenon"),
    # 2026-09-03 leader ruling (reports/020 §拍板): admission criterion is now "first-tier
    # in-house AD/embodied-AI investment", not the primary-business label — XPeng qualifies
    # (XNGP + humanoid Iron); Dreame (appliances) and Inovance (components) still do not.
    ("xiaopeng/67918", "小鹏汇天 XPeng AeroHT", "xiaopeng"),
    # 2026-10-20: found from the employers' own careers pages (reports/084); each read live
    # with this adapter the same day, posting dates present. The portals link as
    # /social-recruitment/<org>/<siteId>; the same pair answers on /apply/.
    ("astribot/144861", "星尘智能 Astribot", "astribot"),          # 43 live, humanoid robots
    ("motovis/38410", "魔视智能 Motovis", "motovis"),               # 9 live, ADAS / autonomous driving
    ("inceptio-ai/150619", "嬴彻科技 Inceptio", "inceptio"),         # 97 live, autonomous trucking
    # DeepSeek's own careers page (talent.deepseek.com) links every role to this tenant,
    # which is named after its parent 幻方 (High-Flyer); the roles are DeepSeek's.
    ("high-flyer/140576", "深度求索 DeepSeek", "deepseek"),          # 36 live, AI lab
    # 2026-10-21, the Hong Kong survey (reports/086): read live that day, dates on every row.
    ("biren/44726", "壁仞科技 Biren", "biren"),                # 51 live, GPU; Hong Kong regional HQ at Cyberport
    ("iluvatar/98705", "天数智芯 Iluvatar CoreX", "iluvatar"),  # 62 live, GPU
    ("smartmore/40505", "思谋科技 SmartMore", "smartmore"),     # 24 live, industrial vision AI
    ("4paradigm/5072", "第四范式 4Paradigm", "4paradigm"),      # 2 live, AI platform, HK-listed
    # 2026-12-27, the first domestic deep tech census (reports/176), as under Beisen above.
    # Three of these link from the employer's site on its own domain or the mobile path
    # (recruitment.metax-tech.com, hr.rock-chips.com, talent.catl.com, /m/apply/); the same
    # org/siteId answers here.
    ("cambricon/1113", "寒武纪 Cambricon", "cambricon"),            # 58, AI chips
    ("gigadevice/100227", "兆易创新 GigaDevice", "gigadevice"),     # 132, memory and MCUs
    ("amec/28371", "中微公司 AMEC", "amec"),                        # 267, fab equipment
    ("empyrean/118495", "华大九天 Empyrean", "empyrean"),           # 82, EDA
    ("metax-tech/58147", "沐曦 MetaX", "metax"),                    # 57, GPUs
    ("semidrive/42940", "芯驰科技 SemiDrive", "semidrive"),         # 8, automotive chips
    ("rock-chips/44101", "瑞芯微 Rockchip", "rockchip"),            # 75, SoCs
    ("dhrobotics/182403", "大寰机器人 DH-Robotics", "dhrobotics"),  # 23, grippers
    ("baolong/45811", "保隆科技 Baolong", "baolong"),               # 103, automotive sensors
    ("g-pal/45074", "几何伙伴 Geometrical-PAL", "gpal"),            # 54, 4D radar for driving
    ("catlhr/96144", "宁德时代 CATL", "catl"),                      # 1350, batteries
    # The org is Geely's, the site is Aerofugia's own: all 73 postings are its eVTOL roles in Chengdu.
    ("geely/94420", "沃飞长空 Aerofugia", "aerofugia"),             # 73, eVTOL
    ("jingtai/2144", "晶泰科技 XtalPi", "xtalpi"),                  # 98, AI for drug and materials discovery
    ("qunhemail/2833", "群核科技 Manycore", "qunhe"),               # 62, spatial AI and design software
    # 2026-12-29, the second census (reports/179). Allwinner and HollySys link from their own
    # domains (social.allwinnertech.com, career.hollysys.net); the same org/siteId answers here.
    ("3peakic/67893", "思瑞浦 3PEAK", "3peak"),                     # 86, analog chips
    ("allwinnertech/67887", "全志科技 Allwinner", "allwinner"),     # 71, SoCs
    ("semitronix/140042", "广立微 Semitronix", "semitronix"),       # 108, EDA and yield test
    ("eqhr/39785", "易控智驾 EACON", "eacon"),                      # 23, autonomous mining trucks
    ("zwcad/28355", "中望软件 ZWSOFT", "zwsoft"),                   # 68, CAD and CAE software
    ("glodon/1751", "广联达 Glodon", "glodon"),                     # 39, construction software
    ("hollysys/1903", "和利时 HollySys", "hollysys"),               # 7, industrial control systems
]

# --- NIO 蔚来 (`www.nio.cn/careers/jobs`): a first-party employer mirror, not an ATS ---
# Added 2026-09-23. NIO hires through Feishu Hire, whose API signs requests and is
# therefore off limits (reports/014); the employer's own careers page carries the same
# 1,784-row 社招 roster in the clear inside `__NEXT_DATA__`, so that is what is read.
# robots.txt leaves /careers open and the page answers a plain curl GET with no cookie
# and no token. The mirror carries no JD and no salary, so those stay empty; see ats/nio.py.
#
# PARKED 2026-09-23: the site's edge (Tencent EdgeOne) blocks this crawler's HTTP client
# with a 567 "请求已被站点的安全策略拦截" page while letting curl through, i.e. it sorts
# clients by TLS handshake. That is the owner's bot-management policy, which reports/020
# files under access control, so it is not worked around and the row is not in the active
# roster: a weekly `ohp seed` knocking on a door that said no is not politeness. Uncomment
# once NIO has been asked (the block page carries a request ID for exactly that) or the
# policy changes; the adapter, tests and trust list are all in place.
_NIO: list[tuple[str, str]] = [
    # ("nio", "蔚来 NIO"),
]


# --- First-party employer mirrors (no ATS vendor) --------------------------------------
# Some employers publish their roster through their own public API rather than an ATS.
# Each such employer is its own vendor with exactly one tenant, and the tenant names the
# board in the API path. Admission criterion is the same as everywhere else in this file:
# first-tier in-house AD / embodied-AI investment, verified live with plain GETs and no
# signature, cookie or login (reports/020 boundary).
#
# Li Auto 理想汽车, verified 2026-09-23: 772 社招 postings on `api-web.lixiang.com`. The
# mirror carries NO posting date on any row, so every Li Auto posting ages from the day
# we first saw it (`date_signal: "not_reported_by_ats"`), never from an invented date.
# The `school` (校招) board is deliberately excluded, as Beisen's 校招 category is.
_LIXIANG = [
    ("social", "理想汽车 Li Auto", "lixiang"),
]

# --- Workable ----------------------------------------------------------------------
# Each board read live on 2026-10-12 through the local task queue (reports/075 §5, 076):
# the cloud session cannot reach apply.workable.com, so the maintainer's machine did.
_WORKABLE = [
    ("robotec-ai", "Robotec.ai"),  # robotics simulation / physical-AI tooling, Warsaw: 6 postings, dated
    ("flexion-robotics", "Flexion Robotics"),  # humanoid intelligence layer, Zürich + SF: 14 job-city rows
    ("andromeda-robotics", "Andromeda Robotics"),  # companion humanoid, SF + Melbourne: 16 rows
    ("agile-robots", "Agile Robots"),  # industrial + humanoid robotics; the board carries the US roles: 4 rows
]

# --- SmartRecruiters ----------------------------------------------------------------
# Same day, same route. The tenant keeps the vendor's casing (it is part of the URL); the
# company slug is ours and lowercase like every other.
_SMARTRECRUITERS = [
    ("AeroVect", "AeroVect", "aerovect"),  # autonomous airport tow tractors, SF: 6 postings, all dated 2020-2022
    ("PalRobotics", "PAL Robotics", "palrobotics"),  # humanoid service robots, Barcelona: 3 postings
]

# --- Employer self-reported rosters (ats/self_reported.py) ---------------------------------
# The door for employers whose own system we cannot read (reports/060). Derived from the
# adapter's registry so an employer is declared in exactly one place, after the maintainer
# verified the corporate identity behind the roster. The tenant is our own slug.
# --- Workday (`<account>.wdN.myworkdayjobs.com/<site>`) ------------------------
# 2026-10-30 (reports/119): the first Workday tenants in the seed, read live that day from
# an unrestricted network (the cloud default network cannot reach myworkdayjobs.com).
_WORKDAY = [
    ('bostondynamics.wd1/Boston_Dynamics', 'Boston Dynamics', 'bostondynamics'),  # 87 live
    # NVIDIA (nvidia.wd5/NVIDIAExternalCareerSite) was here from 2026-11-03 (reports/135) to
    # 2026-12-14 (reports/172): Workday refused the weekly read partway from 11-17 and returned
    # nothing on 12-08 and 12-14. It is in the portal directory now (seed/not_indexed.py); its
    # company row keeps its postings as history and is marked no longer read by `ohp seed`.
    ('autostore.wd3/autostore', 'AutoStore', 'autostore'),  # 33 live
]

# --- Rippling (`ats.rippling.com/<slug>/jobs`) and Personio (`<slug>.jobs.personio.de`) ---
# 2026-10-30 (reports/121): readers ported from career-ops (MIT); every tenant read live that
# day with our default client. Rippling's list carries no posting date (date_signal
# not_reported_by_ats); Personio's XML feed carries createdAt.
# 2026-12-28 (reports/177): Forterra, Foundation Robotics, Mytra and Bonsai Robotics left the
# seed list. Rippling answered every read of all four with HTTP 403 on the 12-21 and 12-28
# weekly runs and on 12-22 from the maintainer's own computer; we stop rather than work around
# it. They are in the portal directory under the same company ids (seed/not_indexed.py).
_RIPPLING: list[tuple[str, str, str]] = []
_PERSONIO = [
    ('wandelbots', 'Wandelbots', 'wandelbots'),  # 11 live
    ('franka-robotics', 'Franka Robotics', 'franka-robotics'),  # 3 live
]

# --- Comeet (key "<slug>/<uid>/<token>") ------------------------------------------
# 2026-10-30 (reports/122): reader ported from career-ops (MIT). The uid and careers token
# are the ones the employer's own careers page publishes in plain text for this read
# (Imagry: imagry.co/careers, inline `comeetvar`). 7 live that day.
_COMEET = [
    ('imagry/B7.00F/7BF2E7A1EFC1EFCF7E7BF36393DF826BB2E7A', 'Imagry', 'imagry'),
    # 2026-11-03 (reports/136): found through Mobileye's careers page; the page we tried on
    # 10-31 was a dead address. 11 live, no posting date (time_updated only).
    ('mentee_robotics/6A.002/A6248AE298853101F2614C45D7214C433EA5310', 'Mentee Robotics', 'mentee-robotics'),
]

# --- Hong Kong finance, middle and back office: the first zero-extraction sector -------
# Howard 2026-11-17 (reports/150, 151): a pilot outside engineering. Every board below was
# found on the employer's own careers page and read live that day by a Default-environment
# session (reports/151): HK postings in brackets. Each row keeps the Hong Kong postings only
# ("|place=hong kong", ats/base.split_scope), so a bank's worldwide board does not swell the
# snapshot, and the sector is never sent to a paid extractor (seed/sectors.ZERO_EXTRACTION).
# Read but not added: Optiver and XTX (no HK posting). Eleven Workday boards (HKEX, AIA,
# Prudential, FWD, Sun Life, DBS, CLSA, BlackRock, Invesco, PIMCO, Bank of America) answered
# HTTP 429 twice and were left alone; the weekly run may try them later through probe-boards.
# 2026-11-30 (reports/159): Citi, Barclays and Fidelity International left the seed list. Their
# Workday boards refused the weekly read from GitHub's runners (HTTP 429) on 11-17, 11-23 and
# 11-30, the last two at the slowed pace of 0.8.75; they are in the portal directory instead
# (seed/not_indexed.py), and read_board still reads them live from a seeker's own machine.
_HK = "|place=hong kong"
_HK_FINANCE: list[tuple[str, str, str, str]] = [
    ("beisen", "cicc" + _HK, "中金公司 CICC", "cicc-hk"),                                          # 67
    ("greenhouse", "schonfeld" + _HK, "Schonfeld", "schonfeld-hk"),                                # 16
    ("greenhouse", "towerresearchcapital" + _HK, "Tower Research Capital", "tower-research-hk"),    # 15
    ("ashby", "airwallex" + _HK, "Airwallex 空中云汇", "airwallex-hk"),                             # 12
    ("workday", "statestreet.wd1/Global" + _HK, "State Street 道富", "state-street-hk"),            # 11
    ("greenhouse", "flowtraders" + _HK, "Flow Traders", "flow-traders-hk"),                        # 11
    ("greenhouse", "veritiongroupllc" + _HK, "Verition", "verition-hk"),                           # 6
    ("greenhouse", "worldquant" + _HK, "WorldQuant", "worldquant-hk"),                             # 1
]

_SELF_REPORTED = [(e.slug, e.name) for e in SELF_REPORTED_EMPLOYERS.values()]


@dataclass(frozen=True)
class BoardGone:
    """A board the seed list used to read that no longer exists where it was: the vendor's
    public endpoint answers 404 for the tenant. The employer has moved its postings somewhere
    we have not found yet (or a system this index cannot read), so the company leaves the
    seed list, `ohp seed` marks it retired, and its postings are closed: the addresses they
    carried are gone, which is exactly what `delisted_at` records. When the new board is
    found and readable, put the employer back in the seed list with the same company id and
    delete its line here."""
    vendor: str
    tenant: str
    last_read: str      # the last weekly read that returned postings
    gone_since: str     # the earliest weekly read on record that the endpoint answered 404
    checked: str        # the day one more identical read confirmed it


# Measured, not inferred (reports/166): each endpoint was read once more with our own client
# on 2026-12-08 and answered 404; the boards we could name on the other vendors we read
# (Greenhouse, Lever, Ashby) did not exist either. The local session then opened each
# employer's careers page in a browser (2026-12-09): Abnormal Security, Browserbase and
# Mistral AI post on boards this index reads and are back in the seed list above. Cursor's
# careers page showed "No open positions at this time." and linked to no hiring system, so
# there is nothing to read and it stays here.
BOARDS_GONE: dict[str, BoardGone] = {
    "cursor": BoardGone("ashby", "cursor", "2026-11-30", "2026-12-07", "2026-12-08"),
}


def all_candidates() -> list[Candidate]:
    out: list[Candidate] = []
    for vendor, rows in (
        ("greenhouse", _GREENHOUSE),
        ("lever", _LEVER),
        ("ashby", _ASHBY),
        ("beisen", _BEISEN),
        ("moka", _MOKA),
        ("lixiang", _LIXIANG),
        ("nio", _NIO),
        ("workable", _WORKABLE),
        ("smartrecruiters", _SMARTRECRUITERS),
        ("workday", _WORKDAY),
        ("rippling", _RIPPLING),
        ("personio", _PERSONIO),
        ("comeet", _COMEET),
        ("self_reported", _SELF_REPORTED),
    ):
        for row in rows:
            tenant, name = row[0], row[1]
            company_id = row[2] if len(row) > 2 else None
            out.append(
                Candidate(vendor=vendor, tenant=tenant, name=name, company_id=company_id)
            )
    for vendor, tenant, name, company_id in _HK_FINANCE:
        out.append(Candidate(vendor=vendor, tenant=tenant, name=name, company_id=company_id))
    return out


def candidate_count() -> int:
    return (
        len(_GREENHOUSE) + len(_LEVER) + len(_ASHBY) + len(_BEISEN) + len(_MOKA)
        + len(_LIXIANG)
        + len(_NIO)
        + len(_WORKABLE)
        + len(_SMARTRECRUITERS)
        + len(_WORKDAY)
        + len(_RIPPLING)
        + len(_PERSONIO)
        + len(_COMEET)
        + len(_SELF_REPORTED)
        + len(_HK_FINANCE)
    )

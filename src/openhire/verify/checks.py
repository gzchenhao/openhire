"""Facts about an employer that the employer did not supply.

These checks serve two callers with the same code: the maintainer verifying a
self-reported roster (scripts/verify_employer.py) and the `check_employer` MCP tool a job
seeker asks "is this company what it says it is?". Every function returns a small dict
with a `status` the caller can print as-is:

    verified        the fact was confirmed from the named source at the named time
    not_verified    the source answered and did not confirm it
    unavailable     the source could not be reached or carries no record (never a verdict)
    not_applicable  the check does not apply to this employer

Network functions make exactly one plain GET each (the .hk registration date is one plain
whois query to the .hk registry instead). A failure is `unavailable`, never a retry with a
different client identity (CLAUDE.md: being blocked means stop).
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from .. import config

USCC_ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"
USCC_WEIGHTS = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30]
ICP_RE = re.compile(
    r"[京津沪渝冀晋蒙辽吉黑苏浙皖闽赣鲁豫鄂湘粤桂琼川贵云藏陕甘青宁新]ICP[备证]\s*\d{6,9}\s*号(?:\s*-\s*\d+)?"
)
MIN_DOMAIN_AGE_DAYS = 180

# The shapes recruitment scams take (the 缅北 playbook: a high-paid job abroad, flights and
# board paid, no experience needed, "customer service" or "typist" roles, pay by the day).
# A real robotics or autonomous-driving role never needs these words (reports/064).
RED_FLAGS = (
    "境外", "海外高薪", "柬埔寨", "缅甸", "缅北", "迪拜", "菲律宾", "包机票", "包吃住", "日结", "周结",
    "高薪诚聘", "无需经验", "不限经验", "不限学历", "打字员", "网络推广", "博彩", "彩票", "电销",
    "电话销售", "刷单", "急招", "签证办理", "护照", "出国务工", "月入过万", "轻松",
    "no experience", "visa provided", "flights paid", "typing job", "daily pay",
    # The same lures in traditional characters, as Hong Kong and Taiwan ads write them
    # (reports/068). Words whose traditional form equals the simplified one are not repeated.
    "包機票", "免費機票", "免费机票", "包食宿", "日結", "週結", "高薪誠聘", "無需經驗", "不限經驗",
    "不限學歷", "打字員", "網絡推廣", "電銷", "電話銷售", "刷單", "簽證辦理", "護照", "出國務工",
    "月入過萬", "輕鬆",
    # Hong Kong Police / Security Bureau job-scam markers (reports/068): money asked up front,
    # no interview, contact only through a messaging app.
    "押金", "保证金", "保證金", "培训费", "培訓費", "无需面试", "無需面試", "telegram", "whatsapp only",
)

# What a scam says in a private message rather than in a posting (reports/108: on Zhihu the
# frauds people describe happened in chat: "add my WeChat", "install our app", "pay the
# medical-check fee", "the training is on a loan"). Matched like RED_FLAGS, on top of them.
MESSAGE_RED_FLAGS = (
    "加微信", "加我微信", "加个微信", "加v", "微信联系", "加qq", "加群", "进群", "下载", "安装", "app",
    "共享屏幕", "屏幕共享", "体检费", "服装费", "设备费", "资料费", "报名费", "办卡费", "工本费",
    "贷款", "分期", "先交", "先付", "垫付", "转账", "收款码", "银行卡", "验证码", "身份证照片",
    "手持身份证", "返利", "点赞", "做任务", "兼职", "高薪", "不用面试", "直接入职",
    "add me on wechat", "download", "install", "screen share", "training fee", "upfront", "gift card",
)

# Words that say the contract may be with an outsourcing or staffing firm rather than the
# company named in the ad (reports/108: "卖人头" was a concrete harm in the comments). Shown
# as "these words appear", never as a judgement: outsourcing is legal and common.
OUTSOURCING_WORDS = (
    "外包", "劳务派遣", "派遣", "人力外包", "人力资源服务", "驻场", "甲方", "乙方", "第三方签约",
    "代招", "外派", "outsourc", "staffing agency", "contract-to-hire", "via agency", "dispatched",
)

# Hosts that belong to a recruiting vendor, never to the employer: a careers_url on one of
# these says nothing about the employer's own domain.
VENDOR_HOST_SUFFIXES = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "zhiye.com", "mokahr.com", "jobs.feishu.cn",
    "workday.com", "myworkdayjobs.com", "github.com", "githubusercontent.com",
)


# --- pure --------------------------------------------------------------------------------
def uscc_check_digit(prefix17: str) -> str:
    total = sum(USCC_ALPHABET.index(ch) * w for ch, w in zip(prefix17, USCC_WEIGHTS))
    return USCC_ALPHABET[(31 - total % 31) % 31]


def uscc_valid(code: str | None) -> tuple[bool, str]:
    """GB 32100-2015: 18 characters from a 31-symbol alphabet, last one a check digit."""
    code = (code or "").strip().upper()
    if len(code) != 18:
        return False, "统一社会信用代码应为 18 位"
    if any(ch not in USCC_ALPHABET for ch in code):
        return False, "含有非法字符（不含 I、O、S、V、Z）"
    if uscc_check_digit(code[:17]) != code[17]:
        return False, "校验位不对，多半是抄错或编造"
    return True, "格式与校验位正确（这只证明它像一个真代码，登记记录仍要去公示系统查）"


def normalise_domain(value: str | None) -> str:
    v = (value or "").strip().lower()
    if "://" in v:
        v = urlparse(v).hostname or ""
    v = v.split("/")[0]
    return v[4:] if v.startswith("www.") else v


# Mailbox providers anyone can sign up to (reports/174, item 7). An address on one of these
# says nothing about which company is behind it; an address on any other domain points at a
# domain that can be looked up like a company's site. Kept short and well known on purpose.
PUBLIC_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "yahoo.com", "yahoo.com.hk", "yahoo.com.tw", "yahoo.co.jp", "ymail.com", "icloud.com",
    "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "gmx.net",
    "mail.com", "yandex.com", "yandex.ru", "zoho.com", "naver.com", "hanmail.net",
    "qq.com", "foxmail.com", "163.com", "126.com", "yeah.net", "sina.com", "sina.cn",
    "sohu.com", "139.com", "189.cn", "wo.cn", "aliyun.com", "tom.com", "21cn.com",
    "netvigator.com",
})
_EMAIL_RE = re.compile(r"[^@\s<>()\[\],;:\"]+@((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})")


def email_domain(address: str | None) -> str | None:
    """The domain of one e-mail address, lower case; None when it is not one address."""
    m = _EMAIL_RE.fullmatch((address or "").strip().lower().rstrip("."))
    return normalise_domain(m.group(1)) if m else None


def is_public_mail(domain: str | None) -> bool:
    d = normalise_domain(domain)
    return bool(d) and any(d == p or d.endswith("." + p) for p in PUBLIC_MAIL_DOMAINS)


def same_domain(host: str | None, domain: str) -> bool:
    h = normalise_domain(host)
    return bool(h) and (h == domain or h.endswith("." + domain))


def is_vendor_host(host: str | None) -> bool:
    h = (host or "").lower()
    return any(h == s or h.endswith("." + s) for s in VENDOR_HOST_SUFFIXES)


def own_domain_from_url(url: str | None) -> str | None:
    """The employer's own domain if `url` is on it, else None (a vendor-hosted board)."""
    host = urlparse(url or "").hostname
    if not host or is_vendor_host(host):
        return None
    return normalise_domain(host)


def sender_matches(sender_domain: str | None, domain: str) -> tuple[bool, str]:
    s = normalise_domain(sender_domain)
    if not s:
        return False, "没有发件域名"
    if s == domain or s.endswith("." + domain):
        return True, f"发件域名 {s} 属于 {domain}"
    return False, f"发件域名 {s} 不是 {domain}；相似域名是冒充的常用手法，按不通过处理"


def red_flags_in(*texts) -> list[str]:
    blob = " ".join(str(t or "") for t in texts).lower()
    return [w for w in RED_FLAGS if w.lower() in blob]


def message_red_flags_in(*texts) -> list[str]:
    blob = " ".join(str(t or "") for t in texts).lower()
    seen = [w for w in RED_FLAGS if w.lower() in blob]
    return seen + [w for w in MESSAGE_RED_FLAGS if w.lower() in blob and w not in seen]


def outsourcing_words_in(*texts) -> list[str]:
    blob = " ".join(str(t or "") for t in texts).lower()
    return [w for w in OUTSOURCING_WORDS if w.lower() in blob]


def email_on_domain(email: str, domain: str) -> bool:
    host = email.rsplit("@", 1)[-1].strip().lower()
    domain = domain.lower()
    return bool(host) and (host == domain or host.endswith("." + domain))


# --- one plain GET each --------------------------------------------------------------------
# These helpers fetch addresses a caller typed: an employer's domain, the page a phone number
# sits on. On a laptop that request leaves the user's own network. On the hosted endpoint it
# would leave OURS, so a domain that resolves to 127.0.0.1, 10.x, a link-local or a cloud
# metadata address (169.254.169.254) must never be fetched (SSRF). Redirects are followed by
# hand so every hop gets the same check.
_REDIRECTS = (301, 302, 303, 307, 308)
_MAX_HOPS = 5
_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")


def _blocked_reason(url: str) -> str | None:
    """Why this URL must not be fetched from here, or None when it may be."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "scheme"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "no_host"
    try:
        port = parsed.port
    except ValueError:
        return "port"
    if port not in (None, 80, 443):
        return "port"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return None if (ip.is_global and not ip.is_multicast) else "private_ip"
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES) or "." not in host:
        return "private_name"
    try:
        infos = socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return None  # unresolvable here: let the request fail as the network failure it is
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except (ValueError, IndexError, TypeError):
            continue
        if not addr.is_global or addr.is_multicast:
            return "private_ip"
    return None


def _get(url: str, timeout: float | None = None) -> httpx.Response | None:
    """One GET; None on a network failure or on an address this process must not reach."""
    try:
        for _ in range(_MAX_HOPS + 1):
            if _blocked_reason(url):
                return None
            r = httpx.get(
                url, timeout=timeout or config.HTTP_TIMEOUT_SECONDS, follow_redirects=False,
                headers={"User-Agent": config.USER_AGENT},
            )
            headers = getattr(r, "headers", None) or {}
            location = headers.get("location") if r.status_code in _REDIRECTS else None
            if not location:
                return r
            url = urljoin(url, location)
        return None
    except httpx.HTTPError:
        return None


def homepage_check(domain: str, icp: str | None = None, name: str | None = None) -> dict:
    """What the employer's own homepage says: its ICP 备案号 and whether the name appears."""
    r = _get(f"https://{domain}/")
    if r is None:
        return {"status": "unavailable", "reason": "network", "icp_on_page": [],
                "note": (f"本次没有连上 https://{domain}/（网络不通或超时），说明的是这次查询的网络，不是这个站；"
                         "备案号可以自己在工信部备案查询 https://beian.miit.gov.cn/ 按域名查")}
    if r.status_code != 200:
        return {"status": "unavailable", "reason": "http_status", "icp_on_page": [],
                "note": f"https://{domain}/ 回了 HTTP {r.status_code}，首页读不到"}
    html = r.text
    found = sorted({re.sub(r"\s+", "", f) for f in ICP_RE.findall(html)})
    out = {"icp_on_page": found, "name_on_page": bool(name and name in html)}
    want = re.sub(r"\s+", "", icp or "")
    if want:
        out["icp_matches"] = want in found
        out["status"] = "verified" if out["icp_matches"] else "not_verified"
        out["note"] = ("首页页脚有申请人给的备案号" if out["icp_matches"]
                       else f"首页没有申请人给的备案号 {want}；页脚备案号 {found or '无'}")
    else:
        out["status"] = "verified" if found else "not_verified"
        out["note"] = ("首页页脚有备案号 " + ", ".join(found)) if found else "首页没有备案号（海外公司正常；国内公司值得问一句）"
    if name and not out["name_on_page"]:
        out["note"] += "；首页正文没有出现这个名字（只写简称的站很常见）"
    return out


# .hk names: the registry (HKIRC) is not in the IANA RDAP bootstrap, so rdap.org answers 404
# for every .hk name, registered or not, and the note read "not registered or misspelled"
# for a live domain (futurevision.hk, 2026-12-15: a fraudulent hirer's domain, 18 days old).
# The registry's own whois server answers on port 43 with the commencement date.
HKIRC_WHOIS_HOST = "whois.hkirc.hk"
HKIRC_SITE = "https://www.hkirc.hk/"
HKIRC_SOURCE = "HKIRC whois (the .hk registry's own record)"
_WHOIS_MAX_BYTES = 65536
_HK_DOMAIN_RE = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+hk")
_HK_COMMENCED_RE = re.compile(r"Domain Name Commencement Date:\s*(\d{2})-(\d{2})-(\d{4})")
_HK_NOT_REGISTERED = "has not been registered"


def is_hk_domain(domain: str | None) -> bool:
    return (domain or "").strip().lower().rstrip(".").endswith(".hk")


def _whois_hk(domain: str, timeout: float | None = None) -> str | None:
    """One whois query to the .hk registry; None on a network failure.

    The host is fixed and the caller has matched `domain` against _HK_DOMAIN_RE, so nothing
    but a plain domain name goes on the wire."""
    try:
        with socket.create_connection((HKIRC_WHOIS_HOST, 43),
                                      timeout=timeout or config.HTTP_TIMEOUT_SECONDS) as conn:
            conn.sendall(domain.encode("ascii") + b"\r\n")
            chunks, size = [], 0
            while size < _WHOIS_MAX_BYTES:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
        return b"".join(chunks).decode("utf-8", "replace")
    except (OSError, UnicodeError):
        return None


def _domain_age_hk(domain: str) -> dict:
    """Registration date of a .hk name from the registry's whois (commencement date)."""
    lookup = f"可以自己到 .hk 注册局（HKIRC）网站 {HKIRC_SITE} 的 WHOIS 查询里查"
    if not _HK_DOMAIN_RE.fullmatch(domain):
        return {"status": "unavailable", "reason": "no_record", "source": HKIRC_SOURCE,
                "note": "这个 .hk 域名的写法不是一个域名，没有去查；先核对拼写"}
    text = _whois_hk(domain)
    if text is None:
        return {"status": "unavailable", "reason": "network", "source": HKIRC_SOURCE,
                "note": "本次没有连上 .hk 注册局（HKIRC）的 whois 服务器（网络不通或超时），说明的是这次查询的网络，不是这个域名；" + lookup + "注册日期"}
    if _HK_NOT_REGISTERED in text:
        return {"status": "unavailable", "reason": "no_record", "source": HKIRC_SOURCE,
                "note": ".hk 注册局（HKIRC）答复这个域名没有注册；先核对拼写，再用公司注册名查"}
    m = _HK_COMMENCED_RE.search(text)
    try:
        registered = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
    except ValueError:
        registered = None
    if registered is None:
        # The registry answered without a record and without saying "not registered" (it
        # sends a bare code such as CMM174 at times): that says nothing about the domain.
        return {"status": "unavailable", "source": HKIRC_SOURCE,
                "note": ".hk 注册局（HKIRC）这次的答复里没有注册日期，也没有说这个域名没注册，说明不了这个域名；过几分钟再查一次，" + lookup}
    age = (dt.date.today() - registered).days
    return {"status": "verified" if age >= MIN_DOMAIN_AGE_DAYS else "not_verified",
            "registered": registered.isoformat(), "age_days": age, "source": HKIRC_SOURCE,
            "note": f"域名注册于 {registered}，{age} 天" + ("" if age >= MIN_DOMAIN_AGE_DAYS else f"，不足 {MIN_DOMAIN_AGE_DAYS} 天")}


# A registration date does not change from one hour to the next, and a registry limits how
# often one address may ask (HKIRC answered a bare code, CMM174, to repeated queries on
# 2026-12-15). A date the registry gave is kept for a day: in this process, and on the
# user's own machine in OPENHIRE_HOME/domain_age.json. The hosted endpoint keeps it in
# memory only (it writes nothing about what was asked). Only an answer that carries a
# date is kept; "no record" and "could not connect" are asked again every time.
DOMAIN_AGE_KEPT_HOURS = 24
_DOMAIN_AGE_MAX_KEPT = 500
_DOMAIN_AGE_MEMORY: dict[str, dict] = {}


def _domain_age_file():
    return config.CLIENT_HOME / "domain_age.json"


def _writes_domain_age_file() -> bool:
    return os.environ.get("OPENHIRE_HOSTED") != "1"


def clear_domain_age_cache() -> None:
    _DOMAIN_AGE_MEMORY.clear()
    try:
        _domain_age_file().unlink()
    except OSError:
        pass


def _kept_domain_age(domain: str) -> dict | None:
    kept = _DOMAIN_AGE_MEMORY.get(domain)
    if kept is None and _writes_domain_age_file():
        try:
            kept = json.loads(_domain_age_file().read_text(encoding="utf-8")).get(domain)
        except (OSError, ValueError, AttributeError):
            kept = None
    try:
        asked = dt.datetime.fromisoformat(kept["looked_up_at"])
        registered = dt.date.fromisoformat(kept["registered"])
    except (TypeError, KeyError, ValueError):
        return None
    if dt.datetime.now(dt.timezone.utc) - asked > dt.timedelta(hours=DOMAIN_AGE_KEPT_HOURS):
        return None
    out = _dated_answer(registered, kept.get("source"))
    out["looked_up_at"] = kept["looked_up_at"]
    out["from_kept_answer"] = True
    return out


def _keep_domain_age(domain: str, answer: dict) -> None:
    row = {"registered": answer["registered"], "source": answer.get("source"),
           "looked_up_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if len(_DOMAIN_AGE_MEMORY) >= _DOMAIN_AGE_MAX_KEPT:
        _DOMAIN_AGE_MEMORY.clear()
    _DOMAIN_AGE_MEMORY[domain] = row
    if not _writes_domain_age_file():
        return
    path = _domain_age_file()
    try:
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = {}
        if not isinstance(rows, dict) or len(rows) >= _DOMAIN_AGE_MAX_KEPT:
            rows = {}
        rows[domain] = row
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # a read-only home folder: the answer is still given, only not kept


def _dated_answer(registered: dt.date, source: str | None = None) -> dict:
    age = (dt.date.today() - registered).days
    out = {"status": "verified" if age >= MIN_DOMAIN_AGE_DAYS else "not_verified",
           "registered": registered.isoformat(), "age_days": age,
           "note": f"域名注册于 {registered}，{age} 天" + ("" if age >= MIN_DOMAIN_AGE_DAYS else f"，不足 {MIN_DOMAIN_AGE_DAYS} 天")}
    if source:
        out["source"] = source
    return out


def is_country_suffix(domain: str | None) -> bool:
    """A two-letter (country or territory) suffix. Many of their registries are not served
    by RDAP, so rdap.org answers 404 for every name under them, registered or not."""
    last = (domain or "").strip().lower().rstrip(".").rsplit(".", 1)[-1]
    return len(last) == 2 and last.isalpha()


def domain_age(domain: str) -> dict:
    """Registration date via RDAP (rdap.org bootstraps to the right registry); a .hk name
    is asked of the .hk registry's whois, since .hk is not served by RDAP. A date the
    registry gave is kept for a day (see above), so asking twice is one query."""
    key = (domain or "").strip().lower().rstrip(".")
    kept = _kept_domain_age(key)
    if kept is not None:
        return kept
    answer = _domain_age_asked(domain)
    if answer.get("registered"):
        _keep_domain_age(key, answer)
    return answer


def _domain_age_asked(domain: str) -> dict:
    if is_hk_domain(domain):
        return _domain_age_hk(domain.strip().lower().rstrip("."))
    r = _get(f"https://rdap.org/domain/{domain}")
    if r is None:
        # A network failure is about this query, not about the domain: say so, or a seeker
        # behind a restricted network reads "no record" as a mark against the employer.
        return {"status": "unavailable", "reason": "network",
                "note": "本次没有连上 RDAP（网络不通或超时），说明的是这次查询的网络，不是这个域名；可以自己在 ICANN 查询页 https://lookup.icann.org 查注册日期"}
    if r.status_code != 200 and is_country_suffix(domain) and not domain.lower().endswith(".cn"):
        # Persona case 2026-12-15 (.hk, before it had its own lookup): "not registered or
        # misspelled" was said of a live domain because its registry is not in RDAP. For a
        # country suffix a 404 cannot tell "not registered" from "this suffix is not served".
        suffix = "." + domain.lower().rstrip(".").rsplit(".", 1)[-1]
        return {"status": "unavailable", "reason": "suffix_not_covered",
                "note": (f"RDAP 没有答出这个域名（HTTP {r.status_code}）。不少国家和地区后缀的注册局不走 RDAP，"
                         f"所以这一条分不出是域名没有注册，还是 {suffix} 这个后缀在 RDAP 里查不了；"
                         f"这说明不了这个域名。注册日期可以到 {suffix} 的注册局网站查")}
    if r.status_code != 200:
        return {"status": "unavailable", "reason": "no_record",
                "note": (f"RDAP 没有这个域名的注册记录（HTTP {r.status_code}"
                         + ("；.cn 域名常见，.cn 的注册信息不走 RDAP）" if domain.lower().endswith(".cn") else
                            "；通用后缀查不到通常说明域名没有注册或拼错了，先核对拼写）")
                         + "；可以自己在 ICANN 查询页 https://lookup.icann.org 再查一次")}
    try:
        events = r.json().get("events", [])
        reg = next((e["eventDate"] for e in events if e.get("eventAction") == "registration"), None)
    except (ValueError, KeyError, TypeError, AttributeError):
        reg = None
    if not reg:
        return {"status": "unavailable", "note": "RDAP 返回里没有注册日期"}
    registered = dt.datetime.fromisoformat(reg.replace("Z", "+00:00")).date()
    age = (dt.date.today() - registered).days
    return {"status": "verified" if age >= MIN_DOMAIN_AGE_DAYS else "not_verified",
            "registered": registered.isoformat(), "age_days": age,
            "note": f"域名注册于 {registered}，{age} 天" + ("" if age >= MIN_DOMAIN_AGE_DAYS else f"，不足 {MIN_DOMAIN_AGE_DAYS} 天")}


def wayback_first_capture(domain: str) -> dict:
    """Earliest Wayback Machine capture that answered 200."""
    r = _get(f"https://web.archive.org/cdx/search/cdx?url={domain}&output=json&limit=1&fl=timestamp&filter=statuscode:200")
    if r is None:
        return {"status": "unavailable", "reason": "network",
                "note": "本次没有连上互联网档案馆（网络不通或超时），说明的是这次查询的网络，不是这个站"}
    if r.status_code != 200:
        return {"status": "unavailable", "reason": "http_status", "note": f"互联网档案馆回了 HTTP {r.status_code}，没有给出记录"}
    try:
        rows = r.json()
        ts = rows[1][0] if len(rows) > 1 else None
    except (ValueError, IndexError, TypeError):
        ts = None
    if not ts:
        return {"status": "unavailable", "note": "互联网档案馆没有这个站的抓取记录（新站或被 robots 挡住）"}
    first = dt.datetime.strptime(ts[:8], "%Y%m%d").date()
    age = (dt.date.today() - first).days
    return {"status": "verified" if age >= MIN_DOMAIN_AGE_DAYS else "not_verified",
            "first_capture": first.isoformat(), "age_days": age,
            "note": f"互联网档案馆首次抓取 {first}，{age} 天前"}


def phone_on_page(phone: str | None, page: str | None, domain: str) -> dict:
    if not phone or not page:
        return {"status": "not_verified", "note": "没有公开电话或它所在的页面网址"}
    if not same_domain(urlparse(page).hostname, domain):
        return {"status": "not_verified", "note": f"电话所在页面 {page} 不在 {domain} 域名下；回拨号码必须来自公司自己的站"}
    r = _get(page)
    if r is None or r.status_code != 200:
        return {"status": "unavailable", "note": "电话页面打不开，人工到官网找号码"}
    digits = re.sub(r"\D", "", phone)
    ok = len(digits) >= 7 and digits in re.sub(r"\D", "", r.text)
    return {"status": "verified" if ok else "not_verified",
            "note": "号码出现在公司自己的页面上，回拨它" if ok else "页面上没有这个号码；回拨时用页面上的号码，不用邮件里的"}


def footprints(links: list[str | None], domain: str) -> dict:
    checked = []
    for u in [x for x in links if x]:
        r = _get(u)
        checked.append({"url": u, "ok": bool(r is not None and r.status_code == 200),
                        "own_domain": same_domain(urlparse(u).hostname, domain)})
    if not checked:
        return {"status": "not_verified", "note": "没有行业足迹链接", "links": []}
    resolving = [c for c in checked if c["ok"]]
    if resolving and any(c["own_domain"] for c in resolving):
        status = "verified"
    elif resolving:
        status = "not_verified"
    else:
        status = "unavailable"
    return {"status": status, "links": checked,
            "note": "链接可打开；是不是智驾 / 具身 / AI 基础设施的真足迹，要人工看" if resolving else "链接都打不开"}

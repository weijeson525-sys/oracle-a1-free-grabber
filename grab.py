#!/usr/bin/env python3
"""Oracle Always Free A1 capacity grabber v2.7 (Singapore AD-1).

谱系：v2 → v2.1 → v2.2 → v2.3 → v2.5（10-21 上线，7.9 天 3404 次发射、0 落地）
→ v2.6。v2.5 的三条免费额度护栏、幂等重放、过期守卫、鉴权连败容忍、原子写、
单实例锁全部原样保留。v2.6 的核心是两个量：单位时间里的有效探测次数（1、2、5），
和每次探测覆盖的容量范围（3、4）；其余是可观测性（6）与三处潜伏缺陷（7、8、9）。
依据是 V25_DATA_20261028 数据包。

v2.7 相对 v2.6 的改动（依据 2026-11-11 数据包，v2.6 窗口 11,650 个容量应答）
---------------------
A. 429 是一条硬性的最小发射间隔，不是随机限流，也不是「与节奏无关」。按
   发射到发射的间隔（日志 gap 字段）分档：<90s → 约 41% 被 429；90s 23%；
   91s 3.7%；≥92s → 5,500 次里 4 次（0.07%）。v2.5 窗口同样成立：60–90s
   76%，≥100s 2,846 次里 1 次。v2.6 的控制器以「429 率 12%–25%」为稳态，
   等于主动把间隔压到 90s 以下去换 429：每天约 120 次发射（14%）白送给限
   流器，实得容量应答约 720 个/天。
   现在节奏 = 发射到发射 95s 地板 + 0–5s 单向抖动（只加不减），按上一次
   【发射时刻】排程而不是按应答时刻。预期 429 归零、容量应答约 885 个/天
   （约 +22%）。
B. 控制器降级为保险丝：窗口 40 个应答里出现 ≥2 个 429（说明 Oracle 改了
   阈值）才把间隔上调 10%；连续 40 个零 429 时每批回落 3%，直到 95s 地板。
C. 重启后不再立刻发射：距上一发不足 95s 时先补足再发（平台每天重启约 10
   次，每次都可能撞进 90s 窗口换一个 429）。
D. 落地后立即发第二台的热路径不变（那一发即使 429 也只多等一个间隔）。

v2.6 相对 v2.5 的改动（保留原记录；第 1、2 条的节奏结论已被 v2.7-A 取代）
---------------------
1. 429 不再罚站。v2.5 每次 429 固定退避 600s 起（连击翻倍到 3600s），250 次
   429 ≈ 44 小时盲区，占 7.9 天的 23%。按日看，节奏在 350–500 次/天之间变了
   1.4 倍，429 占比始终在 6.5%–8.3%，与节奏无关——这不是我们发太快招来的限
   流，罚站换不回任何东西。现在首次 429 只等一个正常间隔，连续 429 才翻倍，
   封顶 300s；有 Retry-After 一律服从。
2. 间隔控制器重写。v2.5 的死区 [3%,15%] 恰好罩住真实 429 率，又逐次乘
   1.3/0.92：一簇 429 就把间隔推高，之后要 50 个窗口里不超过 1 个 429 才回落
   （虚拟时钟模拟：同一个随机世界只换种子，吞吐差一倍，间隔能卡在 446s）。
   现在每 10 个容量应答才判一次、看最近 40 个；429 ≤10% 降 10%，≥25% 升 25%，
   中间保持；地板 60s（v2.5 为 120s），升级后从 90s 起缓降。
3. 故障域只发「不指定」。Oracle 排障文档：不指定 FD 时由 OCI 分配最佳 FD。
   四档各约 850 次、无容量率无差异；而释放出来的容量通常落在某一个 FD 的某台
   宿主机上——指定 FD 的请求只覆盖其中 1/3，v2.5 四档轮换平均每次只覆盖一半。
4. 落地第一台后立即发第二台。容量往往成块释放，落地那一刻最可能还有余量；
   v2.5 要先轮询 RUNNING（最长 5 分钟）再睡 30s。现在核一次真实用量就发，
   RUNNING/公网 IP 的跟进挪到等待时间里做。配套：刚落地、列表还看不到的实例
   按落地规格补计入用量，存储另设下限——两者只用来拦「再发」，满额收尾仍只
   认远程列表里真实看得到的实例。
5. 去掉启动随机延迟（0–45s）：单实例有锁，无惊群可防，每次重启都白丢。
6. 可观测：每次发射记 gap/lat；重启时记丢掉的探测时间；重复启动时记下拉起者
   （父/祖父进程命令行、uid、HOME、cgroup 单元），锁文件不再被重复实例清空；
   错误行统一带 ERROR[...] 前缀。新增 --report：只读解析 grab.log（兼容 v2.5
   格式），给出 429 与间隔/时段的关系、时间去向、重启与重复启动统计。
7. fatal_quota 只认 4xx。v2.5 对任何状态码按子串 limit/quota/free 匹配，一条
   消息里带 "limit" 的瞬时 5xx 就能把抢容永久停掉。
8. grab_success.json 改为合并写：v2.5 满额收尾时会用 public_ip=None 覆盖掉第
   一台早已拿到的 IP。
9. 公网 IP 查询修正：list_vnic_attachments 属于 ComputeClient，v2.5 调在
   VirtualNetworkClient 上——真实 SDK 里抛 AttributeError 被吞掉，落地后永远
   拿不到 IP；v2.5 的 mock 把这个方法也放错了地方，所以从没测出来。新增两道
   防线：CHK-17 拿真实 SDK 的类核对脚本调用的每个方法；M0 禁止 mock 模拟真实
   SDK 里不存在的方法。

v2.5 相对 v2.3 的改动（保留原记录）
---------------------
1. 删掉 storage_used 的 5 分钟缓存。落地一台之后的那次核查会命中落地之前的
   旧值，把 known_used_storage 从正确的 160GB 覆盖回 110GB，第二台据此放行
   → 210GB 越过 200GB 免费额度出账。缓存省的是每 25 分钟 2 个分页请求，换
   掉的是唯一一条会产生账单的护栏。（mock M1 实测：v2.3 走到 210GB，v2.5
   停在 160GB）
2. display_name 恢复确定性（muse-engine / muse-engine-2），并随 token 一起
   存进 pending_launch，重放时逐字取出。v2.3 每轮现生成 uuid 后缀，导致重放
   的请求体与原请求不同——重试令牌只对逐字相同的重发有意义，请求体一变它就
   不再是重发，P0-4 的防重复开机形同虚设。OCI 的 display_name 本就不要求唯
   一，那条"保证唯一"的改动解决的是不存在的问题。（mock M2：v2.3 三次重放
   三个机器名，v2.5 恒为一个）
3. 未决发射的过期守卫改为真正可达。v2.3 的守卫条件本身没错，但主循环在重放
   分支递增 attempts、刷新 at 之后，又无条件重建整个 pending_launch 字典，
   丢掉 attempts 并把 at 重置为当前时刻——计数永远回到 1、年龄永远约等于 0，
   两个条件都不可能成立。现在 pending 只在"新发射"分支写入一次，重放分支只
   原地递增 attempts 且绝不刷新 at。（mock M3：v2.3 连发 9 次只用 1 个令牌、
   守卫一次没响；v2.5 每 3 次换一个令牌）
4. 鉴权失败改为连败容忍：401/403 连续 AUTH_FAIL_MAX(3) 次才 park，中间任何
   非鉴权应答都清零。首次 401 就 park 会把时钟漂移、密钥轮换这类瞬时故障变
   成需要人工 --force 的永久停摆。同时按精确错误码匹配，避免把
   NotAuthorizedOrNotFound（预检缓存失效）误判成鉴权失败。
5. 新增 --mocktest：主循环级 mock 回归，7 条用例各自对准一个真实出现过的失
   效形态。这是必须的——v2.3 的两个 P0 功能带着 11 项全绿自检出厂，正因为
   那些用例手工造 dict 再读回来，从不驱动主循环，而 bug 只活在主循环里。
   --selftest 与 --mocktest 现在都完全隔离（含日志），绝不触碰生产目录。

自 v2.3 保留的改进
------------------
原子写（临时文件带 uuid + fsync + 目录 fsync + .bak 覆盖前校验合法性 + 损坏
自动回退并就地修复）；record_success 两阶段落盘与终态集合提前 break、非
RUNNING 跳过 VNIC 查询；ensure_network 的路由/安全列表去重；retry-after 容错
解析并上限 3600s；fcntl 单实例锁 + FD_CLOEXEC；日志与 metrics 20MB 轮转；
fd_stats 白名单过滤；分页按实际 HTTP 请求计数。

自 v2.2 保留的核心
------------------
FD 四档纯轮换（含不指定，由 OCI 自选）且不按历史拉黑任何 FD；三条免费额度护
栏（2 OCPU / 12 GB / 200 GB 含引导卷）；终态写 grab_done.json 哨兵并常驻挂
起，park() 抛 Terminal(BaseException) 不被发射路径吞掉；滚动 50 次窗口的 429
率闭环调节发射间隔；throttle 连击按时间衰减；用量查询连败 3 次则只等不发；
幂等重放命中时不重复计入用量，满额终态一律由远程核实分支下达。

用法
----
    python3 grab.py              # 正常抢容
    python3 grab.py --selftest   # 零 OCI 调用的单元级自检
    python3 grab.py --mocktest   # 零 OCI 调用的主循环级回归（虚拟时钟）
    python3 grab.py --report     # 只读：分析 grab.log（v2.5/v2.6 格式均可）
    python3 grab.py --force      # 忽略 grab_done.json 哨兵强制恢复抢容
    python3 grab.py --no-park    # 终态直接退出而非挂起（配 Restart=on-failure）
"""
import fcntl
import json
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
import types
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import oci
from oci.core import BlockstorageClient, ComputeClient, VirtualNetworkClient
from oci.core.models import (
    CreateInternetGatewayDetails,
    CreateSubnetDetails,
    CreateVcnDetails,
    CreateVnicDetails,
    IngressSecurityRule,
    InstanceSourceViaImageDetails,
    LaunchInstanceDetails,
    LaunchInstanceShapeConfigDetails,
    PortRange,
    RouteRule,
    TcpOptions,
    UpdateRouteTableDetails,
    UpdateSecurityListDetails,
)

BASE = os.path.expanduser("~/workspace/oracle")
STATE = os.path.join(BASE, "grab_state.json")
SUCCESS = os.path.join(BASE, "grab_success.json")
CACHE = os.path.join(BASE, "preflight_cache.json")
DONE = os.path.join(BASE, "grab_done.json")
METRICS = os.path.join(BASE, "grab_metrics.jsonl")
LOG = os.path.join(BASE, "grab.log")
LOCK_FILE = os.path.join(BASE, "grab.lock")
_LOCK_FD = None

TZ = ZoneInfo("Asia/Shanghai")
AD = "fZVV:AP-SINGAPORE-2-AD-1"
SHAPE = "VM.Standard.A1.Flex"

# ---- 免费额度护栏（三条，缺一不可）-----------------------------------------
TARGETS = [(1, 6)]            # 先落地 1C/6G 小规格，两台吃满 2C/12G 上限
FREE_OCPU_CAP = 2.0
FREE_MEM_CAP = 12.0
MIN_OCPU, MIN_MEM = 1.0, 6.0
STORAGE_CAP_GB = 200.0        # 引导卷 + 块卷合用总额（Always Free，home region）
BOOT_GB = 50                  # 两台共 100 GB，留一半余量给块卷/AMD micro 实例
MIN_BOOT_GB = 47              # Oracle 允许的引导卷下限

# ---- 节奏控制（v2.6 重写，见文件头第 1、2 条）--------------------------------
INTERVAL_START = 95.0         # v2.7：实测硬阈值约 91s，95s 起留 4s 余量
INTERVAL_MIN, INTERVAL_MAX = 95.0, 300.0   # 地板 = 发射到发射的最小间隔
PACE_SPREAD = 5.0             # 单向抖动：实际间隔落在 [interval, interval+5s]
JITTER_FRAC = 0.15            # 仅用于非节奏类等待的 ±15% 抖动
WINDOW = 50                   # outcomes 环形窗口（含 ok/err，兼容旧 state）
RATE_WINDOW = 40              # 控制器只看最近 40 个容量路径应答（ooc/429）
RATE_MIN_SAMPLES = 20
ADAPT_EVERY = 10              # 每 10 个容量应答判一次，不逐次乘
RATE_LO, RATE_HI = 0.0, 0.05   # 窗口零 429 才回落；≥2/40 即上调（保险丝）
STEP_DOWN, STEP_UP = 0.97, 1.10
THROTTLE_CAP = 300            # 连续 429 翻倍等待的封顶秒数（v2.5 为 3600）
THROTTLE_DECAY_AFTER = 1200   # 超过此时长未再限流则连击减一
STARTUP_JITTER = 0.0          # v2.5 为 0–45s；单实例有锁，无惊群可防

FAULT_DOMAINS = ["FAULT-DOMAIN-1", "FAULT-DOMAIN-2", "FAULT-DOMAIN-3"]
# v2.6 只发「不指定」（None），由 OCI 分配最佳 FD——Oracle 排障文档的原话建议。
# v2.5 四档轮换各约 850 次，无容量率 92.9/91.1/93.3/92.9%，无差异。
# 要恢复轮换，把下一行改回 FAULT_DOMAINS + [None]。
FD_POOL = [None]
FD_KEYS = FAULT_DOMAINS + ["ANY"]
USAGE_EVERY = 20              # 每 N 次尝试做一次真实远程用量核查（墙钟间隔与 v2.5 相当）
METRICS_EVERY = 10            # metrics 快照节拍不变，数据包口径连续
MAX_USAGE_FAIL = 3            # 连续失败次数达此值则本轮不发射
PENDING_MAX_TRIES = 3         # 同一令牌最多发射几次（含首次）
PENDING_MAX_AGE = 30 * 60     # 未决发射最长存活秒数，按首次发射时刻计龄
AUTH_FAIL_MAX = 3             # 连续鉴权失败几次才 park（401 常是时钟漂移等瞬时因素）
AUTH_RETRY_WAIT = 60.0
LANDED_TTL = 15 * 60          # 刚落地实例在列表追上之前按落地规格补计的最长时间
LISTING_WAIT = 20.0           # 等列表追上刚落地实例时的复查间隔
FOLLOWUP_MAX_TRIES = 40       # 每台实例 RUNNING/IP 跟进最多查几次
FINAL_FOLLOWUP_S = 300        # 满额收尾前最多再花多少秒补齐公网 IP
VERSION = "2.7"

_clock = time.time            # 唯一时间源；--mocktest / 模拟换成虚拟时钟


def now():
    return datetime.fromtimestamp(_clock(), TZ)


def now_iso():
    return now().isoformat(timespec="seconds")


def log(msg):
    os.makedirs(BASE, exist_ok=True)
    line = f"[{now_iso()}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    # P1-4: 20MB 轮转
    try:
        if os.path.getsize(LOG) > 20 * 1024 * 1024:
            bak = LOG + ".1"
            try:
                if os.path.exists(bak):
                    os.remove(bak)
            except OSError:
                pass
            try:
                os.rename(LOG, bak)
            except OSError:
                pass
    except OSError:
        pass


# =====================================================================
# 1. 原子文件读写与 .bak 恢复
# =====================================================================
def atomic_write_json(path, data, make_backup=True):
    """同目录临时文件 + fsync + os.replace；覆盖前把合法旧内容另存为 .bak。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    bak_path = path + ".bak"
    if make_backup and os.path.exists(path):
        try:
            with open(path, "rb") as src:
                raw = src.read()
            if raw.strip():
                json.loads(raw.decode("utf-8"))   # 只备份合法 JSON
                tmp_bak = bak_path + ".tmp"
                with open(tmp_bak, "wb") as dst:
                    dst.write(raw)
                    dst.flush()
                    os.fsync(dst.fileno())
                os.replace(tmp_bak, bak_path)
        except Exception:
            pass

    # P0-1: tmp 增加 uuid4 避免 pid 复用冲突
    tmp_path = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        # P0-1: 目录 fsync 保证重命名落盘，失败忽略
        try:
            dir_name = os.path.dirname(os.path.abspath(path)) or "."
            fd = os.open(dir_name, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except Exception:
            pass
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def safe_load_json(path, default=None):
    """主文件损坏或为空时自动回退 .bak，并就地修复主文件。"""
    if default is None:
        default = {}
    for candidate in (path, path + ".bak"):
        if os.path.exists(candidate):
            try:
                with open(candidate, encoding="utf-8") as f:
                    data = json.load(f)
                if candidate.endswith(".bak"):
                    log(f"WARNING: recovered corrupted "
                        f"{os.path.basename(path)} from .bak")
                    atomic_write_json(path, data, make_backup=False)
                return data
            except Exception:
                continue
    return dict(default)


def default_fd_stats():
    return {
        key: {
            "attempts": 0,
            "out_of_capacity": 0,
            "throttled": 0,
            "errors": 0,
            "successes": 0,
            "last_status": "none",
            "last_attempt_at": None,
        }
        for key in FD_KEYS
    }


def load_state(path=STATE):
    st = safe_load_json(path, default={})
    st.setdefault("status", "idle")
    st.setdefault("total_attempts", 0)
    st.setdefault("total_api_calls", 0)
    st.setdefault("api_breakdown",
                  {"launch": 0, "usage": 0, "preflight": 0, "followup": 0})
    st.setdefault("throttle_streak", 0)
    st.setdefault("last_throttle_at", None)
    st.setdefault("interval", INTERVAL_START)
    st.setdefault("outcomes", [])
    st.setdefault("throttle_rate_w", 0.0)
    st.setdefault("known_used_ocpu", 0.0)
    st.setdefault("known_used_mem", 0.0)
    st.setdefault("known_used_storage", 0.0)
    st.setdefault("known_live_count", 0)
    st.setdefault("usage_fail_streak", 0)
    st.setdefault("pending_launch", None)
    st.setdefault("retry_token_unsupported", False)
    st.setdefault("auth_fail_streak", 0)
    fd_stats = st.get("fd_stats")
    base = default_fd_stats()
    _allowed = {"attempts", "out_of_capacity", "throttled", "errors", "successes", "last_status", "last_attempt_at"}
    if isinstance(fd_stats, dict):
        for key, val in fd_stats.items():
            if key in base and isinstance(val, dict):
                filtered = {k: v for k, v in val.items() if k in _allowed}
                base[key].update(filtered)
    st["fd_stats"] = base
    return st


def save_state(state, path=STATE):
    """单进程持锁运行，内存态即权威，直接整体原子写出。"""
    atomic_write_json(path, state, make_backup=True)
    return state


# =====================================================================
# 2. API 记账 / 分页 / FD 统计
# =====================================================================
def record_api_call(state, category, count=1):
    state["total_api_calls"] = int(state.get("total_api_calls", 0)) + count
    breakdown = state.get("api_breakdown") or {}
    breakdown[category] = int(breakdown.get(category, 0)) + count
    state["api_breakdown"] = breakdown


def paged(state, category, list_fn, **kwargs):
    """手工分页，每个 HTTP 请求各记一次；全部以关键字参数调用。"""
    items = []
    page = None
    seen_pages = set()
    while True:
        if page is not None and page in seen_pages:
            log(f"WARNING: paged {category} {list_fn.__name__} duplicate page {page!r}; breaking loop")
            break
        if page is not None:
            seen_pages.add(page)
        record_api_call(state, category, 1)
        kw = dict(kwargs)
        if page:
            kw["page"] = page
        resp = list_fn(**kw)
        if resp.data is None:
            log(f"WARNING: paged {category} {list_fn.__name__} returned None data; breaking pagination")
            break
        items.extend(resp.data)
        nxt = getattr(resp, "next_page", None)
        if not nxt:
            break
        if nxt in seen_pages:
            log(f"WARNING: paged {category} {list_fn.__name__} next_page reappeared {nxt!r}; breaking loop")
            break
        page = nxt
    return items


def fd_key(fd):
    return fd if fd in FAULT_DOMAINS else "ANY"


def update_fd_stat(state, fd, outcome):
    stats = state.setdefault("fd_stats", default_fd_stats())
    entry = stats.setdefault(fd_key(fd), {
        "attempts": 0, "out_of_capacity": 0, "throttled": 0,
        "errors": 0, "successes": 0, "last_status": "none",
        "last_attempt_at": None,
    })
    entry["attempts"] = int(entry.get("attempts", 0)) + 1
    entry["last_status"] = outcome
    entry["last_attempt_at"] = now_iso()
    if outcome in ("out_of_capacity", "throttled", "errors", "successes"):
        entry[outcome] = int(entry.get(outcome, 0)) + 1


def select_fault_domain(state, attempts):
    """纯轮换，四档（FD-1/2/3 + 不指定）。

    刻意不做任何基于历史的加权：FD 级容量稀缺是否存在尚无数据支撑，
    而任何"排除表现差的 FD"的写法都会因该 FD 不再被尝试而自我固化。
    等 fd_stats 攒够 500 次样本再决定是否加权或整体删除 FD 轮换。
    """
    return FD_POOL[(attempts - 1) % len(FD_POOL)]


# =====================================================================
# 3. 节奏控制（自适应间隔 + 连击衰减）
# =====================================================================
def note_outcome(state, kind):
    """kind ∈ {'ooc','429','err','ok'}；维护定长滚动窗口。"""
    window = state.get("outcomes")
    if not isinstance(window, list):
        window = []
    window.append(kind)
    state["outcomes"] = window[-WINDOW:]
    if kind in ("ooc", "429"):
        state["adapt_tick"] = int(state.get("adapt_tick", 0)) + 1


def capacity_window(state):
    """只取容量路径应答（ooc/429）：错误与落地跟限流无关，不该稀释 429 率。"""
    w = [k for k in (state.get("outcomes") or []) if k in ("ooc", "429")]
    return w[-RATE_WINDOW:]


def throttle_rate(state):
    window = capacity_window(state)
    if len(window) < RATE_MIN_SAMPLES:
        return None
    return window.count("429") / float(len(window))


def adapt_interval(state):
    """分批判决：每 ADAPT_EVERY 个容量应答才调一次，看最近 RATE_WINDOW 个。

    v2.5 逐次乘 1.3/0.92，死区 [3%,15%] 罩住了真实 429 率：一簇 429 把间隔
    推上去，之后要 50 个窗口里不超过 1 个 429 才回落，实际很难。分批判决 +
    宽区间让间隔只跟持续的限流信号走，不跟单簇噪声走；稳态落在 429≈15%
    或地板上。
    """
    interval = float(state.get("interval", INTERVAL_START))
    interval = min(INTERVAL_MAX, max(INTERVAL_MIN, interval))
    rate = throttle_rate(state)
    if rate is not None:
        state["throttle_rate_w"] = round(rate, 3)
        if int(state.get("adapt_tick", 0)) >= ADAPT_EVERY:
            state["adapt_tick"] = 0
            if rate <= RATE_LO:
                interval = max(INTERVAL_MIN, interval * STEP_DOWN)
            elif rate >= RATE_HI:
                interval = min(INTERVAL_MAX, interval * STEP_UP)
    state["interval"] = round(interval, 1)
    return state["interval"]


def jittered(seconds):
    return max(5.0, float(seconds) * (1.0 + random.uniform(-JITTER_FRAC,
                                                           JITTER_FRAC)))


def since_last_launch(state):
    """距上一次发射（请求发出时刻）过了多少秒；没有记录返回 None。"""
    last = state.get("last_launch_ts")
    if not last:
        return None
    try:
        el = _clock() - float(last)
    except (TypeError, ValueError):
        return None
    return el if el >= 0 else None


def next_wait(state):
    """一个完整节奏间隔（不扣已过时间）：用于「只等不发」的分支。"""
    return adapt_interval(state) + random.uniform(0.0, PACE_SPREAD)


def pace_wait(state, base=None):
    """发射之后到下一发还要等多久：按上一次【发射时刻】排程。

    限流器数的是请求到达的间隔，所以要保证的是 发射→发射 ≥ interval，而不
    是 应答→发射；应答耗时（中位 2s，偶尔上百秒）从等待里扣掉。抖动只加不
    减——往下抖 1 秒就可能掉进 90s 窗口。
    """
    gap = (adapt_interval(state) if base is None else float(base))
    gap += random.uniform(0.0, PACE_SPREAD)
    el = since_last_launch(state)
    if el is None:
        return gap
    return max(1.0, gap - el)


def throttle_wait(state, err):
    """429 的等待：首次 = 一个正常间隔，连续才翻倍，封顶 THROTTLE_CAP。

    429 是被拒、不是被查过容量；它不占用任何容量机会。数据里 429 占比不随
    节奏变化，罚站只会把探测时间白白让出去。Retry-After 若有，始终为下限。
    """
    streak = max(1, int(state.get("throttle_streak", 1)))
    wait = pace_wait(state, min(float(THROTTLE_CAP),
                                adapt_interval(state) * (2 ** (streak - 1))))
    ra = retry_after_seconds(err)
    if ra:
        wait = max(wait, float(ra) + random.uniform(0, 5))
    return wait


def decay_throttle_streak(state):
    streak = int(state.get("throttle_streak", 0))
    last = state.get("last_throttle_at")
    if streak <= 0 or not last:
        return
    try:
        age = (now() - datetime.fromisoformat(last)).total_seconds()
    except Exception:
        state["last_throttle_at"] = None
        return
    if age > THROTTLE_DECAY_AFTER:
        steps = int(age // THROTTLE_DECAY_AFTER)
        new_streak = max(0, streak - steps)
        if new_streak != streak:
            log(f"throttle streak decayed {streak} -> {new_streak} "
                f"({age / 60:.0f} min since last 429)")
        state["throttle_streak"] = new_streak
        state["last_throttle_at"] = now_iso() if new_streak else None


# =====================================================================
# 4. 额度计算（纯函数，自检直接覆盖）
# =====================================================================
def fit_target(used_ocpu, used_mem, target=None):
    """返回本轮可发射的 (ocpus, mem)，只缩不放；放不下返回 None。

    最小粒度 1c/1G，向下取整（math.floor），保持 float 比较避免截断误差。
    """
    import math
    want_ocpu, want_mem = target or TARGETS[0]
    ocpus = min(float(want_ocpu), FREE_OCPU_CAP - float(used_ocpu))
    mem = min(float(want_mem), FREE_MEM_CAP - float(used_mem))
    if ocpus < MIN_OCPU or mem < MIN_MEM:
        return None
    return int(math.floor(ocpus)), int(math.floor(mem))


def fit_boot(used_storage, want=BOOT_GB):
    """返回本轮可用的引导卷大小；低于 47 GB 下限返回 None。

    最小粒度 1G，向下取整（math.floor），保持 float 比较。
    """
    import math
    boot = min(float(want), STORAGE_CAP_GB - float(used_storage))
    if boot < MIN_BOOT_GB:
        return None
    return int(math.floor(boot))


# =====================================================================
# 5. 基础设施准备与用量检查
# =====================================================================
def _proc_cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read().replace(b"\0", b" ").strip()
        return raw.decode("utf-8", "replace") or "?"
    except OSError:
        return "?"


def _proc_ppid(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except Exception:
        return None


def launcher_identity():
    """谁拉起了这个进程。v2.5 窗口里每天约 13 次重复启动，来源不明。"""
    ppid = os.getppid()
    bits = [f"pid={os.getpid()}", f"uid={os.getuid()}",
            f"home={os.environ.get('HOME', '?')}",
            f"parent={ppid}:{_proc_cmdline(ppid)[:100]}"]
    gp = _proc_ppid(ppid)
    if gp:
        bits.append(f"grandparent={gp}:{_proc_cmdline(gp)[:100]}")
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as f:
            units = [p for p in f.read().replace("\n", "/").split("/")
                     if p.endswith((".service", ".scope", ".timer"))]
        if units:
            bits.append(f"unit={units[-1]}")
    except OSError:
        pass
    if os.environ.get("INVOCATION_ID"):
        bits.append("systemd=yes")
    return " ".join(bits)


def acquire_single_instance_lock():
    global _LOCK_FD
    os.makedirs(BASE, exist_ok=True)
    # "a+" 而不是 "w"：v2.5 的重复实例一 open 就把持锁者写进去的 pid 清空了
    lock_fd = open(LOCK_FILE, "a+", encoding="utf-8")
    try:
        # P1-3: 防止锁 fd 继承到子进程
        fcntl.fcntl(lock_fd.fileno(), fcntl.F_SETFD, fcntl.FD_CLOEXEC)
    except Exception:
        pass
    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        try:
            lock_fd.seek(0)
            holder = lock_fd.read().strip() or "?"
        except Exception:
            holder = "?"
        lock_fd.close()
        # 保留 v2.5 的关键短语，数据包里按它计数的 grep 不必改
        log(f"FATAL: another grab.py already holds grab.lock (pid {holder}); "
            f"duplicate start exits without touching anything. "
            f"launcher: {launcher_identity()}")
        sys.exit(0)
    lock_fd.seek(0)
    lock_fd.truncate()
    lock_fd.write(f"{os.getpid()}\n")
    lock_fd.flush()
    _LOCK_FD = lock_fd
    return lock_fd


def ensure_ssh_key():
    priv = os.path.join(BASE, "engine_ssh")
    pub = priv + ".pub"
    if not os.path.exists(pub):
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", priv,
             "-C", "muse-engine"],
            check=True, capture_output=True,
        )
        os.chmod(priv, 0o600)
    with open(pub, encoding="utf-8") as f:
        return f.read().strip()


def ensure_network(vcn_client, compartment, state):
    """返回子网 OCID；首次创建 muse-net VCN 栈，之后按名称复用。"""
    vcns = paged(state, "preflight", vcn_client.list_vcns,
                 compartment_id=compartment, display_name="muse-net")
    if vcns:
        vcn = vcns[0]
    else:
        record_api_call(state, "preflight", 1)
        vcn = vcn_client.create_vcn(CreateVcnDetails(
            compartment_id=compartment, cidr_block="10.0.0.0/16",
            display_name="muse-net", dns_label="musenet")).data
        log(f"created VCN {vcn.id}")

        igws = paged(state, "preflight", vcn_client.list_internet_gateways,
                     compartment_id=compartment, vcn_id=vcn.id)
        if not igws:
            record_api_call(state, "preflight", 1)
            igw = vcn_client.create_internet_gateway(
                CreateInternetGatewayDetails(
                    compartment_id=compartment, vcn_id=vcn.id,
                    is_enabled=True, display_name="muse-igw")).data
            log(f"created IGW {igw.id}")
        else:
            igw = igws[0]

        record_api_call(state, "preflight", 1)
        rt = vcn_client.get_route_table(vcn.default_route_table_id).data
        rules = list(rt.route_rules or [])
        # P1-2: 去重 destination+network_entity_id
        has_route = any(
            getattr(r, "destination", None) == "0.0.0.0/0" and getattr(r, "network_entity_id", None) == igw.id
            for r in rules
        )
        if not has_route:
            rules.append(RouteRule(destination="0.0.0.0/0",
                                   destination_type="CIDR_BLOCK",
                                   network_entity_id=igw.id))
            record_api_call(state, "preflight", 1)
            vcn_client.update_route_table(
                vcn.default_route_table_id,
                UpdateRouteTableDetails(route_rules=rules))
            log("route table updated (IGW route)")
        else:
            log("route rule 0.0.0.0/0 already exists; skipping update")

        record_api_call(state, "preflight", 1)
        sl = vcn_client.get_security_list(vcn.default_security_list_id).data
        ingress = list(sl.ingress_security_rules or [])
        # P1-2: 去重 protocol+source+port
        def _has_ssh_rule(r):
            if getattr(r, "protocol", None) != "6":
                return False
            if getattr(r, "source", None) != "0.0.0.0/0":
                return False
            tcp = getattr(r, "tcp_options", None)
            if tcp is None:
                return False
            pr = getattr(tcp, "destination_port_range", None)
            if pr is None:
                return False
            return getattr(pr, "min", None) == 22 and getattr(pr, "max", None) == 22
        has_ssh = any(_has_ssh_rule(r) for r in ingress)
        if not has_ssh:
            ingress.append(IngressSecurityRule(
                protocol="6", source="0.0.0.0/0", is_stateless=False,
                tcp_options=TcpOptions(
                    destination_port_range=PortRange(min=22, max=22))))
            record_api_call(state, "preflight", 1)
            vcn_client.update_security_list(
                vcn.default_security_list_id,
                UpdateSecurityListDetails(
                    egress_security_rules=list(sl.egress_security_rules or []),
                    ingress_security_rules=ingress))
            log("security list updated (ssh ingress)")
        else:
            log("ssh ingress rule already exists; skipping update")

    subnets = paged(state, "preflight", vcn_client.list_subnets,
                    compartment_id=compartment, vcn_id=vcn.id,
                    display_name="muse-public")
    if subnets:
        return subnets[0].id

    record_api_call(state, "preflight", 1)
    subnet = vcn_client.create_subnet(CreateSubnetDetails(
        compartment_id=compartment, vcn_id=vcn.id, cidr_block="10.0.1.0/24",
        display_name="muse-public", dns_label="public",
        route_table_id=vcn.default_route_table_id,
        security_list_ids=[vcn.default_security_list_id],
        dhcp_options_id=vcn.default_dhcp_options_id,
        prohibit_public_ip_on_vnic=False)).data
    log(f"created subnet {subnet.id}")
    return subnet.id


def list_ads(config, compartment, state):
    """列出本区全部 AD（存储额度跨 AD 共用，需逐 AD 统计引导卷）。"""
    try:
        identity = oci.identity.IdentityClient(config)
        record_api_call(state, "preflight", 1)
        ads = identity.list_availability_domains(
            compartment_id=compartment).data
        return [a.name for a in ads] or [AD]
    except Exception as e:
        log(f"list_availability_domains failed: {type(e).__name__}: "
            f"{str(e)[:100]}; falling back to {AD}")
        return [AD]


def preflight(compute, vcn_client, config, compartment, state):
    """返回 (subnet_id, image_id, ads)；命中磁盘缓存时零 API 调用。"""
    cache = safe_load_json(CACHE, default={})
    if cache.get("subnet_id") and cache.get("image_id") and cache.get("ads"):
        log(f"preflight from cache: subnet={cache['subnet_id'][:40]}... "
            f"image={cache.get('image_name', 'unknown')} "
            f"ads={len(cache['ads'])}")
        return cache["subnet_id"], cache["image_id"], cache["ads"]

    subnet_id = ensure_network(vcn_client, compartment, state)
    images = paged(state, "preflight", compute.list_images,
                   compartment_id=compartment, operating_system="Oracle Linux",
                   shape=SHAPE, sort_by="DISPLAYNAME", sort_order="DESC")
    image_id, image_name = images[0].id, images[0].display_name
    ads = list_ads(config, compartment, state)
    atomic_write_json(CACHE, {
        "subnet_id": subnet_id, "image_id": image_id,
        "image_name": image_name, "ads": ads, "cached_at": now_iso(),
    }, make_backup=True)
    log(f"preflight ok (cached): subnet={subnet_id} image={image_name} "
        f"ads={ads}")
    return subnet_id, image_id, ads


def invalidate_cache():
    for p in (CACHE, CACHE + ".bak"):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
    log("preflight cache invalidated")


def a1_usage(compute, compartment, state):
    instances = paged(state, "usage", compute.list_instances,
                      compartment_id=compartment)
    total_ocpu, total_mem, live = 0.0, 0.0, []
    for inst in instances:
        if inst.shape == SHAPE and inst.lifecycle_state not in (
                "TERMINATED", "TERMINATING"):
            cfg = inst.shape_config
            total_ocpu += float((cfg.ocpus if cfg else 0) or 0)
            total_mem += float((cfg.memory_in_gbs if cfg else 0) or 0)
            live.append(inst)
    return total_ocpu, total_mem, live


def storage_used(bs_client, compartment, ads, state):
    """引导卷 + 块卷求和（含已脱离实例的孤儿卷，它们照样占额度）。

    刻意不缓存。v2.3 曾加过 5 分钟缓存，结果落地一台之后的那次核查命中
    落地之前的旧值，把 known_used_storage 从正确的 160GB 覆盖回 110GB，
    第二台据此放行 → 210GB 越过 200GB 免费额度出账。缓存省下的是每 25
    分钟 2 个分页请求，换来的是唯一一条会产生账单的护栏被打穿，不划算。
    """
    total = 0.0
    for ad in ads:
        for vol in paged(state, "usage", bs_client.list_boot_volumes,
                         compartment_id=compartment, availability_domain=ad):
            if vol.lifecycle_state not in ("TERMINATED", "TERMINATING"):
                total += float(vol.size_in_gbs or 0)
        for vol in paged(state, "usage", bs_client.list_volumes,
                         compartment_id=compartment, availability_domain=ad):
            if vol.lifecycle_state not in ("TERMINATED", "TERMINATING"):
                total += float(vol.size_in_gbs or 0)
    return total


def unlisted_landed(st, live):
    """本进程亲手落地、但远程列表还看不到的实例，按落地规格补计。

    v2.6 落地后几秒就再核一次用量（为了立即发第二台），ListInstances 可能还
    没反映刚建的实例。不补计，就会以为还空着、再发一台——第三台越过免费额度。
    已在列表里出现的条目直接移除（远程会正常计入）；超过 LANDED_TTL 仍未出现
    的视为没建成，也移除。
    """
    ids = {getattr(i, "id", None) for i in live}
    keep, xo, xm, xg, xn = [], 0.0, 0.0, 0.0, 0
    for r in st.get("landed_recent") or []:
        if not isinstance(r, dict) or not r.get("id") or r["id"] in ids:
            continue
        if pending_age_seconds(r) > LANDED_TTL:
            log(f"WARNING: landed instance {r['id']} still not listed after "
                f"{LANDED_TTL / 60:.0f}min; no longer counting it")
            continue
        keep.append(r)
        xo += float(r.get("ocpus", 0))
        xm += float(r.get("mem", 0))
        xg += float(r.get("boot", 0))
        xn += 1
    st["landed_recent"] = keep
    if xn:
        log(f"usage listing lags: counting {xn} just-landed instance(s) it "
            f"does not show yet (+{xo:.0f}c/{xm:.0f}G/{xg:.0f}GB)")
    return xo, xm, xg, xn


def apply_storage_floor(st, gb):
    """落地那一刻的已知存储用量作下限，直到列表追上或 LANDED_TTL 到期。

    ListBootVolumes 可能比 ListInstances 更晚看到新引导卷——不设下限，就是
    v2.3「落地前旧值覆盖落地后真值」那条出账路径换了个入口。
    """
    floor = st.get("storage_floor")
    if not isinstance(floor, dict):
        return gb
    fgb = float(floor.get("gb", 0.0))
    if gb >= fgb or pending_age_seconds(floor) > LANDED_TTL:
        st["storage_floor"] = None
        return gb
    log(f"storage listing shows {gb:.0f}GB, below the {fgb:.0f}GB known "
        f"right after the last landing; holding {fgb:.0f}GB")
    return fgb


def usage_is_transient(st):
    """当前用量里是否含有「列表还没追上」的补计成分（自带 TTL：存储列表若
    一直读失败、下限没机会被撤销，也只拦 LANDED_TTL，不会无限期地等）。"""
    floor = st.get("storage_floor")
    floor_live = (isinstance(floor, dict)
                  and pending_age_seconds(floor) <= LANDED_TTL)
    return bool(st.get("unlisted_landed")) or floor_live


def resolve_effective_usage(compute, bs_client, compartment, ads, st,
                            do_remote):
    """返回 (ocpu, mem, storage, live)。远程失败时沿用已知用量，绝不归零。

    返回值用于「能不能再发」的护栏，含刚落地实例的补计与存储下限；远程列表
    本身看到的量另存 remote_used_*，满额收尾只认它（见主循环）。
    """
    st["usage_fresh"] = False
    if do_remote:
        got_compute = False
        live = []
        xg = 0.0
        try:
            r_ocpu, r_mem, live = a1_usage(compute, compartment, st)
            st["remote_used_ocpu"], st["remote_used_mem"] = r_ocpu, r_mem
            xo, xm, xg, xn = unlisted_landed(st, live)
            st["unlisted_landed"] = xn
            st["known_used_ocpu"] = r_ocpu + xo
            st["known_used_mem"] = r_mem + xm
            st["known_live_count"] = len(live) + xn
            st["usage_fail_streak"] = 0
            got_compute = True
        except Exception as e:
            st["usage_fail_streak"] = int(st.get("usage_fail_streak", 0)) + 1
            log(f"usage check failed ({st['usage_fail_streak']}x): "
                f"{type(e).__name__}: {str(e)[:120]}; keeping known "
                f"{st.get('known_used_ocpu', 0.0)}c/"
                f"{st.get('known_used_mem', 0.0)}G")
        if bs_client is not None:
            try:
                gb = storage_used(bs_client, compartment, ads, st) + xg
                st["known_used_storage"] = apply_storage_floor(st, gb)
            except Exception as e:
                log(f"storage check failed: {type(e).__name__}: "
                    f"{str(e)[:120]}; keeping known "
                    f"{st.get('known_used_storage', 0.0)}GB")
        if got_compute:
            st["usage_fresh"] = True
            return (float(st["known_used_ocpu"]), float(st["known_used_mem"]),
                    float(st.get("known_used_storage", 0.0)), live)
    return (float(st.get("known_used_ocpu", 0.0)),
            float(st.get("known_used_mem", 0.0)),
            float(st.get("known_used_storage", 0.0)), [])


def pending_age_seconds(pending, ref=None):
    """未决发射的年龄，按【首次】发射时刻计。"""
    at = (pending or {}).get("at")
    if not at:
        return 0.0
    try:
        return ((ref or now()) - datetime.fromisoformat(at)).total_seconds()
    except Exception:
        return 0.0


def pending_drop_reason(pending, used_ocpu, used_mem, ref=None):
    """该丢弃未决令牌的原因；None = 应当原样重放。"""
    tries = int(pending.get("attempts", 1))
    age = pending_age_seconds(pending, ref)
    if tries >= PENDING_MAX_TRIES:
        return f"already sent {tries}x with no definite answer"
    if age > PENDING_MAX_AGE:
        return f"age {age / 60:.1f}min over the {PENDING_MAX_AGE / 60:.0f}min limit"
    if fit_target(used_ocpu, used_mem,
                  (pending["ocpus"], pending["mem"])) is None:
        return "it no longer fits the remaining capacity (it must have landed)"
    return None


def next_display_name(used_ocpu, live, extra=0):
    """确定性机器名。绝不含随机后缀：重放必须逐字复用同一请求体，
    否则重试令牌失去意义（v2.3 的 uuid 后缀就是这么把幂等保护废掉的）。
    extra = 列表还看不到的刚落地实例数，免得第二台也叫 muse-engine。"""
    n = len(live) + int(extra) if (live or extra) else int(float(used_ocpu or 0))
    idx = n + 1
    return "muse-engine" if idx <= 1 else f"muse-engine-{idx}"


def is_auth_error(err, code, low):
    """仅精确匹配鉴权码/状态。注意 NotAuthorizedOrNotFound 走的是资源缺失
    路径（预检缓存失效），按子串匹配会被误判成鉴权失败并最终 park。"""
    if "notfound" in code:
        return False
    return (getattr(err, "status", None) in (401, 403)
            or code in ("notauthenticated", "notauthorized",
                        "authorizationfailed"))


def do_launch(compute, details, token, st):
    """带幂等令牌发射；旧版 SDK 不认该参数时降级重发并明确告警。

    TypeError 是客户端签名问题，请求根本没发出去，不能当成「结果未知」
    去无限重放——那会让抢容静默停摆。
    """
    if st.get("retry_token_unsupported"):
        return compute.launch_instance(details)
    try:
        return compute.launch_instance(details, opc_retry_token=token)
    except TypeError as e:
        st["retry_token_unsupported"] = True
        log(f"WARNING: SDK rejected opc_retry_token ({str(e)[:90]}); "
            f"falling back to launches without it — duplicate protection on "
            f"transport errors is LOST; upgrade the oci SDK to restore it")
        return compute.launch_instance(details)


def retry_after_seconds(err):
    headers = getattr(err, "headers", None) or {}
    try:
        for k, v in headers.items():
            if k.lower() in ("retry-after", "opc-retry-after"):
                # P1-6: 容错 float 字符串并上限 3600s
                ra = int(float(str(v).strip()))
                if ra < 0:
                    ra = 0
                return min(ra, 3600)
    except Exception:
        pass
    return None


# =====================================================================
# 6. 成功记录与终态
# =====================================================================
_KEEP_FIRST = ("attempt", "api_calls_at_land", "at")


def upsert_success_entry(entry):
    """按 instance_id 合并写。新值为 None 的字段不覆盖旧值（v2.5 满额收尾时
    会用 public_ip=None 盖掉第一台早已拿到的 IP）；落地时刻类字段保留首值。"""
    doc = safe_load_json(SUCCESS, default={})
    instances = doc.get("instances") if isinstance(doc, dict) else None
    if not isinstance(instances, list):
        instances = ([doc] if isinstance(doc, dict)
                     and doc.get("instance_id") else [])
    merged = None
    for idx, item in enumerate(instances):
        if isinstance(item, dict) and item.get("instance_id") == \
                entry["instance_id"]:
            merged = dict(item)
            for k, v in entry.items():
                if k in _KEEP_FIRST and merged.get(k) is not None:
                    continue
                if v is not None or k not in merged:
                    merged[k] = v
            instances[idx] = merged
            break
    if merged is None:
        merged = dict(entry)
        instances.append(merged)
    atomic_write_json(SUCCESS, {"instances": instances, "latest": merged},
                      make_backup=True)
    return merged


def success_entry(iid):
    doc = safe_load_json(SUCCESS, default={})
    for item in (doc.get("instances") or []) if isinstance(doc, dict) else []:
        if isinstance(item, dict) and item.get("instance_id") == iid:
            return item
    return None


def record_success(inst, state, ocpus, mem, tag="RECORDED"):
    """阶段 1：立即原子落盘 instance_id。RUNNING 与公网 IP 由 followups 在
    等待时间里补齐（v2.5 在这里阻塞轮询最长 5 分钟，第二台只能干等）。"""
    attempts = state.get("total_attempts", 0)
    lc_state = getattr(inst, "lifecycle_state", "PROVISIONING")
    entry = {
        "instance_id": inst.id,
        "display_name": getattr(inst, "display_name", None),
        "ocpus": ocpus,
        "memory_gbs": mem,
        "fault_domain": getattr(inst, "fault_domain", None),
        "state": lc_state,
        "public_ip": None,
        "attempt": attempts,
        "api_calls_at_land": state.get("total_api_calls", 0),
        "at": now_iso(),
    }
    upsert_success_entry(entry)
    save_state(state)
    log(f"{tag} instance {inst.id} ({ocpus}c/{mem}G, {lc_state}, "
        f"fd={entry['fault_domain']}) attempt={attempts}")


def add_followup(st, iid, compartment_id):
    entry = success_entry(iid) or {}
    if entry.get("public_ip") and entry.get("state") == "RUNNING":
        return
    fu = [f for f in (st.get("followups") or []) if isinstance(f, dict)]
    if not any(f.get("id") == iid for f in fu):
        fu.append({"id": iid, "compartment": compartment_id, "tries": 0})
    st["followups"] = fu


def service_followups(compute, vcn_client, st):
    """每台待跟进实例查一次：RUNNING 且拿到公网 IP 即完成。返回是否全部完成。"""
    remaining = []
    for item in st.get("followups") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        iid = item["id"]
        item["tries"] = int(item.get("tries", 0)) + 1
        done = item["tries"] >= FOLLOWUP_MAX_TRIES
        try:
            record_api_call(st, "followup", 1)
            lc = compute.get_instance(iid).data.lifecycle_state
            if lc == "RUNNING":
                ip = None
                # list_vnic_attachments 属于 ComputeClient（v2.5 误挂在 VCN
                # 客户端上：真实 SDK 里会抛 AttributeError 被吞掉，公网 IP
                # 永远拿不到；mock 把方法也放错了地方，所以测不出来）
                attachments = paged(st, "followup",
                                    compute.list_vnic_attachments,
                                    compartment_id=item.get("compartment"),
                                    instance_id=iid)
                if attachments:
                    record_api_call(st, "followup", 1)
                    ip = vcn_client.get_vnic(attachments[0].vnic_id).data.public_ip
                upsert_success_entry({"instance_id": iid, "state": lc,
                                      "public_ip": ip,
                                      "updated_at": now_iso()})
                if ip or done:
                    log(f"SUCCESS instance={iid} RUNNING public_ip={ip}")
                    done = True
            elif lc in ("TERMINATED", "TERMINATING", "FAILED"):
                upsert_success_entry({"instance_id": iid, "state": lc,
                                      "updated_at": now_iso()})
                log(f"WARNING: landed instance {iid} is {lc}; dropping it "
                    f"from the just-landed tally and re-checking usage")
                st["landed_recent"] = [r for r in st.get("landed_recent") or []
                                       if isinstance(r, dict)
                                       and r.get("id") != iid]
                st["force_usage_next"] = True
                done = True
            else:
                upsert_success_entry({"instance_id": iid, "state": lc,
                                      "updated_at": now_iso()})
        except Exception as e:
            log(f"follow-up {iid} try {item['tries']}: "
                f"{type(e).__name__}: {str(e)[:100]}")
        if not done:
            remaining.append(item)
    st["followups"] = remaining
    return not remaining


def finish_followups(compute, vcn_client, st, budget_s):
    """收尾前最多再花 budget_s 秒把公网 IP 补齐，然后无论如何返回。"""
    deadline = _clock() + budget_s
    while st.get("followups") and _clock() < deadline:
        if service_followups(compute, vcn_client, st):
            break
        save_state(st)
        time.sleep(15)
    save_state(st)


def nap(st, wait, compute=None, vcn_client=None):
    """主循环的每一次等待都走这里。

    先记下「下一次本该发射的时刻」——进程若在此期间被杀，下次启动就能算出
    这次重启实际丢掉了多少探测时间；再利用等待时间跟进已落地实例；最后睡满
    剩余时长。
    """
    t0 = _clock()
    st["next_due_ts"] = round(t0 + float(wait), 1)
    save_state(st)
    if st.get("followups") and compute is not None:
        try:
            service_followups(compute, vcn_client, st)
            save_state(st)
        except Exception as e:
            log(f"follow-up round failed: {type(e).__name__}: {str(e)[:100]}")
    rest = float(wait) - (_clock() - t0)
    if rest > 0:
        time.sleep(rest)


def append_metrics(st):
    try:
        line = {
            "ts": now_iso(),
            "attempts": st.get("total_attempts"),
            "api_calls": st.get("total_api_calls"),
            "api_breakdown": st.get("api_breakdown"),
            "interval": st.get("interval"),
            "throttle_rate_w": st.get("throttle_rate_w"),
            "throttle_streak": st.get("throttle_streak"),
            "used_ocpu": st.get("known_used_ocpu"),
            "used_mem": st.get("known_used_mem"),
            "used_storage": st.get("known_used_storage"),
            "fd_stats": st.get("fd_stats"),
        }
        with open(METRICS, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        # P1-4: metrics 同理轮转
        try:
            if os.path.getsize(METRICS) > 20 * 1024 * 1024:
                bak = METRICS + ".1"
                try:
                    if os.path.exists(bak):
                        os.remove(bak)
                except OSError:
                    pass
                try:
                    os.rename(METRICS, bak)
                except OSError:
                    pass
        except OSError:
            pass
    except Exception:
        pass


class Terminal(BaseException):
    """终态信号。继承 BaseException，确保不会被发射路径的 except Exception 吞掉。"""

    def __init__(self, status, reason):
        super().__init__(f"{status}: {reason}")
        self.status, self.reason = status, reason


def park(st, status, reason):
    """落状态 + 写哨兵，然后抛 Terminal 交由 main 统一挂起。"""
    st["status"] = status
    st["ended_at"] = now_iso()
    st["ended_reason"] = reason
    save_state(st)
    append_metrics(st)
    atomic_write_json(DONE, {"status": status, "reason": reason,
                             "at": now_iso()}, make_backup=False)
    log(f"TERMINAL [{status}] {reason}")
    raise Terminal(status, reason)


def park_forever():
    """终态后常驻挂起，避免 systemd Restart=always 造成无效重启风暴。"""
    if "--no-park" in sys.argv:
        sys.exit(0)
    log(f"parking; delete {os.path.basename(DONE)} or run with --force "
        f"to resume")
    try:
        signal.pause()
    except (AttributeError, KeyboardInterrupt):
        sys.exit(0)


# =====================================================================
# 7. 上线验收自检（零 OCI 调用）
# =====================================================================
def sdk_method_gaps():
    """静态核对：源码里 compute./vcn_client./bs_client./identity. 调用的每个方法，
    都必须真实存在于 oci SDK 的对应客户端类上。mock 测不出「方法挂错客户端」
    ——mock 会把错误照抄一遍——只有拿真实 SDK 的类来对才行。"""
    try:
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            src = f.read()
    except OSError:
        return ["<cannot read own source>"]
    real = {"compute": oci.core.ComputeClient,
            "vcn_client": oci.core.VirtualNetworkClient,
            "bs_client": oci.core.BlockstorageClient,
            "identity": oci.identity.IdentityClient}
    gaps = []
    for var, cls in real.items():
        for m in sorted(set(re.findall(r"\b%s\.([a-z_]+)\b" % var, src))):
            if not hasattr(cls, m):
                gaps.append(f"{var}.{m}")
    return gaps


def run_selftest():
    print(f"=== OCI Grabber v{VERSION} 上线验收自检 ===")
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  {detail}" if detail else ""))

    with tempfile.TemporaryDirectory() as tmpdir:
        # 连日志一起重定向：log() 读的是模块级 LOG，不改就会往真实的
        # ~/workspace/oracle/ 里写，测试绝不该碰生产目录。
        _mock_redirect(tmpdir)
        path = os.path.join(tmpdir, "grab_state.json")

        st = load_state(path)
        st["total_attempts"] = 1
        save_state(st, path)
        st["total_attempts"] = 2
        save_state(st, path)
        check("CHK-1 状态文件原子写与 .bak 自动生成",
              os.path.exists(path) and os.path.exists(path + ".bak"))

        with open(path, "w", encoding="utf-8") as f:
            f.write("{corrupted_json")
        recovered = load_state(path)
        check("CHK-2 损坏状态文件从 .bak 自动无损恢复",
              recovered.get("total_attempts") == 1)

        st = load_state(path)
        st["total_attempts"] = 10
        record_api_call(st, "usage", 3)      # 分页 3 次 = 3 次请求
        record_api_call(st, "launch", 1)
        save_state(st, path)
        st = load_state(path)
        check("CHK-3 attempts 与 api_calls 双轨记账（分页按实际请求计）",
              st["total_attempts"] == 10 and st["total_api_calls"] == 4
              and st["api_breakdown"]["usage"] == 3)

        picks = [select_fault_domain(st, i) for i in range(1, 13)]
        check("CHK-4 故障域默认只发「不指定」（由 OCI 分配最佳 FD）",
              set(picks) == {None})

        # 改回四档轮换时，v2.1 那个「出过 errors 的 FD 被永久拉黑」不得复活
        g = globals()
        saved_pool = g["FD_POOL"]
        g["FD_POOL"] = FAULT_DOMAINS + [None]
        try:
            picks = [select_fault_domain(st, i) for i in range(1, 13)]
            update_fd_stat(st, "FAULT-DOMAIN-1", "errors")
            update_fd_stat(st, None, "out_of_capacity")
            later = [select_fault_domain(st, i) for i in range(13, 23)]
            check("CHK-5 改回四档轮换时仍纯轮换、不拉黑出过错的 FD",
                  set(picks) == set(FAULT_DOMAINS + [None])
                  and "FAULT-DOMAIN-1" in later
                  and st["fd_stats"]["ANY"]["out_of_capacity"] == 1)
        finally:
            g["FD_POOL"] = saved_pool

        st["known_used_ocpu"], st["known_used_mem"] = 1.0, 6.0
        st["known_used_storage"] = 50.0

        class BrokenCompute:
            def list_instances(self, **kwargs):
                raise RuntimeError("simulated network error")

        u_ocpu, u_mem, u_sto, _ = resolve_effective_usage(
            BrokenCompute(), None, "ocid1.tenancy.test", [AD], st,
            do_remote=True)
        check("CHK-6 用量查询失败沿用已知配额（防归零超额）",
              (u_ocpu, u_mem, u_sto) == (1.0, 6.0, 50.0)
              and st["usage_fail_streak"] == 1
              and st["usage_fresh"] is False)

        check("CHK-7 OCPU/内存护栏只缩不放，余量不足即停",
              fit_target(0.0, 0.0) == (1, 6)
              and fit_target(1.0, 6.0) == (1, 6)
              and fit_target(1.5, 9.0) is None
              and fit_target(2.0, 12.0) is None)

        check("CHK-8 存储护栏：200GB 总额含引导卷，默认 50GB",
              fit_boot(0.0) == 50 and fit_boot(94.0) == 50
              and fit_boot(150.0) == 50)
        check("CHK-8b 余量不足时缩引导卷，低于 47GB 下限则拒绝发射",
              fit_boot(152.0) == 48 and fit_boot(160.0) is None
              and fit_boot(200.0) is None)

        def adapt_case(outcomes, interval, tick):
            s2 = {"outcomes": list(outcomes), "interval": interval,
                  "adapt_tick": tick}
            return adapt_interval(s2)

        down = adapt_case(["ooc"] * 40, 200.0, ADAPT_EVERY)
        not_yet = adapt_case(["ooc"] * 40, 200.0, ADAPT_EVERY - 1)
        up = adapt_case(["429"] * 2 + ["ooc"] * 38, 100.0, ADAPT_EVERY)
        mid = adapt_case(["429"] * 1 + ["ooc"] * 39, 100.0, ADAPT_EVERY)
        floor = adapt_case(["ooc"] * 40, INTERVAL_MIN, ADAPT_EVERY)
        no_dilute = adapt_case(["err"] * 30 + ["ok"] * 5 + ["ooc"] * 20,
                               200.0, ADAPT_EVERY)
        check("CHK-9 间隔控制器（保险丝）：分批判决，零 429 回落 3%、≥2/40 "
              "上调 10%、1/40 保持、地板夹紧、err/ok 不稀释 429 率",
              down == 194.0 and not_yet == 200.0 and up == 110.0
              and mid == 100.0 and floor == INTERVAL_MIN
              and no_dilute == 194.0)

        vc9 = _VClock()
        real_clock = globals()["_clock"]
        globals()["_clock"] = vc9.time
        try:
            sp = {"interval": 95.0, "outcomes": [], "adapt_tick": 0,
                  "last_launch_ts": vc9.t - 3.0}
            w_fast = [pace_wait(sp) for _ in range(200)]
            sp["last_launch_ts"] = vc9.t - 150.0
            w_slow = pace_wait(sp)
            sp["last_launch_ts"] = None
            w_none = pace_wait(sp)
            w_hold = [next_wait(sp) for _ in range(200)]
        finally:
            globals()["_clock"] = real_clock
        check("CHK-9b 节奏：发射→发射恒 ≥95s（抖动只加不减）、应答耗时从等待"
              "里扣除、慢应答不欠账、只等不发分支给足整个间隔",
              all(92.0 <= x <= 97.0 for x in w_fast) and w_slow == 1.0
              and 95.0 <= w_none <= 100.0
              and all(95.0 <= x <= 100.0 for x in w_hold))

        st["throttle_streak"] = 3
        st["last_throttle_at"] = datetime.fromtimestamp(
            now().timestamp() - THROTTLE_DECAY_AFTER * 2.5, TZ).isoformat(
                timespec="seconds")
        decay_throttle_streak(st)
        check("CHK-10 连击随时间衰减", st["throttle_streak"] == 1)

        token = str(uuid.uuid4())
        st["pending_launch"] = {"token": token, "fd": "FAULT-DOMAIN-2",
                                "ocpus": 1, "mem": 6, "boot": 50}
        save_state(st, path)
        reloaded = load_state(path)
        check("CHK-11 未决发射（重试令牌+参数）跨重启持久化",
              reloaded["pending_launch"]["token"] == token
              and reloaded["pending_launch"]["fd"] == "FAULT-DOMAIN-2")

        class _E:
            headers = {}

        class _ERA:
            headers = {"retry-after": "400"}

        s3 = {"interval": 95.0, "outcomes": [], "adapt_tick": 0}
        waits = {}
        for k in (1, 2, 5):
            s3["throttle_streak"] = k
            waits[k] = throttle_wait(s3, _E())
        s3["throttle_streak"] = 1
        w_ra = throttle_wait(s3, _ERA())
        check("CHK-12 429 等待：首次≈一个间隔、连续才翻倍、封顶 300s、"
              "服从 Retry-After",
              95 <= waits[1] <= 100 and 190 <= waits[2] <= 195
              and 300 <= waits[5] <= 305 and w_ra >= 400)

        s4 = {"landed_recent": [{"id": "i1", "ocpus": 1, "mem": 6,
                                 "boot": 50, "at": now_iso()}],
              "storage_floor": {"gb": 50.0, "at": now_iso()}}
        lag_ok = (unlisted_landed(s4, []) == (1.0, 6.0, 50.0, 1)
                  and apply_storage_floor(s4, 0.0) == 50.0)
        caught = (unlisted_landed(s4, [types.SimpleNamespace(id="i1")])[3] == 0
                  and s4["landed_recent"] == []
                  and apply_storage_floor(s4, 50.0) == 50.0
                  and s4["storage_floor"] is None)
        old = datetime.fromtimestamp(_clock() - LANDED_TTL - 5, TZ).isoformat(
            timespec="seconds")
        s5 = {"landed_recent": [{"id": "i9", "ocpus": 1, "mem": 6,
                                 "boot": 50, "at": old}],
              "storage_floor": {"gb": 50.0, "at": old}}
        expired = (unlisted_landed(s5, [])[3] == 0
                   and apply_storage_floor(s5, 0.0) == 0.0)
        check("CHK-13 刚落地未上列表的实例补计入用量与存储下限，"
              "列表追上或超时即撤销", lag_ok and caught and expired)

        upsert_success_entry({"instance_id": "i1", "state": "RUNNING",
                              "public_ip": "203.0.113.7", "attempt": 5,
                              "at": "T1"})
        upsert_success_entry({"instance_id": "i1", "state": "RUNNING",
                              "public_ip": None, "attempt": 9, "at": "T2"})
        e = success_entry("i1") or {}
        check("CHK-14 grab_success.json 合并写：IP 不被 None 覆盖、"
              "保留首次落地信息",
              e.get("public_ip") == "203.0.113.7" and e.get("attempt") == 5
              and e.get("at") == "T1")

        holder = open(LOCK_FILE, "a+", encoding="utf-8")
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        holder.seek(0)
        holder.truncate()
        holder.write("424242\n")
        holder.flush()
        exited = False
        try:
            acquire_single_instance_lock()
        except SystemExit as se:
            exited = se.code == 0
        with open(LOCK_FILE, encoding="utf-8") as f:
            content = f.read().strip()
        with open(LOG, encoding="utf-8") as f:
            logtxt = f.read()
        holder.close()
        check("CHK-15 重复启动干净退出、不清空持锁者 pid、记录拉起者",
              exited and content == "424242" and "(pid 424242)" in logtxt
              and "launcher: pid=" in logtxt)

        s6 = {"interval": 467.2, "throttle_streak": 2}
        migrate_state(s6)
        check("CHK-16 v2.5 状态迁移：间隔重置到起步值、版本号落盘",
              s6["interval"] == INTERVAL_START and s6["version"] == VERSION
              and s6["throttle_streak"] == 0)

        missing = sdk_method_gaps()
        check("CHK-17 脚本调用的每个 SDK 方法都真实存在于对应客户端类上"
              "（v2.5 把 list_vnic_attachments 挂错了客户端）",
              not missing, ", ".join(missing) if missing else "")

    ok = all(results)
    print(f"=== 验收结果: "
          f"{'ALL PASSED (可热替换上线)' if ok else 'FAILED'} "
          f"({sum(results)}/{len(results)}) ===")
    sys.exit(0 if ok else 1)



# =====================================================================
# 7b. 主循环级 mock 回归 (--mocktest)
# =====================================================================
# 每条用例对准一个【真实出现过或本版新引入】的失效形态，而不是对准某个函数
# 的签名。v2.3 的两个 P0 功能带着 11 项全绿自检出厂，正因为那些用例手工造
# dict 再读回来，从不驱动主循环——而 bug 只活在主循环里。v2.6 起 mock 跑在
# 虚拟时钟上，「第二台几秒后发出」「429 之后等了多久」这类时间性质也能断言。

class _MockStop(BaseException):
    """跑够次数就停。继承 BaseException，免得被发射路径的 except Exception 吞掉。"""


class _MockResp:
    def __init__(self, data):
        self.data, self.next_page = data, None


def _mock_err(status, code, message):
    try:
        return oci.exceptions.ServiceError(status=status, code=code,
                                           headers={}, message=message)
    except TypeError:
        return oci.exceptions.ServiceError(status, code, {}, message)


class _VClock:
    def __init__(self, t0=1793000000.0):
        self.t = float(t0)

    def time(self):
        return self.t

    def sleep(self, s=0):
        self.t += max(0.0, float(s))


class _MockWorld:
    """一个假租户：实例、引导卷、列表滞后，以及脚本化的 launch 应答。"""

    def __init__(self, script, boot_used=0.0, max_calls=40, instance_lag=0.0,
                 volume_lag=0.0, p429=0.0, seed=42, min_gap=0.0):
        self.script = list(script)
        self.instances, self.inst_t = [], {}
        self.volumes = [float(boot_used)] if boot_used else []
        self.vol_t = [-1e18] if boot_used else []
        self.calls = []            # (token, display_name, boot)
        self.call_t, self.call_fd = [], []
        self.max_calls = max_calls
        self.instance_lag, self.volume_lag = instance_lag, volume_lag
        self.p429 = p429
        self.min_gap = float(min_gap)   # >0：按实测建模，间隔不足即 429
        self.rng = random.Random(seed)
        self.vc = _VClock()

    def list_instances(self, **kw):
        t = _clock()
        return _MockResp([i for i in self.instances
                          if t - self.inst_t[i.id] >= self.instance_lag])

    def get_instance(self, iid, **kw):
        return _MockResp(types.SimpleNamespace(
            id=iid, lifecycle_state="RUNNING",
            compartment_id="ocid1.tenancy.mock"))

    def list_vnic_attachments(self, **kw):       # 真实 SDK：ComputeClient
        return _MockResp([types.SimpleNamespace(vnic_id="ocid1.vnic.mock")])

    def launch_instance(self, details, opc_retry_token=None, **kw):
        boot = details.source_details.boot_volume_size_in_gbs
        self.calls.append((opc_retry_token, details.display_name, boot))
        self.call_t.append(_clock())
        self.call_fd.append(details.fault_domain)
        if len(self.calls) > self.max_calls:
            raise _MockStop()
        act = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if act == "rand":
            act = "429" if self.rng.random() < self.p429 else "ooc"
        if act == "gap":             # 实测限流器：发射间隔 < min_gap → 429
            prev = self.call_t[-2] if len(self.call_t) >= 2 else None
            act = ("429" if prev is not None
                   and self.call_t[-1] - prev < self.min_gap else "ooc")
        if act == "ok":
            n = len(self.instances) + 1
            inst = types.SimpleNamespace(
                id=f"ocid1.instance.mock{n}", shape=SHAPE,
                lifecycle_state="PROVISIONING",
                shape_config=types.SimpleNamespace(
                    ocpus=float(details.shape_config.ocpus),
                    memory_in_gbs=float(details.shape_config.memory_in_gbs)),
                fault_domain=details.fault_domain or "FAULT-DOMAIN-2",
                display_name=details.display_name,
                compartment_id="ocid1.tenancy.mock")
            self.instances.append(inst)
            self.inst_t[inst.id] = _clock()
            self.volumes.append(float(boot))
            self.vol_t.append(_clock())
            return _MockResp(inst)
        if act == "unknown":          # 结果未知：请求没落地，但客户端不知道
            raise ConnectionError("proxy reset mid-response")
        if act == "ooc":
            raise _mock_err(500, "InternalError", "Out of host capacity.")
        if act == "429":
            raise _mock_err(429, "TooManyRequests",
                            "Too many requests for the user")
        if act == "limit5xx":
            raise _mock_err(503, "ServiceUnavailable",
                            "Request limit reached for this pool; retry later")
        if act == "401":
            raise _mock_err(401, "NotAuthenticated",
                            "The required information to complete "
                            "authentication was not provided.")
        raise _MockStop()


class _MockVcn:
    def get_vnic(self, vnic_id, **kw):            # 真实 SDK：VirtualNetworkClient
        return _MockResp(types.SimpleNamespace(public_ip="203.0.113.7"))


class _MockBs:
    def __init__(self, world):
        self.world = world

    def list_boot_volumes(self, **kw):
        t = _clock()
        w = self.world
        return _MockResp([types.SimpleNamespace(
            size_in_gbs=g, lifecycle_state="AVAILABLE")
            for g, ct in zip(w.volumes, w.vol_t) if t - ct >= w.volume_lag])

    def list_volumes(self, **kw):
        return _MockResp([])


def _mock_redirect(tmpdir):
    g = globals()
    g["BASE"] = tmpdir
    for name, fn in (("STATE", "grab_state.json"),
                     ("SUCCESS", "grab_success.json"),
                     ("CACHE", "preflight_cache.json"),
                     ("DONE", "grab_done.json"),
                     ("METRICS", "grab_metrics.jsonl"),
                     ("LOG", "grab.log"), ("LOCK_FILE", "grab.lock")):
        g[name] = os.path.join(tmpdir, fn)
    # 关键接缝：load_state/save_state 的 path=STATE 默认参数在 def 时就把原始
    # 路径绑死了，只改模块属性挡不住无参调用——测试会写进真实的
    # ~/workspace/oracle/。任何外部 harness 也必须做这一步。
    load_state.__defaults__ = (g["STATE"],)
    save_state.__defaults__ = (g["STATE"],)


def _mock_install(world):
    g = globals()
    for n in ("LaunchInstanceDetails", "LaunchInstanceShapeConfigDetails",
              "InstanceSourceViaImageDetails", "CreateVnicDetails"):
        g[n] = lambda **kw: types.SimpleNamespace(**kw)
    g["ComputeClient"] = lambda *a, **k: world
    g["VirtualNetworkClient"] = lambda *a, **k: _MockVcn()
    g["BlockstorageClient"] = lambda *a, **k: _MockBs(world)
    g["ensure_ssh_key"] = lambda: "ssh-ed25519 AAAAMOCK muse-engine"
    g["preflight"] = lambda *a, **k: ("ocid1.subnet.mock",
                                      "ocid1.image.mock", [AD])
    oci.config.from_file = lambda *a, **k: {"tenancy": "ocid1.tenancy.mock"}


def _mock_drive(world, tmpdir=None, runs=1):
    """把 world 接上真实 _run()（虚拟时钟）；多次调用同一 world = 进程重启。"""
    tmpdir = tmpdir or tempfile.mkdtemp(prefix="grabmock-")
    _mock_redirect(tmpdir)
    _mock_install(world)
    vc = getattr(world, "vc", None) or _VClock()
    globals()["_clock"] = vc.time
    time.sleep = vc.sleep
    outcomes = []
    for _ in range(runs):
        try:
            _run()
            outcomes.append("returned")
        except Terminal as t:
            outcomes.append(f"Terminal:{t.status}")
        except _MockStop:
            outcomes.append("stopped")
        except SystemExit as e:
            outcomes.append(f"exit:{e.code}")
        finally:
            fh = globals().get("_LOCK_FD")
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
                globals()["_LOCK_FD"] = None
    return tmpdir, outcomes


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def run_mocktest():
    print(f"=== OCI Grabber v{VERSION} 主循环级 mock 回归（虚拟时钟） ===")
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  {detail}" if detail else ""))

    real_sleep, real_clock = time.sleep, globals()["_clock"]
    try:
        # M0 mock 的保真度：mock 只许模拟真实 SDK 里确实存在的方法。v2.5 的
        # _MockVcn 自带一个真实 VirtualNetworkClient 没有的 list_vnic_attachments，
        # 于是脚本里同样的错误在 mock 下畅通无阻。
        real = {_MockWorld: oci.core.ComputeClient,
                _MockVcn: oci.core.VirtualNetworkClient,
                _MockBs: oci.core.BlockstorageClient}
        bad = [f"{mc.__name__}.{m}" for mc, rc in real.items()
               for m, v in vars(mc).items()
               if not m.startswith("_") and callable(v) and not hasattr(rc, m)]
        check("M0 mock 只模拟真实 SDK 里存在的方法（不许 mock 自己发明接口）",
              not bad, ", ".join(bad))

        # M1 存储护栏：唯一一条会产生账单的护栏（v2.3 的 5 分钟缓存打穿过它）
        w = _MockWorld(["ok"], boot_used=110.0)
        d, out = _mock_drive(w)
        check("M1 存储护栏在第二台之前停住（200GB 含引导卷）",
              len(w.calls) == 1 and sum(w.volumes) == 160.0
              and out == ["Terminal:storage_cap"],
              f"launches={len(w.calls)} volumes={sum(w.volumes):.0f}GB {out}")

        # M1b 本版新风险：落地后立即复查时，新引导卷还不在列表里
        w = _MockWorld(["ok"], boot_used=110.0, volume_lag=120.0, max_calls=6)
        d, out = _mock_drive(w)
        check("M1b 新引导卷尚未出现在列表时，存储下限照样拦住第二台",
              len(w.calls) == 1 and sum(w.volumes) == 160.0
              and out == ["Terminal:storage_cap"],
              f"launches={len(w.calls)} volumes={sum(w.volumes):.0f}GB {out}")

        # M1c 本版新风险：落地后立即复查时，新实例还不在 ListInstances 里
        w = _MockWorld(["ok"], instance_lag=120.0, max_calls=6)
        d, out = _mock_drive(w)
        names = [n for _, n, _ in w.calls]
        check("M1c 实例列表滞后时不开第三台、机器名不重复、列表追上才收尾",
              len(w.calls) == 2 and out == ["Terminal:success_cap_full"]
              and names == ["muse-engine", "muse-engine-2"],
              f"launches={len(w.calls)} names={names} {out}")

        # M2 幂等：重放必须同令牌【且同请求体】，并跨进程重启存活
        w = _MockWorld(["unknown"], max_calls=1)
        d, out1 = _mock_drive(w)                    # 进程 A：首发后即停
        w.max_calls = 2
        d, out2 = _mock_drive(w, tmpdir=d)          # 进程 B：模拟 systemd 重启
        toks = {t for t, _, _ in w.calls}
        names = {n for _, n, _ in w.calls}
        boots = {b for _, _, b in w.calls}
        check("M2 重放逐字复用同一令牌与同一请求体（跨进程重启）",
              len(w.calls) == 3 and len(toks) == 1 and len(names) == 1
              and len(boots) == 1,
              f"calls={len(w.calls)} tokens={len(toks)} "
              f"names={names} boots={boots}")

        # M3 过期守卫的【可达性】——v2.3 的守卫条件正确但循环永远喂不到它
        w = _MockWorld(["unknown"], max_calls=8)
        d, out = _mock_drive(w)
        seq = [t for t, _, _ in w.calls]
        log_txt = _read(os.path.join(d, "grab.log"))
        check("M3 连发未决 N 次后守卫真的触发并换新令牌",
              len(set(seq)) == 3 and seq[0] == seq[1] == seq[2]
              and seq[3] != seq[0] and "dropping pending token" in log_txt,
              f"token groups={len(set(seq))} of {len(seq)} calls")

        # M4a 瞬时 401 不得终态（时钟漂移/密钥轮换是暂时的）
        w = _MockWorld(["401", "ok"], max_calls=6)
        d, out = _mock_drive(w)
        log_txt = _read(os.path.join(d, "grab.log"))
        check("M4a 单次 401 不 park，重试后照常落地",
              out == ["Terminal:success_cap_full"]
              and "fatal_auth" not in log_txt
              and "auth failure 1/3" in log_txt, f"{out}")

        # M4b 连续 3 次 401 才 park，且不发第 4 次
        w = _MockWorld(["401"], max_calls=10)
        d, out = _mock_drive(w)
        check("M4b 连续 3 次 401 才 park，且不发第 4 次",
              out == ["Terminal:fatal_auth"] and len(w.calls) == 3,
              f"launches={len(w.calls)} {out}")

        # M4c 夹杂非鉴权应答时连败必须清零，不能误杀
        w = _MockWorld(["401", "ooc", "401", "ooc", "401", "ooc", "401"],
                       max_calls=7)
        d, out = _mock_drive(w)
        log_txt = _read(os.path.join(d, "grab.log"))
        check("M4c 401 与容量错误交替时不误判为持续鉴权失败",
              out == ["stopped"] and "fatal_auth" not in log_txt,
              f"launches={len(w.calls)} {out}")

        # M5 正常路径：两台 1C/6G 吃满，存储不越线，只发「不指定」FD
        w = _MockWorld(["ok"], max_calls=6)
        d, out = _mock_drive(w)
        check("M5 正常路径两台落地并自收尾，存储 100≤200GB，FD 全为不指定",
              out == ["Terminal:success_cap_full"] and len(w.instances) == 2
              and sum(w.volumes) == 100.0 and set(w.call_fd) == {None},
              f"instances={len(w.instances)} volumes={sum(w.volumes):.0f}GB "
              f"fds={set(w.call_fd)}")

        # M6 落地后立即发第二台，RUNNING/IP 跟进不占热路径
        w = _MockWorld(["ooc", "ok"], max_calls=6)
        d, out = _mock_drive(w)
        gap2 = w.call_t[2] - w.call_t[1] if len(w.call_t) >= 3 else -1
        succ = json.loads(_read(os.path.join(d, "grab_success.json")))
        ips = [i.get("public_ip") for i in succ.get("instances", [])]
        check("M6 落地后 ≤10s 发出第二台；两台公网 IP 都补齐（不被 None 覆盖）",
              out == ["Terminal:success_cap_full"] and len(w.instances) == 2
              and 0 <= gap2 <= 10 and ips == ["203.0.113.7"] * 2,
              f"second launch {gap2:.0f}s after the first (v2.5: 30s+ "
              f"RUNNING poll); ips={ips}")

        # M7 429 不罚站
        w = _MockWorld(["ooc", "429", "ooc"], max_calls=3)
        d, out = _mock_drive(w)
        dt = w.call_t[2] - w.call_t[1] if len(w.call_t) >= 3 else -1
        check("M7 单次 429 只等约一个间隔（v2.5 为 600–660s）",
              INTERVAL_MIN <= dt <= INTERVAL_START + PACE_SPREAD + 1,
              f"wait after 429 = {dt:.0f}s")

        # M8 消息里带 limit 的瞬时 5xx 不得 park
        w = _MockWorld(["limit5xx", "ooc"], max_calls=4)
        d, out = _mock_drive(w)
        log_txt = _read(os.path.join(d, "grab.log"))
        check("M8 消息含 limit 的瞬时 5xx 不会把抢容永久停掉",
              out == ["stopped"] and "fatal_quota" not in log_txt
              and "ERROR[service 503]" in log_txt, f"{out}")

        # M9 实测限流器（间隔 <91s 即 429）下：零 429、每发约 97.5s
        w = _MockWorld(["gap"], max_calls=400, min_gap=91.0)
        d, out = _mock_drive(w)
        st9 = json.loads(_read(os.path.join(d, "grab_state.json")))
        gaps9 = [b - a for a, b in zip(w.call_t, w.call_t[1:])]
        n429 = st9["fd_stats"]["ANY"]["throttled"]
        span_lo = sum(gaps9) / max(1, len(gaps9))
        check("M9 实测限流器下零 429：发射→发射恒 ≥95s，平均 ≤100s，"
              "间隔停在地板",
              n429 == 0 and min(gaps9) >= INTERVAL_MIN - 0.1   # ts 落盘取 0.1s
              and span_lo <= INTERVAL_MIN + PACE_SPREAD
              and st9["interval"] == INTERVAL_MIN,
              f"429={n429}, gap min {min(gaps9):.1f}s / mean {span_lo:.1f}s")

        # M9b 保险丝：Oracle 把阈值提到 120s 时自动放宽到阈值之上并稳住
        w = _MockWorld(["gap"], max_calls=400, min_gap=120.0, seed=7)
        d, out = _mock_drive(w)
        iv_hi = json.loads(_read(os.path.join(d, "grab_state.json")))["interval"]
        tail = [b - a for a, b in zip(w.call_t[-101:], w.call_t[-100:])]
        tail429 = sum(1 for g in tail if g < 120.0)
        check("M9b 阈值变严（120s）时保险丝把间隔推到阈值之上，尾段 429 ≤5%",
              iv_hi >= 115.0 and tail429 <= 5,
              f"interval→{iv_hi}s, last 100 launches under threshold: "
              f"{tail429}")

        # M9c 重启不抢跑：进程被杀后立刻拉起，下一发仍距上一发 ≥95s
        w = _MockWorld(["gap"], max_calls=1, min_gap=91.0)
        d, out = _mock_drive(w)
        w.vc.t += 5.0
        w.max_calls = 2
        _mock_drive(w, tmpdir=d)
        gap_r = w.call_t[1] - w.call_t[0] if len(w.call_t) >= 2 else -1
        check("M9c 重启后补足最小间隔再发（v2.6 立刻发射）",
              gap_r >= INTERVAL_MIN - 0.1, f"gap across restart = {gap_r:.0f}s")

        # M10 重启丢失的探测时间被记账
        w = _MockWorld(["ooc"], max_calls=1)
        d, out = _mock_drive(w)                     # 进程 A：等待中被杀
        w.vc.t += 600.0                             # 停机 600s
        w.max_calls = 2
        d, out = _mock_drive(w, tmpdir=d)           # 进程 B
        st10 = json.loads(_read(os.path.join(d, "grab_state.json")))
        lost = float(st10.get("downtime_lost_s", 0.0))
        check("M10 重启丢失的探测时间被记账（停机 600s）",
              590 <= lost <= 610 and int(st10.get("starts", 0)) == 2,
              f"downtime_lost_s={lost:.0f} starts={st10.get('starts')}")
    finally:
        time.sleep = real_sleep
        globals()["_clock"] = real_clock

    ok = all(results)
    print(f"=== mock 回归: {'ALL PASSED' if ok else 'FAILED'} "
          f"({sum(results)}/{len(results)}) ===")
    sys.exit(0 if ok else 1)


# =====================================================================
# 7c. 只读日志分析 (--report)
# =====================================================================
_RE_TS = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:[+-]\d\d:\d\d)?)\] "
                    r"(.*)$")
_RE_ATT = re.compile(r"\battempt=\d+")
_RE_IV = re.compile(r"interval(?:=| now )(\d+)s")
_RE_GAP = re.compile(r"\bgap=(\d+)s")
_RE_LAT = re.compile(r"\blat=([\d.]+)s")
_RE_LOST = re.compile(r"restart #\d+: (\d+)s of polling lost")
_RE_PLAN = re.compile(r"(?:next in|backing off|retrying in) (\d+)s")
_RE_LAUNCHER = re.compile(r"launcher: (.*)$")
_RE_LANDED = re.compile(r"attempt=\d+ fd=\S+: LANDED")


def _classify(msg):
    if "out of capacity" in msg:
        return "ooc"
    if "throttled streak=" in msg:
        return "429"
    if _RE_LANDED.search(msg) or msg.startswith("SUCCESS attempt="):
        return "ok"
    if ("ERROR[" in msg or "transport error" in msg or "service error" in msg
            or "auth failure" in msg or "cached resource missing" in msg
            or "retry token mismatch" in msg):
        return "err"
    return None


def parse_log(paths):
    """返回 (events, attempts)。兼容 v2.5 与 v2.6 的日志行格式。"""
    events, attempts, run = [], [], 0
    for p in paths:
        try:
            fh = open(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                m = _RE_TS.match(line.rstrip("\n"))
                if not m:
                    continue
                try:
                    t = datetime.fromisoformat(m.group(1)).timestamp()
                except ValueError:
                    continue
                msg = m.group(2)
                if re.search(r"grabber v[\d.]+ start", msg):
                    run += 1
                    events.append((t, "start", msg))
                    continue
                if "already holds grab.lock" in msg:
                    lm = _RE_LAUNCHER.search(msg)
                    events.append((t, "dup", lm.group(1) if lm else ""))
                    continue
                lm = _RE_LOST.search(msg)
                if lm:
                    events.append((t, "lost", float(lm.group(1))))
                    continue
                if not _RE_ATT.search(msg):
                    continue
                kind = _classify(msg)
                if not kind:
                    continue
                iv, gp, lt, pl = (_RE_IV.search(msg), _RE_GAP.search(msg),
                                  _RE_LAT.search(msg), _RE_PLAN.search(msg))
                attempts.append({
                    "t": t, "kind": kind, "run": run,
                    "iv": float(iv.group(1)) if iv else None,
                    "gap": float(gp.group(1)) if gp else None,
                    "lat": float(lt.group(1)) if lt else None,
                    # 错误分支固定等 30s（v2.5 不打印等待时长）
                    "plan": float(pl.group(1)) if pl else 30.0})
    return events, attempts


def _two_prop_z(k1, n1, k2, n2):
    if not n1 or not n2:
        return 0.0
    p = (k1 + k2) / float(n1 + n2)
    se = (p * (1 - p) * (1.0 / n1 + 1.0 / n2)) ** 0.5
    return ((k1 / float(n1)) - (k2 / float(n2))) / se if se else 0.0


def run_report():
    """只读、零 OCI 调用：python3 grab.py --report [日志文件或目录]。"""
    import statistics
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    src = os.path.expanduser(args[0]) if args else BASE
    paths = ([os.path.join(src, "grab.log.1"), os.path.join(src, "grab.log")]
             if os.path.isdir(src) else [src])
    events, att = parse_log(paths)
    if len(att) < 2:
        print(f"no attempt lines found in {paths}")
        sys.exit(1)

    def fmt(t):
        return datetime.fromtimestamp(t, TZ).strftime("%m-%d %H:%M")

    t0, t1 = att[0]["t"], att[-1]["t"]
    total = max(t1 - t0, 1.0)
    span_d = total / 86400.0
    n = len(att)
    cnt = {k: sum(1 for a in att if a["kind"] == k)
           for k in ("ooc", "429", "err", "ok")}
    used = [p for p in paths if os.path.exists(p)]
    print(f"=== grab.log 分析（只读，零 OCI 调用）: {', '.join(used)} ===")
    print(f"区间 {fmt(t0)} → {fmt(t1)}，{span_d:.2f} 天；发射 {n} 次"
          f"（{n / span_d:.0f}/天）：无容量 {cnt['ooc']}（{cnt['ooc'] / n:.1%}）、"
          f"429 {cnt['429']}（{cnt['429'] / n:.1%}）、错误 {cnt['err']}、"
          f"落地 {cnt['ok']}")

    pairs = []          # (前一发结果, 间隔, 本发结果, 是否同一进程)
    for prev, cur in zip(att, att[1:]):
        g = cur["gap"] if cur["gap"] is not None else cur["t"] - prev["t"]
        pairs.append((prev["kind"], g, cur["kind"], prev["run"] == cur["run"]))

    print("\n一、429 与发射间隔")
    # 自然实验：只取「前一发无容量、且当时的间隔设定 = 最常见设定」的相邻两发。
    # 设定相同时，实际间隔只由随机抖动决定，与服务端是否正在阵发无关——
    # 短半区与长半区的 429 率若有差别，只能来自间隔本身。全量分桶表会被控制
    # 器混杂（阵发往往始于间隔停在地板时），只作参考。
    ivs_ooc = [prev["iv"] for prev in att[:-1] if prev["kind"] == "ooc"
               and prev["iv"]]
    mode_iv = max(set(ivs_ooc), key=ivs_ooc.count) if ivs_ooc else None
    nat = [(g, c) for (p, g, c, same), prev in zip(pairs, att[:-1])
           if same and p == "ooc" and prev["iv"] == mode_iv]
    if len(nat) >= 40:
        cut = sorted(g for g, _ in nat)[len(nat) // 2]
        lo_s = [c for g, c in nat if g < cut]
        hi_s = [c for g, c in nat if g >= cut]
        k1, k2 = lo_s.count("429"), hi_s.count("429")
        z = _two_prop_z(k1, len(lo_s), k2, len(hi_s))
        verdict = ("短间隔显著更容易 429：在这个间隔附近已有拐点，地板不宜再降"
                   if z >= 2 else
                   "没有可检出的差异：429 不随节奏变化，可考虑继续下探地板"
                   if abs(z) < 2 else "短间隔反而更少 429（多为随机波动）")
        print(f"    自然实验（间隔设定 {mode_iv:.0f}s 时的随机抖动，样本 {len(nat)}）："
              f"间隔 <{cut:.0f}s 的 429 率 {k1 / max(1, len(lo_s)):.1%}（{len(lo_s)}），"
              f"≥{cut:.0f}s 的 {k2 / max(1, len(hi_s)):.1%}（{len(hi_s)}），z={z:.2f} → {verdict}")
    else:
        print("    自然实验样本不足（同一间隔设定下的相邻两发 < 40）")
    print("    全量分桶（前一发为无容量、同一进程；会被控制器混杂，仅供参考）：")
    print("    间隔(s)       样本     429     429率")
    edges = [0, 45, 60, 75, 90, 105, 120, 135, 150, 165, 180, 300,
             float("inf")]
    for lo, hi in zip(edges, edges[1:]):
        sel = [c for p, g, c, same in pairs
               if same and p == "ooc" and lo <= g < hi]
        if not sel:
            continue
        k = sum(1 for c in sel if c == "429")
        hi_t = "∞" if hi == float("inf") else f"{hi:.0f}"
        print(f"    {lo:>4.0f}–{hi_t:<5}  {len(sel):>7}  {k:>6}   {k / len(sel):7.1%}")
    after429 = [c for p, g, c, same in pairs if same and p == "429"]
    afterooc = [c for p, g, c, same in pairs if same and p == "ooc"]
    if after429 and afterooc:
        k1, n1 = after429.count("429"), len(after429)
        k2, n2 = afterooc.count("429"), len(afterooc)
        z = _two_prop_z(k1, n1, k2, n2)
        verdict = ("429 成簇出现（服务端阵发）——罚站换不回容量，阵发期间照常探测即可"
                   if z >= 2 else "未见成簇")
        print(f"    429 之后下一发仍是 429：{k1 / n1:.1%}（样本 {n1}）；无容量之后："
              f"{k2 / n2:.1%}（样本 {n2}），z={z:.2f} → {verdict}")

    print("\n二、按小时（北京时间）的 429 率")
    hours = {h: [0, 0] for h in range(24)}
    for a in att:
        if a["kind"] in ("ooc", "429"):
            h = datetime.fromtimestamp(a["t"], TZ).hour
            hours[h][0] += 1
            hours[h][1] += a["kind"] == "429"
    for block in (range(0, 8), range(8, 16), range(16, 24)):
        print("    " + "  ".join(
            f"{h:02d}时 {(hours[h][1] / hours[h][0]) if hours[h][0] else 0:5.1%}"
            for h in block))

    print("\n三、时间去向（相邻两发之间的墙钟时长，归到前一发的结果上）")
    acc, cross, net = {}, [], 0.0
    for (p, g, c, same), prev in zip(pairs, att[:-1]):
        if same:
            acc[p] = acc.get(p, 0.0) + g
        else:
            cross.append(g)
            # 净损失 = 跨重启间隙 − 前一发本来就计划要等的时长
            net += max(0.0, g - float(prev.get("plan") or 0.0))
    for k, label in (("ooc", "无容量后的正常等待"), ("429", "429 之后的退避"),
                     ("err", "错误之后的等待"), ("ok", "落地之后")):
        if k in acc:
            print(f"    {label:<12} {acc[k] / 3600:8.1f} h  {acc[k] / total:6.1%}")
    if cross:
        print(f"    跨进程（重启）间隙 {sum(cross) / 3600:6.1f} h  "
              f"{sum(cross) / total:6.1%}（{len(cross)} 次，中位 "
              f"{statistics.median(cross):.0f}s）；其中超出原计划等待的净损失 "
              f"{net / 3600:.2f} h（{net / total:.1%}）")
    lats = sorted(a["lat"] for a in att if a["lat"] is not None)
    if lats:
        print(f"    发射调用耗时：中位 {lats[len(lats) // 2]:.1f}s，"
              f"P90 {lats[int(0.9 * (len(lats) - 1))]:.1f}s")
    ivs = [a["iv"] for a in att if a["iv"]]
    if ivs:
        print(f"    日志里的间隔设定：中位 {statistics.median(ivs):.0f}s，"
              f"均值 {statistics.mean(ivs):.0f}s，最大 {max(ivs):.0f}s")

    starts = [e for e in events if e[1] == "start"]
    dups = [e for e in events if e[1] == "dup"]
    lost = [e[2] for e in events if e[1] == "lost"]
    print("\n四、启动与重复启动")
    line = f"    进程启动 {len(starts)} 次；重复启动被锁挡下 {len(dups)} 次"
    if lost:
        line += f"；v2.6 记账的重启丢失 {sum(lost) / 3600:.2f} h（{len(lost)} 次）"
    print(line)
    who = {}
    for e in dups:
        key = re.sub(r"pid=\d+ ", "", e[2])[:160] or "（v2.5 未记录拉起者）"
        who[key] = who.get(key, 0) + 1
    for key, k in sorted(who.items(), key=lambda kv: -kv[1])[:5]:
        print(f"    {k:>5} × {key}")

    print("\n五、按日")
    print("    日期      发射    429率   错误  落地  启动  重复启动")
    days = {}

    def day(t):
        return days.setdefault(
            datetime.fromtimestamp(t, TZ).strftime("%m-%d"),
            {"n": 0, "429": 0, "err": 0, "ok": 0, "start": 0, "dup": 0})

    for a in att:
        r = day(a["t"])
        r["n"] += 1
        if a["kind"] in r:
            r[a["kind"]] += 1
    for e in events:
        if e[1] in ("start", "dup"):
            day(e[0])[e[1]] += 1
    for dname in sorted(days):
        r = days[dname]
        rate = r["429"] / r["n"] if r["n"] else 0.0
        print(f"    {dname}   {r['n']:>6}  {rate:6.1%}  {r['err']:>5} {r['ok']:>5} "
              f"{r['start']:>5} {r['dup']:>8}")
    sys.exit(0)


# =====================================================================
# 8. 主循环
# =====================================================================
class _Sigterm(SystemExit):
    """SIGTERM → 干净退出。继承 SystemExit，发射路径的 except Exception 碰不到。"""


def _on_sigterm(signum, frame):
    raise _Sigterm(0)


def main():
    if "--report" in sys.argv:
        run_report()
    if "--mocktest" in sys.argv:
        run_mocktest()
    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except Exception:
        pass
    try:
        try:
            _run()
        except Terminal:
            park_forever()
    except _Sigterm:
        try:
            log("SIGTERM: exiting cleanly; state is on disk (an unresolved "
                "launch, if any, replays with the same token next start)")
        except Exception:
            pass
        sys.exit(0)


def migrate_state(st):
    """首次以 v2.6 运行：间隔与 429 连击按新控制器重置，其余计数原样继承。"""
    if st.get("version") == VERSION:
        return
    old = st.get("version") or "<=2.5"
    prev = st.get("interval")
    st["interval"] = INTERVAL_START
    st["adapt_tick"] = 0
    st["throttle_streak"] = 0
    st["version"] = VERSION
    log(f"state migrated {old} -> {VERSION}: interval {prev} -> "
        f"{INTERVAL_START:.0f}s (floor {INTERVAL_MIN:.0f}s), FD pool "
        f"{[fd or 'ANY' for fd in FD_POOL]}")


def account_restart(st):
    """据上一个进程留下的 next_due_ts，算这次重启实际丢掉的探测时间。"""
    st["starts"] = int(st.get("starts", 0)) + 1
    due = st.get("next_due_ts")
    if not due:
        return
    try:
        lost = _clock() - float(due)
    except (TypeError, ValueError):
        return
    if lost > 0:
        st["restarts_with_loss"] = int(st.get("restarts_with_loss", 0)) + 1
        st["downtime_lost_s"] = round(
            float(st.get("downtime_lost_s", 0.0)) + lost, 1)
        log(f"restart #{st['restarts_with_loss']}: {lost:.0f}s of polling "
            f"lost since the previous process stopped (total "
            f"{st['downtime_lost_s'] / 3600:.2f}h)")


def _run():
    if "--selftest" in sys.argv or "--verify" in sys.argv:
        run_selftest()

    # 哨兵前置：任务已终结时，在创建任何 OCI 客户端之前退出
    done = safe_load_json(DONE, default={})
    if done.get("status") and "--force" not in sys.argv:
        log(f"sentinel present [{done['status']}] at {done.get('at')}: "
            f"{done.get('reason')}; nothing to do "
            f"(use --force or delete {os.path.basename(DONE)} to resume)")
        sys.exit(0)
    if done.get("status") and "--force" in sys.argv:
        try:
            os.remove(DONE)
        except OSError:
            pass
        log("sentinel cleared by --force; resuming")

    _lock = acquire_single_instance_lock()      # noqa: F841 (持有至进程结束)
    # 拉起者身份要在读 OCI 配置之前记下：grab.out 里那些以 HOME=/root 启动、
    # 卡在 ConfigFileNotFound 的副本，正是死在下一行，之后的日志它们走不到
    log(f"grabber v{VERSION} start; {launcher_identity()}")

    config = oci.config.from_file("~/.oci/config")
    compartment = config["tenancy"]
    try:
        from oci.retry import NoneRetryStrategy
        retry = NoneRetryStrategy()
    except Exception:
        retry = None
    kw = {"retry_strategy": retry} if retry else {}
    compute = ComputeClient(config, **kw)
    vcn_client = VirtualNetworkClient(config, **kw)
    bs_client = BlockstorageClient(config, **kw)

    if STARTUP_JITTER > 0:
        time.sleep(random.uniform(0, STARTUP_JITTER))

    ssh_pub = ensure_ssh_key()
    st = load_state()
    migrate_state(st)
    account_restart(st)
    st["status"] = "running"
    st["run_started_at"] = now_iso()
    save_state(st)

    pf_wait = 30
    while True:
        try:
            subnet_id, image_id, ads = preflight(
                compute, vcn_client, config, compartment, st)
            save_state(st)
            break
        except Exception as e:
            save_state(st)
            log(f"preflight failed: {type(e).__name__}: {str(e)[:140]}; "
                f"retrying in {pf_wait}s")
            time.sleep(pf_wait + random.uniform(0, 15))
            pf_wait = min(600, pf_wait * 2)

    # v2.7-C：重启后先补足距上一发的最小间隔，别一上来就撞限流窗口
    el = since_last_launch(st)
    if el is not None and el < INTERVAL_MIN:
        hold = INTERVAL_MIN - el + random.uniform(0.0, PACE_SPREAD)
        log(f"last launch was {el:.0f}s ago; holding {hold:.0f}s to keep the "
            f"{INTERVAL_MIN:.0f}s launch-to-launch floor")
        nap(st, hold)

    force_usage = True
    while True:
        st["total_attempts"] = int(st.get("total_attempts", 0)) + 1
        attempts = st["total_attempts"]
        decay_throttle_streak(st)
        if st.pop("force_usage_next", False):
            force_usage = True

        do_remote = force_usage or (attempts % USAGE_EVERY == 1)
        force_usage = False
        used_ocpu, used_mem, used_storage, live = resolve_effective_usage(
            compute, bs_client, compartment, ads, st, do_remote)
        fresh = do_remote and bool(st.get("usage_fresh"))

        if attempts % METRICS_EVERY == 1:
            append_metrics(st)

        # --- 免费额度护栏 1/2：OCPU 与内存 ---------------------------------
        if used_ocpu >= FREE_OCPU_CAP or used_mem >= FREE_MEM_CAP:
            r_ocpu = float(st.get("remote_used_ocpu", 0.0))
            r_mem = float(st.get("remote_used_mem", 0.0))
            if fresh and (r_ocpu >= FREE_OCPU_CAP or r_mem >= FREE_MEM_CAP):
                # 满额收尾只认远程列表里真实看得到的实例
                st["pending_launch"] = None
                for inst in live:
                    cfg = inst.shape_config
                    record_success(
                        inst, st,
                        int(float(cfg.ocpus if cfg else 0) or 0),
                        int(float(cfg.memory_in_gbs if cfg else 0) or 0))
                    add_followup(st, inst.id,
                                 getattr(inst, "compartment_id", None)
                                 or compartment)
                finish_followups(compute, vcn_client, st, FINAL_FOLLOWUP_S)
                park(st, "success_cap_full",
                     f"A1 free cap consumed ({r_ocpu:.0f}c/{r_mem:.0f}G, "
                     f"{len(live)} instance(s))")
            if not do_remote:
                force_usage = True          # 只凭缓存用量不下终态结论
                time.sleep(1)
                continue
            # 远程失败，或刚落地的实例列表还没显示：不发、不收尾，等列表追上
            log(f"attempt={attempts}: free cap reached only counting "
                f"{st.get('unlisted_landed', 0)} just-landed instance(s) the "
                f"listing does not show yet (fresh={fresh}); holding fire")
            force_usage = True
            nap(st, LISTING_WAIT if fresh else next_wait(st),
                compute, vcn_client)
            continue

        if int(st.get("usage_fail_streak", 0)) >= MAX_USAGE_FAIL:
            wait = next_wait(st)
            log(f"attempt={attempts}: usage unknown for "
                f"{st['usage_fail_streak']} consecutive checks; holding fire "
                f"{wait:.0f}s")
            force_usage = True
            nap(st, wait, compute, vcn_client)
            continue

        # --- 未决发射：以同一令牌 + 同一请求体原样重放，避免开出第二台 ----
        pending = st.get("pending_launch")
        if pending:
            drop = pending_drop_reason(pending, used_ocpu, used_mem)
            if drop:
                log(f"attempt={attempts}: dropping pending token "
                    f"{pending['token'][:8]} — {drop}")
                st["pending_launch"] = None
                pending = None
                force_usage = True

        if pending:
            # 每一个字段都逐字取自落盘的那一份，一个都不许重算：
            # 请求体只要有一个字节不同，重试令牌就不再是重试令牌。
            fd = pending["fd"]
            ocpus, mem, boot = pending["ocpus"], pending["mem"], pending["boot"]
            token = pending["token"]
            display_name = pending["display_name"]
            pending["attempts"] = int(pending.get("attempts", 1)) + 1
            # 刻意不刷新 pending["at"]：它记的是首次发射时刻，过期守卫靠它
            # 计龄。v2.3 每轮重置它、并在稍后无条件重建整个 dict 丢掉
            # attempts，两个守卫因此永远不可达。
            st["pending_launch"] = pending
            log(f"attempt={attempts}: replaying unresolved launch "
                f"(token {token[:8]}, fd={fd or 'ANY'}, {ocpus}c/{mem}G, "
                f"boot={boot}G, name={display_name}, "
                f"try {pending['attempts']}/{PENDING_MAX_TRIES}, "
                f"age {pending_age_seconds(pending) / 60:.1f}min)")
        else:
            fit = fit_target(used_ocpu, used_mem)
            if fit is None:
                if usage_is_transient(st):
                    log(f"attempt={attempts}: remaining OCPU/memory looks too "
                        f"small only because of just-landed instance(s) the "
                        f"listing does not show yet; re-checking in "
                        f"{LISTING_WAIT:.0f}s instead of closing out")
                    force_usage = True
                    nap(st, LISTING_WAIT, compute, vcn_client)
                    continue
                park(st, "cap_consumed",
                     f"remaining {FREE_OCPU_CAP - used_ocpu:.1f}c/"
                     f"{FREE_MEM_CAP - used_mem:.1f}G below 1c/6G minimum")
            ocpus, mem = fit

            # --- 免费额度护栏 3/3：块存储总额 ------------------------------
            boot = fit_boot(used_storage)
            if boot is None:
                if usage_is_transient(st):
                    log(f"attempt={attempts}: block storage "
                        f"{used_storage:.0f}GB includes a post-landing floor "
                        f"the listing has not caught up with; re-checking in "
                        f"{LISTING_WAIT:.0f}s instead of closing out")
                    force_usage = True
                    nap(st, LISTING_WAIT, compute, vcn_client)
                    continue
                park(st, "storage_cap",
                     f"block storage {used_storage:.0f}/{STORAGE_CAP_GB:.0f}GB "
                     f"leaves less than the {MIN_BOOT_GB}GB boot minimum")
            if boot < BOOT_GB:
                log(f"boot volume shrunk to {boot}GB "
                    f"(storage used {used_storage:.0f}GB)")

            fd = select_fault_domain(st, attempts)
            token = str(uuid.uuid4())
            display_name = next_display_name(
                used_ocpu, live, st.get("unlisted_landed", 0) if fresh else 0)
            st["pending_launch"] = {
                "token": token, "fd": fd, "ocpus": ocpus, "mem": mem,
                "boot": boot, "display_name": display_name,
                "attempts": 1, "at": now_iso(),
            }

        details = LaunchInstanceDetails(
            compartment_id=compartment,
            availability_domain=AD,
            shape=SHAPE,
            fault_domain=fd,                 # None = 由 OCI 分配最佳 FD
            display_name=display_name,
            shape_config=LaunchInstanceShapeConfigDetails(
                ocpus=float(ocpus), memory_in_gbs=float(mem)),
            source_details=InstanceSourceViaImageDetails(
                image_id=image_id, boot_volume_size_in_gbs=boot),
            create_vnic_details=CreateVnicDetails(
                subnet_id=subnet_id, assign_public_ip=True,
                display_name=f"{display_name}-vnic"),
            metadata={"ssh_authorized_keys": ssh_pub},
        )

        st["last_attempt_at"] = now_iso()
        save_state(st)

        t_call = _clock()
        prev_ts = st.get("last_launch_ts")
        gap = (t_call - float(prev_ts)) if prev_ts else None
        gap_txt = f"{gap:.0f}s" if gap is not None else "na"
        st["last_launch_ts"] = round(t_call, 1)

        try:
            record_api_call(st, "launch", 1)
            resp = do_launch(compute, details, token, st)
            lat = _clock() - t_call
            st["pending_launch"] = None
            st["throttle_streak"] = 0
            st["auth_fail_streak"] = 0
            note_outcome(st, "ok")
            update_fd_stat(st, fd, "successes")
            landed = resp.data
            recent = [r for r in st.get("landed_recent") or []
                      if isinstance(r, dict)]
            known_ids = {getattr(i, "id", None) for i in live}
            known_ids |= {r.get("id") for r in recent}
            if landed.id in known_ids:
                # 幂等重放命中：这台已经计入本轮 used_*，再加一遍会虚报满额
                log(f"replay returned the already-counted instance "
                    f"{landed.id}; not double-counting usage")
            else:
                st["known_used_ocpu"] = used_ocpu + ocpus
                st["known_used_mem"] = used_mem + mem
                st["known_used_storage"] = used_storage + boot
                st["known_live_count"] = int(st.get("known_live_count", 0)) + 1
                st["landed_recent"] = recent + [{
                    "id": landed.id, "ocpus": ocpus, "mem": mem,
                    "boot": boot, "at": now_iso()}]
                st["storage_floor"] = {"gb": used_storage + boot,
                                       "at": now_iso()}
            record_success(landed, st, ocpus, mem)
            add_followup(st, landed.id,
                         getattr(landed, "compartment_id", None) or compartment)
            log(f"attempt={attempts} fd={fd or 'ANY'}: LANDED {ocpus}c/{mem}G "
                f"instance={landed.id} gap={gap_txt} lat={lat:.1f}s; "
                f"re-checking real usage and firing the next launch now "
                f"while capacity is warm")
            st["status"] = "running"
            force_usage = True
            nap(st, 2.0)          # 不跑 followups：热路径只留给下一发
            continue

        except oci.exceptions.ServiceError as e:
            lat = _clock() - t_call
            msg = f"{e.code}: {e.message}"[:220]
            low = (e.message or "").lower()
            code = (e.code or "").lower()
            status = int(getattr(e, "status", 0) or 0)
            st["last_error"] = msg
            st["pending_launch"] = None      # 明确答复 = 结果已知，令牌作废

            auth = is_auth_error(e, code, low)
            if not auth:
                # 任何非鉴权应答都证明签名链是通的，连败清零
                st["auth_fail_streak"] = 0

            if auth:
                streak = int(st.get("auth_fail_streak", 0)) + 1
                st["auth_fail_streak"] = streak
                note_outcome(st, "err")
                update_fd_stat(st, fd, "errors")
                if streak >= AUTH_FAIL_MAX:
                    park(st, "fatal_auth",
                         f"auth failures {streak}/{AUTH_FAIL_MAX}: {msg}")
                wait = AUTH_RETRY_WAIT + random.uniform(0, 15)
                log(f"attempt={attempts}: ERROR[auth] auth failure "
                    f"{streak}/{AUTH_FAIL_MAX} ({msg}); clock skew and key "
                    f"rotation are transient — retrying in {wait:.0f}s")
                nap(st, wait, compute, vcn_client)

            elif "out of host capacity" in low:
                st["throttle_streak"] = 0
                note_outcome(st, "ooc")
                update_fd_stat(st, fd, "out_of_capacity")
                wait = pace_wait(st)
                rate = st.get("throttle_rate_w", 0.0)
                log(f"attempt={attempts} api={st['total_api_calls']} "
                    f"fd={fd or 'ANY'} target={ocpus}c/{mem}G boot={boot}G: "
                    f"out of capacity; interval={st['interval']:.0f}s "
                    f"(429 rate {rate:.0%}); gap={gap_txt} lat={lat:.1f}s; "
                    f"next in {wait:.0f}s")
                nap(st, wait, compute, vcn_client)

            elif status == 429 or "too many requests" in low:
                streak = int(st.get("throttle_streak", 0)) + 1
                st["throttle_streak"] = streak
                st["last_throttle_at"] = now_iso()
                note_outcome(st, "429")
                update_fd_stat(st, fd, "throttled")
                wait = throttle_wait(st, e)
                log(f"attempt={attempts} api={st['total_api_calls']} "
                    f"fd={fd or 'ANY'}: throttled streak={streak} ({msg}); "
                    f"interval now {st['interval']:.0f}s; gap={gap_txt} "
                    f"lat={lat:.1f}s; backing off {wait:.0f}s")
                nap(st, wait, compute, vcn_client)

            elif "idempotent" in code or "idempotent" in low:
                note_outcome(st, "err")
                update_fd_stat(st, fd, "errors")
                log(f"attempt={attempts}: ERROR[token] retry token mismatch "
                    f"({msg}); dropping token and re-checking usage")
                force_usage = True
                nap(st, 30, compute, vcn_client)

            elif (400 <= status < 500
                  and ("limit" in low or "quota" in low or "free" in low
                       or "limitexceeded" in code or "quotaexceeded" in code)):
                # 只认 4xx：v2.5 对任何状态码按子串匹配，消息里带 "limit"
                # 的瞬时 5xx 就能把抢容永久停掉
                note_outcome(st, "err")
                update_fd_stat(st, fd, "errors")
                park(st, "fatal_quota", msg)

            elif "notfound" in code or "not found" in low:
                note_outcome(st, "err")
                update_fd_stat(st, fd, "errors")
                save_state(st)
                log(f"attempt={attempts}: ERROR[notfound] cached resource "
                    f"missing ({msg}); rebuilding preflight once")
                invalidate_cache()
                try:
                    subnet_id, image_id, ads = preflight(
                        compute, vcn_client, config, compartment, st)
                except Exception as pe:
                    log(f"preflight rebuild failed: {type(pe).__name__}: "
                        f"{str(pe)[:120]}")
                nap(st, 30, compute, vcn_client)

            else:
                note_outcome(st, "err")
                update_fd_stat(st, fd, "errors")
                log(f"attempt={attempts} fd={fd or 'ANY'}: ERROR[service "
                    f"{status}] service error {msg}; gap={gap_txt} "
                    f"lat={lat:.1f}s; forcing a usage check next round")
                force_usage = True
                nap(st, 30, compute, vcn_client)

        except Exception as e:
            # 结果未知：保留 pending_launch，下一轮用同一令牌重放
            lat = _clock() - t_call
            st["last_error"] = f"{type(e).__name__}: {str(e)[:160]}"
            note_outcome(st, "err")
            update_fd_stat(st, fd, "errors")
            log(f"attempt={attempts} fd={fd or 'ANY'}: ERROR[transport] "
                f"transport error {st['last_error']}; lat={lat:.1f}s; outcome "
                f"UNKNOWN — keeping retry token {token[:8]} and forcing a "
                f"usage check")
            force_usage = True
            nap(st, 30, compute, vcn_client)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Deterministic benchmark generator for token-forge acceptance.

Writes next to this script:
  dialogue_100k.txt    realistic multi-turn Chinese technical dialogue (>=100,000 chars).
                       Filler is NOT scrubbed of signals: it carries incidental numbers
                       ("两三天", "v2", "第3轮"), incidental negations ("不太行",
                       "没法确认", "别急"), incidental decisions/TODOs that are NOT in
                       the fact list, repeated facts and noise. The 67 concrete facts in
                       FACTS are still the only listed/recallable ones, but they are no
                       longer the only signal-bearing sentences (finding H1).
  dialogue_facts.json  20 key facts: {"fact","question","line_hint","key"} where
                       line_hint is the 1-based line number in dialogue_100k.txt that
                       contains the fact, and "key" is the token a recall test checks.
  heldout_100k.txt     UN-TUNED held-out dialogue from a SEPARATE generator
                       (build_heldout_dialogue): different vocabulary, seed and surface
                       forms - Chinese numerals (三次/二〇二六年十二月二十日), nested
                       negations (不是不可以/不得不), numbers in code (--maxfail=3,
                       LIMIT 50), decimals (2.5%) and negatives (-5), versions (v1.2.3),
                       mixed names (PostgreSQL-16.4), JSON literals (region: ap-east-1),
                       CJK-glued dates (二期在2027-03-01启动). Never used to tune the
                       compressor; this is the generalization test (finding H2).
  heldout_facts.json   20 recall facts for heldout_100k.txt (same schema).
  doc_long.txt         ~20,000 char Chinese technical spec with numbers.
  table.csv            ~50 row product/cost table with numbers.

Fully deterministic: fixed RNG seeds, no timestamps, LF newlines.
"""
from __future__ import annotations

import csv
import io
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261220


# --------------------------------------------------------------------------- facts
# Each entry: fact text (must be a verbatim substring of the dialogue once placed),
# question asked by recall, and the key token the recall excerpt must contain.
FACTS: list[dict[str, str]] = [
    {"fact": "失败重试 3 次", "question": "失败后重试几次？", "key": "3 次"},
    {"fact": "请求超时 120 秒", "question": "请求超时时间是多少秒？", "key": "120 秒"},
    {"fact": "预算 4200 元", "question": "这次预算多少元？", "key": "4200 元"},
    {"fact": "上线日期定在 2026-12-20", "question": "上线日期定在哪天？", "key": "2026-12-20"},
    {"fact": "压测目标 5000 QPS", "question": "压测目标是多少 QPS？", "key": "5000"},
    {"fact": "内存上限 8GB", "question": "内存上限设为多少？", "key": "8GB"},
    {"fact": "任务积压上限 2000 条", "question": "任务积压上限是多少条？", "key": "2000"},
    {"fact": "日志保留 30 天", "question": "日志保留多少天？", "key": "30 天"},
    {"fact": "索引上限 1000 字", "question": "索引字数上限是多少？", "key": "1000"},
    {"fact": "单会话上限 64K", "question": "单会话上下文上限多大？", "key": "64K"},
    {"fact": "网关选型用 Harbor", "question": "网关选型用了哪个产品？", "key": "Harbor"},
    {"fact": "代码助手统一换成 Codex", "question": "代码助手统一换成了什么？", "key": "Codex"},
    {"fact": "压缩引擎定名 QuietAgent", "question": "压缩引擎定名叫什么？", "key": "QuietAgent"},
    {"fact": "数据库走 PostgreSQL 16", "question": "数据库用的是哪个版本？", "key": "PostgreSQL"},
    {"fact": "公司叫 Mercury Labs", "question": "对方公司叫什么名字？", "key": "Mercury Labs"},
    {"fact": "决定改用 SQLite 存索引", "question": "索引最终决定换用什么存储？", "key": "SQLite"},
    {"fact": "决定放弃 Redis 方案", "question": "最终放弃了哪个缓存方案？", "key": "Redis"},
    {"fact": "决定采用双写灰度", "question": "迁移采用什么上线策略？", "key": "双写"},
    {"fact": "不要删除备份", "question": "关于备份有什么明确要求？", "key": "不要删除"},
    {"fact": "禁止外网访问", "question": "内网环境对访问有什么禁令？", "key": "禁止外网"},
    {"fact": "禁止在生产环境执行 DROP 语句", "question": "生产环境禁止执行什么？", "key": "DROP"},
    {"fact": "待办：补端到端测试", "question": "还有哪些待办要补测试？", "key": "端到端测试"},
    {"fact": "待办：更新部署文档", "question": "还有什么文档要更新？", "key": "部署文档"},
    {"fact": "待办：清理旧版缓存", "question": "旧版缓存这块待办是什么？", "key": "清理旧版缓存"},
    {"fact": "回归测试覆盖 126 个用例", "question": "回归测试覆盖多少用例？", "key": "126"},
    {"fact": "平均耗时降到 800ms", "question": "优化后平均耗时降到多少？", "key": "800ms"},
    {"fact": "CPU 占用超过 75% 就告警", "question": "CPU 占用超过多少会告警？", "key": "75%"},
    {"fact": "分支命名用 release/1.4", "question": "这次分支命名用哪个？", "key": "release/1.4"},
    {"fact": "负责人是周工", "question": "这次由谁负责？", "key": "周工"},
    {"fact": "验收门槛定在 95 分", "question": "验收门槛定在多少分？", "key": "95"},
    {"fact": "峰值吞吐 9000 QPS", "question": "峰值吞吐达到多少？", "key": "9000"},
    {"fact": "P99 延迟控制在 150ms", "question": "P99 延迟控制在多少？", "key": "150ms"},
    {"fact": "连接池大小设为 64", "question": "连接池大小设成多少？", "key": "64"},
    {"fact": "批量写入每次 500 条", "question": "批量写入一次多少条？", "key": "500"},
    {"fact": "告警窗口 5 分钟", "question": "告警窗口多长？", "key": "5 分钟"},
    {"fact": "灰度比例从 10% 起步", "question": "灰度比例从多少起步？", "key": "10%"},
    {"fact": "回滚窗口不超过 15 分钟", "question": "回滚窗口不超过多久？", "key": "15 分钟"},
    {"fact": "磁盘配额 200GB", "question": "磁盘配额有多大？", "key": "200GB"},
    {"fact": "每天备份一次全量数据", "question": "全量备份多久做一次？", "key": "每天"},
    {"fact": "保留最近 7 个快照", "question": "保留几个快照？", "key": "7"},
    {"fact": "团队定员 12 人", "question": "团队一共多少人？", "key": "12"},
    {"fact": "合同金额 86000 元", "question": "合同金额多少元？", "key": "86000"},
    {"fact": "服务费率 2.5%", "question": "服务费率是多少？", "key": "2.5%"},
    {"fact": "交付周期 45 天", "question": "交付周期多长？", "key": "45 天"},
    {"fact": "二期在 2027-03-01 启动", "question": "二期什么时候启动？", "key": "2027-03-01"},
    {"fact": "评审定在 2026-11-08", "question": "评审定在哪天？", "key": "2026-11-08"},
    {"fact": "上次事故发生在 2026-10-17", "question": "上次事故发生在哪天？", "key": "2026-10-17"},
    {"fact": "网关用 Nimbus 备用方案", "question": "网关的备用方案是什么？", "key": "Nimbus"},
    {"fact": "监控接入 Atlas", "question": "监控接入了哪个系统？", "key": "Atlas"},
    {"fact": "消息队列用 Boreal", "question": "消息队列用了什么？", "key": "Boreal"},
    {"fact": "缓存组件用 Helix", "question": "缓存组件用了什么？", "key": "Helix"},
    {"fact": "日志平台用 Kepler", "question": "日志平台用了什么？", "key": "Kepler"},
    {"fact": "调度器叫 Prism", "question": "调度器叫什么名字？", "key": "Prism"},
    {"fact": "客户端叫 Quill", "question": "客户端叫什么名字？", "key": "Quill"},
    {"fact": "禁止在周末发布", "question": "发布有什么时间禁令？", "key": "禁止在周末"},
    {"fact": "不得跳过代码评审", "question": "代码评审有什么硬性要求？", "key": "不得跳过"},
    {"fact": "严禁明文存储密钥", "question": "密钥存储有什么禁令？", "key": "严禁明文"},
    {"fact": "不要把密钥提交到仓库", "question": "密钥有什么禁止提交的要求？", "key": "不要提交"},
    {"fact": "决定改用增量压缩", "question": "压缩方式最终改成什么？", "key": "增量压缩"},
    {"fact": "决定采用分片存储", "question": "存储架构最终采用什么？", "key": "分片存储"},
    {"fact": "决定下线旧版 API", "question": "旧版 API 最终怎么处理？", "key": "下线旧版"},
    {"fact": "决定把限流放到网关层", "question": "限流最终放在哪一层？", "key": "网关层"},
    {"fact": "待办：补压测脚本", "question": "压测这块还有什么待办？", "key": "压测脚本"},
    {"fact": "待办：梳理迁移步骤", "question": "迁移有什么待办？", "key": "迁移步骤"},
    {"fact": "待办：补充监控看板", "question": "监控方面还有什么待办？", "key": "监控看板"},
    {"fact": "待办：归档旧日志", "question": "旧日志有什么待办？", "key": "归档旧日志"},
    {"fact": "单卡字数上限 40 字", "question": "单张压缩卡字数上限多少？", "key": "40 字"},
]

# For recall we ask these 20 (mix of kinds). Each entry keeps its line_hint.
RECALL_FACTS = [
    "失败重试 3 次",
    "请求超时 120 秒",
    "预算 4200 元",
    "上线日期定在 2026-12-20",
    "压测目标 5000 QPS",
    "内存上限 8GB",
    "日志保留 30 天",
    "索引上限 1000 字",
    "网关选型用 Harbor",
    "代码助手统一换成 Codex",
    "压缩引擎定名 QuietAgent",
    "决定改用 SQLite 存索引",
    "决定放弃 Redis 方案",
    "不要删除备份",
    "禁止外网访问",
    "待办：补端到端测试",
    "待办：更新部署文档",
    "回归测试覆盖 126 个用例",
    "CPU 占用超过 75% 就告警",
    "负责人是周工",
]


def _fact_by_text(text: str) -> dict[str, str]:
    for f in FACTS:
        if f["fact"] == text:
            return f
    raise KeyError(text)


# --------------------------------------------------------------------------- dialogue
# Finding H1: the old filler was scrubbed of every signal the compressor keys on
# (no digits, no negation chars 不/没/禁/勿/别/无/非, no decisions/TODOs). That made
# the sentence-level mandatory counting small and artificial. Real dialogue filler
# carries incidental numbers, negations, decisions/TODOs and noise; the generator
# below emits exactly that. NONE of the incidental phrases coincide with a FACTS
# entry, so the 67 facts remain the only listed/recallable ones, but the compressor
# now has to survive many more signal-bearing sentences.
SPEAKERS = ["用户", "助手", "产品", "运维"]

_FACT_PREFIXES = [
    "补充一下：",
    "记一下：",
    "对齐一下：",
    "同步一个点：",
    "确认一下：",
    "顺手说一句：",
    "顺便提一下：",
    "",
]
_FACT_SUFFIXES = [
    "。",
    "，后面就按这个来。",
    "，这点先记着。",
    "，回头对照着看。",
    "，先这么定。",
    "",
    "。",
]


def _fact_sentence(fact: str, rng: random.Random) -> str:
    # Rotate framing phrases by a per-call counter so no single phrase dominates
    # the fact cards (keeps recall from being polluted by a repeated boilerplate).
    idx = _fact_sentence.n % len(_FACT_PREFIXES)
    _fact_sentence.n += 1
    p = _FACT_PREFIXES[idx]
    s = _FACT_SUFFIXES[(idx * 3 + 1) % len(_FACT_SUFFIXES)]
    base = f"{p}{fact}{s}"
    if not base.endswith("。"):
        base += "。"
    return base


_fact_sentence.n = 0


# Realistic filler: signal-bearing and signal-free sentences mixed. They are
# deliberately generic (no FACTS substring) so line_hint stays unambiguous, but
# they DO carry digits / negations / decisions / TODOs the compressor must keep.
FILLER_INCIDENTAL_NUMS = [
    "大概两三天能出结果",
    "v2 的接口文档先改一版",
    "这事排到第3轮评审再说",
    "第 2 个模块下周交",
    "上周五的会纪要还没整理",
    "这版大概占 2 天工时",
    "第 4 季度要不要加人还没定",
    "顺手把第 5 条验收项勾上",
    "第三条依赖还得再对一下",
]
FILLER_INCIDENTAL_NEGS = [
    "这个方案不太行",
    "我暂时没法确认",
    "你先别急着上线",
    "这块暂时没法定稿",
    "别催，还在跑",
    "文档还没补，先记着",
    "这个思路我不太认同",
    "先不要动线上配置",
    "回滚脚本先别提",
]
FILLER_INCIDENTAL_DECISIONS = [
    "临时决定这一版先不埋点",
    "决定下周把旧脚本下线",
    "内容定为先跑通再优化",
    "我们拍板先按最小版本走",
    "决定这周先不排新需求",
    "敲定周五复盘一次",
]
FILLER_INCIDENTAL_TODOS = [
    "TODO 后面补个脚本",
    "待办：把会议纪要归档",
    "下一步把备注里的问题清掉",
    "需要再确认一下依赖版本",
    "这条待定，回头再看",
]
FILLER_SPEAKER_TAGS = ["用户", "助手", "产品", "运维"]

# Signal-free filler kept from the original generator (still realistic chatter).
FILLER_NEUTRAL = [
    "我们先把整体思路过一遍。",
    "这个方向我觉得可行，你再评估一下影响。",
    "细节上再对一遍，这样可以减少返工。",
    "其实上周聊过类似的想法，当时只是聊到一半。",
    "你先列一下主要步骤给我看。",
    "先把思路理顺，把边界情况想清楚。",
    "上次在这里吃过亏，这次先想透。",
    "总的来说方向是对的。",
    "把相关文档也顺带看一下。",
    "你大概有数了吧？",
    "明白，我先梳理整体结构。",
    "好的，主体部分基本完成，剩下收尾。",
    "我理解，这里还有一点要确认。",
    "这个角度合理，先搭主流程再完善。",
    "我先把相关模块看一遍再整理清单。",
    "整体上先跑通核心流程。",
    "好的，我先搭基础框架。",
    "可以分两步，先最小可用再迭代。",
    "先对齐口径，这样后面好改。",
]
FILLER_NOISE = [
    "（群里有人发了个表情）",
    "（电话里插了一句题外话）",
    "（午休回来继续）",
    "嗯嗯，收到。",
    "哈哈，行，那就这样。",
]
REMINDERS = [
    "对一下，刚才那个约束请留意。",
    "上面说的要点请你复述一遍确认。",
    "这条要落到压缩卡里，请保留。",
    "这个约束是硬性的，请记牢。",
]


def _realistic_clause(rng: random.Random) -> str:
    """One incidental clause: mixes signal-bearing and signal-free filler."""
    r = rng.random()
    if r < 0.22:
        return rng.choice(FILLER_INCIDENTAL_NUMS) + "。"
    if r < 0.44:
        return rng.choice(FILLER_INCIDENTAL_NEGS) + "。"
    if r < 0.56:
        return rng.choice(FILLER_INCIDENTAL_DECISIONS) + "。"
    if r < 0.68:
        return rng.choice(FILLER_INCIDENTAL_TODOS) + "。"
    if r < 0.86:
        return rng.choice(FILLER_NEUTRAL)
    return rng.choice(FILLER_NOISE)


def build_dialogue(rng: random.Random, target: int = 100_000, total_turns: int = 250) -> tuple[str, dict[str, int]]:
    """Return (text, {fact_text: 1-based line number}).

    Emits exactly ``total_turns`` turns alternating across SPEAKERS. All 67
    concrete facts are distributed across the turns (one per turn); the remaining
    turn budget and character budget are filled with realistic multi-sentence
    filler that INCLUDES incidental signals (numbers/negations/decisions/TODOs)
    not present in FACTS.
    """
    remaining = list(FACTS)
    rng.shuffle(remaining)
    _fact_sentence.n = 0
    turns: list[tuple[str, str]] = []

    fact_slots = len(remaining)  # 67 turns carry one fact each
    for t in range(total_turns):
        sp = SPEAKERS[t % len(SPEAKERS)]
        parts: list[str] = []
        if remaining and t < fact_slots:
            f = remaining.pop()
            parts.append(_fact_sentence(f["fact"], rng))
        # 2-4 realistic clauses (some signal-bearing, some signal-free)
        clauses = [_realistic_clause(rng) for _ in range(rng.randint(2, 4))]
        if rng.random() < 0.2:
            clauses.append(rng.choice(REMINDERS))
        parts.extend(clauses)
        turns.append((sp, "".join(parts)))
    assert not remaining, "not all facts placed within turn budget"

    out_lines = [f"{sp}: {txt}" for sp, txt in turns]

    # Top up characters if still short of target by lengthening existing filler
    # turns (deterministic), never adding turns beyond ~total_turns. The top-up
    # also uses realistic clauses so incidental signals stay present.
    idx = 0
    while len("\n".join(out_lines)) < target and idx < len(out_lines) * 80:
        j = idx % len(out_lines)
        out_lines[j] = out_lines[j] + _realistic_clause(rng)
        idx += 1
    text = "\n".join(out_lines)

    # Locate first line containing each fact.
    final_lines = text.split("\n")
    fact_line: dict[str, int] = {}
    for f in FACTS:
        key = f["fact"]
        for ln_no, ln in enumerate(final_lines, 1):
            if key in ln:
                fact_line[key] = ln_no
                break
    return text, fact_line


# --------------------------------------------------------------------------- heldout (H2)
# A SEPARATE generator with different vocabulary, seed and surface forms. It is
# the un-tuned generalization test: the compressor was developed against
# dialogue_100k.txt and was never tuned on these forms.
HELDOUT_SEED = 730421

HELDOUT_FACTS: list[dict[str, str]] = [
    {"fact": "每分钟重试三次", "question": "失败后每分钟重试几次？", "key": "三次"},
    {"fact": "请求超时 45 秒", "question": "请求超时是多少秒？", "key": "45 秒"},
    {"fact": "预算 7800 元", "question": "这次预算多少元？", "key": "7800 元"},
    {"fact": "评审在二〇二六年十一月八日", "question": "评审在哪天？", "key": "二〇二六年十一月八日"},
    {"fact": "压测并发上限 50", "question": "压测并发上限是多少？", "key": "50"},
    {"fact": "内存上限 16GB", "question": "内存上限多大？", "key": "16GB"},
    {"fact": "每批最多 LIMIT 50", "question": "每批最多取多少条？", "key": "LIMIT 50"},
    {"fact": "日志保留 90 天", "question": "日志保留多久？", "key": "90 天"},
    {"fact": "最大失败次数 --maxfail=3", "question": "pytest 的最大失败次数参数是什么？", "key": "--maxfail=3"},
    {"fact": "缓存命中率目标 2.5%", "question": "缓存命中率目标是多少？", "key": "2.5%"},
    {"fact": "温度下限 -5", "question": "温度下限设为多少？", "key": "-5"},
    {"fact": "依赖版本 v1.2.3", "question": "依赖锁定在哪个版本？", "key": "v1.2.3"},
    {"fact": "数据库用 PostgreSQL-16.4", "question": "用哪个数据库版本？", "key": "PostgreSQL-16.4"},
    {"fact": "region: ap-east-1", "question": "部署区域设在哪个 region？", "key": "ap-east-1"},
    {"fact": "二期在2027-03-01启动", "question": "二期什么时候启动？", "key": "2027-03-01"},
    {"fact": "不是不可以先做灰度", "question": "先做灰度可不可以？", "key": "不是不可以"},
    {"fact": "不得不回滚昨天的发布", "question": "昨天的发布怎么处理了？", "key": "不得不"},
    {"fact": "禁止直接改生产配置", "question": "生产配置有什么禁令？", "key": "禁止直接改"},
    {"fact": "不要提交密钥文件", "question": "密钥文件有什么提交要求？", "key": "不要提交"},
    {"fact": "决定把日志挪到冷存储", "question": "日志最终决定挪到哪里？", "key": "冷存储"},
]

# Surface-form generators for the held-out filler (all signal-bearing or noise).
HELDOUT_NUMERAL_FRAGMENTS = [
    "大概三分钟能跑完一次",
    "这个接口每秒能扛二十次",
    "先做两轮回归再上线",
    "第七版设计稿已经发群里",
    "二〇二六年十月十七日那次事故的复盘还没写",
    "大约五成流量落在旧集群",
]
HELDOUT_CODE_FRAGMENTS = [
    "pytest --maxfail=3 先跑一遍",
    "SELECT id FROM orders LIMIT 50",
    "export TOKEN_TTL=3600",
    "ulimit -n 1048576",
    "pip install pytest==8.3.2",
    "curl -s https://api.example.com/v1/health",
]
HELDOUT_DECIMAL_FRAGMENTS = [
    "命中率卡在 2.5% 附近",
    "误差控制在 0.75 以内",
    "延迟基线 12.5 ms",
    "内存涨了 3.25 个百分点",
    "冷启动耗时 -5 毫秒",
    "比值约 -12.5 : 1",
]
HELDOUT_VERSION_FRAGMENTS = [
    "依赖锁定在 v1.2.3",
    "客户端升到 5.9.3",
    "镜像 tag 是 2026.1017.0",
    "配置项 region: ap-east-1 先别动",
    "服务叫 PostgreSQL-16.4 集群",
    "前缀是 token-forge-v0.2.0",
]
HELDOUT_NESTED_NEG = [
    "不是不可以先做灰度",
    "这个方案并非不能用",
    "不得不回滚昨天的发布",
    "不得不承认这个不确定",
    "不是不想做，而是排期不允许",
    "并非没必要加监控",
    "这锅不是背不起，是不想背",
    "没有不得不停的理由",
]
HELDOUT_GLUED_DATES = [
    "二期在2027-03-01启动",
    "验收安排在2026-12-20前完成",
    "冻结窗口在2027-01-15结束",
    "大促在2027-06-18开跑",
    "迁移截止2027-02-28",
]
HELDOUT_NOISE = [
    "嗯，有道理",
    "好的好的",
    "（会议里有人打断了一下）",
    "收到，稍后看",
    "这个回头再聊",
    "行，先这样",
]
HELDOUT_PREFIXES = ["补充：", "记一下：", "同步：", "对齐：", "确认：", "提一句：", ""]
HELDOUT_SUFFIXES = ["。", "，先记着。", "，后面照这个来。", "，回头对一下。", "", "。"]
HELDOUT_SPEAKERS = ["研发", "测试", "架构", "值班"]

_heldout_fact_counter = {"n": 0}


def _heldout_fact_sentence(fact: str) -> str:
    n = _heldout_fact_counter["n"]
    _heldout_fact_counter["n"] += 1
    p = HELDOUT_PREFIXES[n % len(HELDOUT_PREFIXES)]
    s = HELDOUT_SUFFIXES[(n * 3 + 1) % len(HELDOUT_SUFFIXES)]
    base = f"{p}{fact}{s}"
    if not base.endswith("。"):
        base += "。"
    return base


def _heldout_clause(rng: random.Random) -> str:
    r = rng.random()
    if r < 0.16:
        return rng.choice(HELDOUT_NUMERAL_FRAGMENTS) + "。"
    if r < 0.32:
        return rng.choice(HELDOUT_CODE_FRAGMENTS) + "。"
    if r < 0.48:
        return rng.choice(HELDOUT_DECIMAL_FRAGMENTS) + "。"
    if r < 0.64:
        return rng.choice(HELDOUT_VERSION_FRAGMENTS) + "。"
    if r < 0.80:
        return rng.choice(HELDOUT_NESTED_NEG) + "。"
    if r < 0.90:
        return rng.choice(HELDOUT_GLUED_DATES) + "。"
    return rng.choice(HELDOUT_NOISE) + "。"


def build_heldout_dialogue(rng: random.Random, target: int = 100_000, total_turns: int = 260) -> tuple[str, list[dict[str, str]]]:
    """Held-out un-tuned dialogue. Returns (text, fact_entries).

    Every HELDOUT_FACT is placed verbatim once; filler mixes Chinese numerals,
    code numbers, decimals/negatives, versions, nested negations, JSON literals
    and CJK-glued dates. The 20 recall facts keep a correct line_hint.
    """
    remaining = list(HELDOUT_FACTS)
    rng.shuffle(remaining)
    _heldout_fact_counter["n"] = 0
    turns: list[tuple[str, str]] = []
    fact_slots = len(remaining)
    for t in range(total_turns):
        sp = HELDOUT_SPEAKERS[t % len(HELDOUT_SPEAKERS)]
        parts: list[str] = []
        if remaining and t < fact_slots:
            f = remaining.pop()
            parts.append(_heldout_fact_sentence(f["fact"]))
        clauses = [_heldout_clause(rng) for _ in range(rng.randint(2, 4))]
        parts.extend(clauses)
        turns.append((sp, "".join(parts)))
    assert not remaining, "not all heldout facts placed within turn budget"
    out_lines = [f"{sp}: {txt}" for sp, txt in turns]
    idx = 0
    while len("\n".join(out_lines)) < target and idx < len(out_lines) * 80:
        j = idx % len(out_lines)
        out_lines[j] = out_lines[j] + _heldout_clause(rng)
        idx += 1
    text = "\n".join(out_lines)
    final_lines = text.split("\n")
    entries = []
    for f in HELDOUT_FACTS:
        ln = None
        for ln_no, line in enumerate(final_lines, 1):
            if f["fact"] in line:
                ln = ln_no
                break
        if ln is None:
            raise SystemExit(f"heldout fact line_hint not found: {f['fact']}")
        entries.append({"fact": f["fact"], "question": f["question"], "line_hint": ln, "key": f["key"]})
    return text, entries


# --------------------------------------------------------------------------- doc
DOC_SECTIONS = [
    ("概述与目标", "本文档描述压缩引擎的中长期规格与验收口径，目标是在保证关键信息可回捞的前提下，"
     "将上下文占用压到索引层。系统面向 {nodes} 个节点的私有化部署，单节点并发上限 {conc} 条。"),
    ("整体架构", "架构分三层：L0 原文库、L1 压缩卡、L2 极简索引。L0 采用 SHA256 寻址，"
     "单文件上限 {mb} MB；L1 每条卡片都带指针 p▸L0#行号；L2 行宽不超过 {lw} 字。"),
    ("压缩策略", "压缩时优先保留数字、日期、专名、否定、决定、待办六类硬信号，"
     "其余内容按句去重。目标压缩比不低于 {ratio} 倍，索引总字数不超过 {idx} 字。"),
    ("存储与索引", "索引数据决定改用 SQLite 存储，表结构包含 documents、cards、index_rows 三张主表，"
     "并建立 (doc_id, seq) 联合主键。历史 Redis 方案正式放弃。"),
    ("回捞与校验", "回捞接口接受文档 id 与查询词，命中后返回 L0 片段并校验字节级一致。"
     "校验器对每条卡片做指针解析，要求 {verify} 条样本全部通过，失败率必须为 0。"),
    ("教训与规则闭环", "每次错误或成功都沉淀成一条规则，规则在真实失败样本上验证，"
     "命中阈值不低于 {thr} 次才算生效。规则库最多保留 {rules} 条活跃规则。"),
    ("性能与容量", "基准测试覆盖 {cases} 个用例，P99 延迟不超过 {p99}ms，平均吞吐 {tput} QPS，"
     "内存常驻不超过 {mem} MB。超过阈值即触发告警与降级。"),
    ("安全与权限", "生产环境禁止外网访问，禁止执行 DROP 语句；备份文件不要删除；"
     "所有变更必须经过双人复核，日志保留 {days} 天用于审计追溯。"),
    ("部署与回滚", "部署采用蓝绿加双写灰度，灰度比例从 {g1}% 逐步升到 100%；"
     "回滚窗口不超过 {rb} 分钟，回滚前先冻结写入。"),
    ("验收与里程碑", "里程碑一在 2026-12-20 前完成联调；里程碑二在 2027-01-15 前完成压测；"
     "最终验收门槛定在 {score} 分，由负责人周工签署。"),
    ("风险与待办", "主要风险是长尾延迟与索引膨胀。待办包括：补端到端测试、更新部署文档、"
     "清理旧版缓存、补充监控看板。"),
    ("附录：术语表", "L0=原文库；L1=压缩卡；L2=极简索引；指针格式 p▸L0#行号；"
     "硬信号=数字/日期/专名/否定/决定/待办。术语自 {ver} 版本起生效。"),
]


def build_doc(rng: random.Random, target: int = 20_000) -> str:
    params = {
        "nodes": rng.randint(120, 480),
        "conc": rng.randint(200, 900),
        "mb": rng.choice([4, 8, 16, 32]),
        "lw": rng.choice([30, 40, 50, 60]),
        "ratio": rng.randint(80, 160),
        "idx": rng.choice([800, 1000, 1200]),
        "verify": rng.randint(500, 2000),
        "thr": rng.randint(50, 200),
        "rules": rng.randint(100, 300),
        "cases": rng.randint(100, 400),
        "p99": rng.randint(80, 400),
        "tput": rng.randint(2000, 8000),
        "mem": rng.randint(512, 2048),
        "days": rng.choice([14, 30, 60, 90]),
        "g1": rng.choice([5, 10, 15]),
        "rb": rng.randint(5, 20),
        "score": rng.choice([90, 95, 98]),
        "ver": "v0.1",
    }
    out: list[str] = ["# token-forge 压缩引擎技术规格书", ""]
    acc = sum(len(s) + 1 for s in out)
    sec_no = 1
    # Deterministic expansion: repeat sections with varied params until ~target chars.
    while acc < target and sec_no <= 400:
        title, body = DOC_SECTIONS[(sec_no - 1) % len(DOC_SECTIONS)]
        # vary params slightly per repetition to keep numbers rich & realistic
        p = dict(params)
        p["nodes"] = params["nodes"] + (sec_no % 7) * 5
        p["conc"] = params["conc"] + (sec_no % 5) * 10
        p["p99"] = max(10, params["p99"] - (sec_no % 4) * 5)
        full_body = body.format(**p)
        block = [
            f"## 第 {sec_no} 节 {title}",
            full_body,
            f"- 指标：QPS {rng.randint(1000, 9000)}，延迟 {rng.randint(50, 300)}ms，内存 {rng.randint(256, 1024)} MB。",
            f"- 约束：保留 {rng.randint(20, 120)} 条关键事实，丢弃率不超过 {rng.randint(1, 10)}%。",
            "",
        ]
        out.extend(block)
        acc += sum(len(s) + 1 for s in block)
        sec_no += 1
    text = "\n".join(out)
    if len(text) > target + 2500:
        # trim on section boundary to stay ~20k-ish without cutting mid-sentence
        cut = text.rfind("\n## ", 0, target + 1500)
        if cut > target * 0.8:
            text = text[:cut]
    return text + "\n"


# --------------------------------------------------------------------------- table
PRODUCTS = [
    "QuietAgent", "Harbor", "Codex", "Mercury", "Nimbus", "Atlas", "Boreal", "Cinder",
    "Delta", "Ember", "Fathom", "Grove", "Helix", "Ion", "Juno", "Kite", "Lumen",
    "Mosaic", "Nebula", "Orbit", "Pulse", "Quartz", "Ravan", "Sable", "Trellis",
    "Umbra", "Verve", "Wisp", "Xenon", "Yarrow", "Zephyr", "Aether", "Beacon", "Cobalt",
    "Drift", "Echo", "Flint", "Gale", "Haven", "Ink", "Jade", "Kepler", "Lark", "Mist",
    "Nova", "Onyx", "Prism", "Quill", "Rune", "Slate",
]
PLANS = ["免费", "基础", "团队", "企业", "旗舰"]
REGIONS = ["华东", "华北", "华南", "西南", "海外"]


def build_table(rng: random.Random, rows: int = 50) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["id", "product", "plan", "region", "monthly_cost_cny", "quota_calls", "qps_limit", "sla_pct", "note"])
    for i in range(1, rows + 1):
        product = PRODUCTS[(i - 1) % len(PRODUCTS)]
        plan = PLANS[rng.randrange(len(PLANS))]
        region = REGIONS[rng.randrange(len(REGIONS))]
        cost = rng.randrange(100, 5000, 50)
        quota = rng.choice([10_000, 50_000, 100_000, 500_000, 1_000_000])
        qps = rng.choice([10, 50, 100, 200, 500])
        sla = rng.choice([99.0, 99.5, 99.9, 99.95])
        note = rng.choice(["稳态", "促销", "禁止外网", "不要删除备份", "待评估"])
        w.writerow([i, product, plan, region, cost, quota, qps, sla, note])
    return buf.getvalue()


# --------------------------------------------------------------------------- main
def main() -> int:
    rng_dialogue = random.Random(SEED)
    rng_doc = random.Random(SEED + 1)
    rng_table = random.Random(SEED + 2)
    rng_heldout = random.Random(HELDOUT_SEED)

    dialogue, fact_line = build_dialogue(rng_dialogue)
    heldout_text, heldout_entries = build_heldout_dialogue(rng_heldout)
    doc = build_doc(rng_doc)
    table = build_table(rng_table)

    # Verify each RECALL_FACT appears in dialogue
    missing = [t for t in RECALL_FACTS if t not in dialogue]
    if missing:
        raise SystemExit(f"facts missing from dialogue: {missing}")

    # Build facts json (20 recall entries, preserving requested order)
    facts_out = []
    for text in RECALL_FACTS:
        f = _fact_by_text(text)
        ln = fact_line.get(text)
        if ln is None:
            raise SystemExit(f"line_hint not found for: {text}")
        facts_out.append({
            "fact": f["fact"],
            "question": f["question"],
            "line_hint": ln,
            "key": f["key"],
        })

    outputs = {
        os.path.join(HERE, "dialogue_100k.txt"): dialogue,
        os.path.join(HERE, "heldout_100k.txt"): heldout_text,
        os.path.join(HERE, "doc_long.txt"): doc,
        os.path.join(HERE, "table.csv"): table,
    }
    for path, text in outputs.items():
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print(f"wrote {os.path.basename(path)}: {len(text)} chars, {text.count(chr(10)) + 1} lines")

    facts_path = os.path.join(HERE, "dialogue_facts.json")
    with open(facts_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"recall_count": len(facts_out), "facts": facts_out}, fh, ensure_ascii=False, indent=2)
    print(f"wrote dialogue_facts.json: {len(facts_out)} facts; distinct concrete facts in dialogue >= {len(FACTS)}")

    heldout_facts_path = os.path.join(HERE, "heldout_facts.json")
    with open(heldout_facts_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"recall_count": len(heldout_entries), "facts": heldout_entries}, fh, ensure_ascii=False, indent=2)
    print(f"wrote heldout_facts.json: {len(heldout_entries)} facts")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

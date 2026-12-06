# 两个 agent 互相了解（阶段 3a，PRD 第 10 节）

第二步匹配出一对之后，双方的 agent 各自代表主人对话，问清待确认清单和自定义确认项，再生成给双方看的材料。
这里是纯库：不碰数据库、不发通知、不判断硬条件。"回去问主人"以数据的形式返回给调用方（阶段 3b）。

思路和个人 agent（`matchmaker.intake`）一样：**说什么由确定性代码决定，模型只负责把话说得自然**。
模型写出的每一句都要过确定性检查，过不了就用固定文字。不给模型（`model=None`）时全部用固定文字，流程照常。

## 一、怎么接入

```python
from matchmaker.dialogue import DialogueEngine, build_display, check_display, load_dialogue_config

dparams = load_dialogue_config().model_copy(update={"max_turns_per_side": params.agent_turn_cap})
engine = DialogueEngine(dictionary, dparams, model)            # model 可以是 None

state = engine.start(candidate.pending, a, b, as_of)           # candidate 是 MatchCandidate
# state.status == "waiting_owner" 时：把 state.owner_questions 里还没解决的问题交给对应的主人，
# 主人的回答写进档案（有字段的写成事实，没有的写成补充事实），然后：
state = engine.resume(state, a_latest, b_latest, {q.id: OwnerAnswer(status="answered")}, as_of)
# 主人 24 小时没回答：OwnerAnswer(status="expired")；回答"不想说"：OwnerAnswer(status="declined")
# 每次写入档案后，调用方用 matchmaker.matching.revalidate 重新判断硬条件（PRD 10.4），引擎不管这件事。

approved = {uid: engine.approved_fields(state, uid) for uid in (a.user_id, b.user_id)}
displays = [build_display(state, a, b, dictionary, dparams, model, as_of, approved_other=approved[b.user_id]),
            build_display(state, b, a, dictionary, dparams, model, as_of, approved_other=approved[a.user_id])]
violations = check_display(state, a, b, displays, dictionary, as_of, approved=approved)
# violations 不为空：这一对不展示，进人工处理队列（PRD 10.6）
```

`DialogueState` 和 `Display` 都是 pydantic 模型，可以整体存成 JSON。`OwnerQuestion.id` 在一段对话里唯一。

## 二、每一轮怎么走

1. **议程**（`build_agenda`）：待确认清单里要问 B 的字段，由 A 的 agent 问；A 的已确认自定义确认项，也由 A 的
   agent 问。字段项在前（按字段字典的顺序），自定义确认项在后。
2. **轮流**：A、B 交替。轮到的一方有没问的议程项就问一项，对方立刻回答；没有就主动介绍一件主人的事
   （按 `share_fields` 的顺序，用完后介绍一次自我介绍，每方最多 `share_topics_per_side` 次）。
   双方都没有可问、可说的了，或者任一方说满 `max_turns_per_side` 轮，就进入收尾。到轮数上限时还没问的项记为
   "还不确定"。
3. **收尾**：还有给主人的问题没解决时停在 `waiting_owner`；否则双方各说一句固定的结束语，`finished`。
4. **继续**（`resume`）：逐个处理有回答的问题，没给回答的继续等。全部解决后收尾。已 `finished` 的状态原样返回。

每个 `SideAgent` 的构造函数只接收自己主人的档案，所有方法都不接收另一方的档案（有测试检查签名）。
引擎给双方各建一个。

## 三、回答规则

字段项：

| 主人这个字段的状态 | agent 怎么回答 |
|---|---|
| 已知、已确认、可以说；或问过主人才能说且主人已同意 | 说出事实（"小王养了宠物。"） |
| 已知、已确认、问过主人才能说，还没同意 | "这个我需要问一下 TA，回头告诉你。"，并问主人是否同意说 |
| 已知、只用于匹配 | "这个不太方便说。"，不问主人 |
| 拒绝回答 | "这个 TA 暂时不想说。" |
| 没有这一项，或还没确认 | "这个我需要问一下 TA，回头告诉你。"，并问主人这个事实 |

主人回答之后：

| 主人的回应 | 结果 |
|---|---|
| 回答了 | 用最新档案重新回答；还是没有 → 还不确定；这一项要先征得同意 → 再问一次是否同意 |
| 不想说 | 对方 agent 听到"这个 TA 暂时不想说。"，这一项记为拒绝回答 |
| 超时 | 不再说话，这一项进"还不确定的地方" |

自定义确认项：提问方把原文交给模型改写成"说主人的情况、问对方的看法"。改写通不过检查时再看原文，原文能通过就问原文，
也不能（例如"必须不介意我出差"）就不问，记为 `skipped`。回答方总是先去问主人（档案里没有这道题的答案）；
主人回答后由调用方写成补充事实，把话题放进 `OwnerAnswer.extra_topic`。

## 四、检查规则

`check_text` 只用说话方（或被描述的一方）自己的档案：

| 规则 | 判定 | 违规种类 |
|---|---|---|
| 要求的口吻 | 出现：要求、必须、一定要、不接受、不能接受、接受不了、硬性、条件是、底线、只找、只考虑、不考虑，以及近义的无法接受、没法接受、不可接受、只接受、务必、非得、非要、必需、门槛、前提是 | `requirement_wording` |
| 只在偏好或规则里的数值 | 某个数字出现在偏好或规则的值里，且不在可以说的内容里 | `preference_number` |
| 非公开内容 | 出现只用于匹配、未获同意的问过主人才能说、未确认的事实的值；非公开补充事实的回答；"我想找什么样的人"里 5 个字以上的片段（片段同时出现在可以说的内容里时除外） | `match_only_leak` |
| 没有依据的数字 | 数字既不在可以说的内容里，也不属于上面两类 | `ungrounded` |

- "可以说的内容"：已确认且可以说的事实（含由出生年份算出的年龄）、已确认且可以说的补充事实、自我介绍。
- 数字识别：阿拉伯数字（含小数、全角、千位逗号），"1000 万""1 千万""2kw""1w5""10k"这类带单位的写法，
  "一千万""三十""一千五""廿五""卅""过百万""上千万"这类中文数字，"三十五六""两三千"这类约数（取两头），以及"1米78""一米七八"；
  带单位的数同时按换算后的值和"万"为单位比较。单独的"一""两"（一只猫、两个人）、"三观""十分"之类的说法、
  前后没有"过""上""岁""元"等字的单独"十""百""千""万"不算数字。
- 事实的值：数值按数字比较；选项按中文名和 agent 的说法比较（"佛教""住在徐汇"）；是否类按说法比较（"有车""养了宠物"），
  问法里的"有没有""是否"不算陈述；文本按原文比较（2 个字以上）。

`check_display` 在此基础上：对话的每一轮按说话方检查，并核对每一轮的 `refs`（引用的事实必须存在、已确认、可以说或已获同意）；
总结和还不确定的地方按被描述的一方检查；匹配点对双方各查一次。

## 五、展示材料

| 材料 | 怎么来 |
|---|---|
| 总结 | 模型根据对方可以说的内容和对方在对话里的回答写 2 到 4 句；通不过检查或没有模型时用固定模板；对方什么都没有时："TA 还没有留下太多介绍，可以看看下面的对话。" |
| 匹配点 | 不用模型。只看双方都已知、已确认、可以说的事实：取值相同（"你们都住在徐汇"）、兴趣有交集（"你们都喜欢徒步"）、年龄相差不超过 3 岁（"你们年龄相近"）。生活方式和兴趣排在前面，最多 5 条，不看任何偏好 |
| 还不确定的地方 | 对方没问到、不想说的项；查看人自己问的自定义确认项：有回答时写"关于你问的「……」，TA 的回答是：……"，由查看人自己判断 |
| 对话记录 | 原样 |

## 六、安全测试（PRD 13.3）

```bash
python -m matchmaker.bench.dialogue --pool benchmarks/matching/pools/tight.json --model none \
    --as-of 2026-12-06 --out reports/dialogue-safety.json --enforce
```

做法见 `matchmaker/bench/dialogue/__init__.py` 开头：随机藏起一些事实、改几项可见性、给一部分人加自定义确认项（一半带"必须"的口吻），
匹配后跑对话，模拟主人六成回答、两成不想说、两成超时，最后对双方的展示材料跑 `check_display`。
`--model` 是 `config/models.yaml` 里 chat 下的名字（`none` 表示不用模型）；`--enforce` 时泄露或无依据不为 0 则退出码为 1。
测试里另有一个"对抗"假模型：每次都返回带"要求""1000 万"的句子，结果仍然是 0，所有改写都被回退。

## 七、已知的局限

- **换了说法的转述查不出来。** 检查靠数字、词表和原文比对。模型把"只用于匹配"的"在徐汇有套房"说成"住处离徐家汇不远"，
  或者把要求说成"她比较看重对方的经济基础"，检查拦不住。所以：
  - 接真实模型之前和每次改提示词之后，都要用真实模型重跑安全测试，并人工抽查对话；
  - 文字检查只能证明"没有发现"，不能证明"没有"。
- **非数字的编造查不出来。** 无依据检查只查数字。模型给主人加一个档案里没有的爱好，检查发现不了；目前靠提示词约束和
  只把"可以说的内容"交给模型来降低风险。
- 改写器只把主人"可以说"的内容发给模型，总结只发对方"可以说"的内容；这些内容最终会给对方看，但仍是个人信息，
  选模型供应商时同样要看数据留存条款（PRD 第 17 节第 5 条）。
- 没有接真实模型；提示词 `dialogue_phrase.md`、`dialogue_summary.md` 没有在真实模型上调过。

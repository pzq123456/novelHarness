# 模拟报告 · 青云坊市（拍卖之后）

## 第 1 章 · 青云坊市

- Tick：0 — 2
- 场景目标：拍卖会上的筑基丹争夺：谁能在有限灵石内胜出；当前张力：筑基丹 被 2 名修士争夺
- 事件数：10

### Director 决策

| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |
| --- | --- | --- | --- | --- |
| 0 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 李天明 与 林渊 关系紧张（-20） | 无 | 检测到 2 项张力；激活 li_tianming, lin_yuan, su_yue；本轮不注入新事件 |
| 1 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 李天明 与 林渊 关系紧张（-20） | 无 | 检测到 2 项张力；激活 li_tianming, lin_yuan, su_yue；本轮不注入新事件 |
| 2 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 李天明 与 林渊 关系紧张（-20） | 无 | 检测到 2 项张力；激活 li_tianming, lin_yuan, su_yue；本轮不注入新事件 |

### 客观事件

| seq | time | type | actor | payload |
| --- | --- | --- | --- | --- |
| 1 | 0 | BidPlaced | li_tianming | {'item_id': 'foundation_pill', 'amount': 100} |
| 2 | 0 | ActionRejected | lin_yuan | {'action_type': 'bid', 'reason': '出价未超过当前最高价 100'} |
| 3 | 0 | DialogueSpoken | su_yue | {'listener_id': 'lin_yuan'} |
| 4 | 1 | ObservationMade | li_tianming | {'observed_id': 'foundation_pill'} |
| 5 | 1 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 6 | 1 | DialogueSpoken | su_yue | {'listener_id': 'lin_yuan'} |
| 7 | 2 | ObservationMade | li_tianming | {'observed_id': 'lin_yuan'} |
| 8 | 2 | BidPlaced | lin_yuan | {'item_id': 'foundation_pill', 'amount': 110} |
| 9 | 2 | DialogueSpoken | su_yue | {'listener_id': 'lin_yuan'} |
| 10 | 2 | AuctionSettled | lin_yuan | {'item_id': 'foundation_pill', 'winner_id': 'lin_yuan', 'seller_id': 'market_vendor', 'pri |

### 角色决策与校验

| Tick | 角色 | 意图 | 校验 | 拒绝原因 |
| --- | --- | --- | --- | --- |
| 0 | li_tianming | bid / foundation_pill / 100 | accepted | - |
| 0 | lin_yuan | bid / foundation_pill / 100 | rejected | 出价未超过当前最高价 100 |
| 0 | su_yue | talk / lin_yuan | accepted | - |
| 1 | li_tianming | observe / foundation_pill | accepted | - |
| 1 | lin_yuan | talk / su_yue | accepted | - |
| 1 | su_yue | talk / lin_yuan | accepted | - |
| 2 | li_tianming | observe / lin_yuan | accepted | - |
| 2 | lin_yuan | bid / foundation_pill / 110 | accepted | - |
| 2 | su_yue | talk / lin_yuan | accepted | - |

## 第 2 章 · 落槌之后

- Tick：3 — 5
- 场景目标：拍卖落槌后，丹药来源的疑云在坊市扩散；当前张力：筑基丹 被 2 名修士争夺
- 事件数：10

### Director 决策

| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |
| --- | --- | --- | --- | --- |
| 3 | lin_yuan, li_tianming, su_yue | 筑基丹 被 2 名修士争夺, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | rumor | 检测到 3 项张力；激活 lin_yuan, li_tianming, su_yue；触发剧情机会 rumor |
| 4 | lin_yuan, li_tianming, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | rumor | 检测到 6 项张力；激活 lin_yuan, li_tianming, su_yue；触发剧情机会 rumor |
| 5 | lin_yuan, li_tianming, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | rumor | 检测到 6 项张力；激活 lin_yuan, li_tianming, su_yue；触发剧情机会 rumor |

### 客观事件

| seq | time | type | actor | payload |
| --- | --- | --- | --- | --- |
| 11 | 3 | RumorSpread | - | {'text': '坊市里悄悄传开：那枚筑基丹的来路并不干净', 'public_belief': '筑基丹来路存疑'} |
| 12 | 3 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 13 | 3 | DialogueSpoken | li_tianming | {'listener_id': 'lin_yuan'} |
| 14 | 3 | ObservationMade | su_yue | {'observed_id': 'foundation_pill'} |
| 15 | 4 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 16 | 4 | DialogueSpoken | li_tianming | {'listener_id': 'lin_yuan'} |
| 17 | 4 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 18 | 5 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 19 | 5 | DialogueSpoken | li_tianming | {'listener_id': 'lin_yuan'} |
| 20 | 5 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |

### 角色决策与校验

| Tick | 角色 | 意图 | 校验 | 拒绝原因 |
| --- | --- | --- | --- | --- |
| 3 | li_tianming | talk / lin_yuan | accepted | - |
| 3 | lin_yuan | talk / su_yue | accepted | - |
| 3 | su_yue | observe / foundation_pill | accepted | - |
| 4 | li_tianming | talk / lin_yuan | accepted | - |
| 4 | lin_yuan | talk / su_yue | accepted | - |
| 4 | su_yue | talk / li_tianming | accepted | - |
| 5 | li_tianming | talk / lin_yuan | accepted | - |
| 5 | lin_yuan | talk / su_yue | accepted | - |
| 5 | su_yue | talk / li_tianming | accepted | - |

## 第 3 章 · 丹纹

- Tick：6 — 8
- 场景目标：验货结果让丹药价值与彼此信任同时动摇；当前张力：筑基丹 被 2 名修士争夺
- 事件数：10

### Director 决策

| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |
| --- | --- | --- | --- | --- |
| 6 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | appraisal | 检测到 6 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 appraisal |
| 7 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | appraisal | 检测到 6 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 appraisal |
| 8 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20）, 李天明 对 林渊 的敌意出现新动向 | appraisal | 检测到 6 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 appraisal |

### 客观事件

| seq | time | type | actor | payload |
| --- | --- | --- | --- | --- |
| 21 | 6 | AppraisalResult | - | {'item_id': 'foundation_pill', 'verdict': '来源存疑，药力不稳', 'public_belief': '验货结果：丹药来源存疑'} |
| 22 | 6 | ObservationMade | li_tianming | {'observed_id': 'foundation_pill'} |
| 23 | 6 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 24 | 6 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 25 | 7 | ObservationMade | li_tianming | {'observed_id': 'foundation_pill'} |
| 26 | 7 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 27 | 7 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 28 | 8 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 29 | 8 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 30 | 8 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |

### 角色决策与校验

| Tick | 角色 | 意图 | 校验 | 拒绝原因 |
| --- | --- | --- | --- | --- |
| 6 | li_tianming | observe / foundation_pill | accepted | - |
| 6 | lin_yuan | talk / su_yue | accepted | - |
| 6 | su_yue | talk / li_tianming | accepted | - |
| 7 | li_tianming | observe / foundation_pill | accepted | - |
| 7 | lin_yuan | talk / su_yue | accepted | - |
| 7 | su_yue | talk / li_tianming | accepted | - |
| 8 | li_tianming | talk / su_yue | accepted | - |
| 8 | lin_yuan | talk / su_yue | accepted | - |
| 8 | su_yue | talk / li_tianming | accepted | - |

## 第 4 章 · 空摊

- Tick：9 — 11
- 场景目标：卖家失踪，三人各怀心思试探利益交换；当前张力：筑基丹 被 2 名修士争夺
- 事件数：10

### Director 决策

| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |
| --- | --- | --- | --- | --- |
| 9 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | vendor_missing | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 vendor_missing |
| 10 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | vendor_missing | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 vendor_missing |
| 11 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | vendor_missing | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 vendor_missing |

### 客观事件

| seq | time | type | actor | payload |
| --- | --- | --- | --- | --- |
| 31 | 9 | VendorMissing | - | {'text': '拍卖卖家一夜之间不见踪影', 'public_belief': '卖家失踪'} |
| 32 | 9 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 33 | 9 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 34 | 9 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 35 | 10 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 36 | 10 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 37 | 10 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 38 | 11 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 39 | 11 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 40 | 11 | DialogueSpoken | su_yue | {'listener_id': 'lin_yuan'} |

### 角色决策与校验

| Tick | 角色 | 意图 | 校验 | 拒绝原因 |
| --- | --- | --- | --- | --- |
| 9 | li_tianming | talk / su_yue | accepted | - |
| 9 | lin_yuan | talk / su_yue | accepted | - |
| 9 | su_yue | talk / li_tianming | accepted | - |
| 10 | li_tianming | talk / su_yue | accepted | - |
| 10 | lin_yuan | talk / su_yue | accepted | - |
| 10 | su_yue | talk / li_tianming | accepted | - |
| 11 | li_tianming | talk / su_yue | accepted | - |
| 11 | lin_yuan | talk / su_yue | accepted | - |
| 11 | su_yue | talk / lin_yuan | accepted | - |

## 第 5 章 · 残纸压痕

- Tick：12 — 14
- 场景目标：秘密摊牌，旧日关系在对抗中重新结算；当前张力：筑基丹 被 2 名修士争夺
- 事件数：10

### Director 决策

| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |
| --- | --- | --- | --- | --- |
| 12 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | secret_revealed | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 secret_revealed |
| 13 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | secret_revealed | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 secret_revealed |
| 14 | li_tianming, lin_yuan, su_yue | 筑基丹 被 2 名修士争夺, 林渊 掌握的秘密与在场人物相关, 苏月 掌握的秘密与在场人物相关, 李天明 掌握的秘密与在场人物相关, 李天明 与 林渊 关系紧张（-20） | secret_revealed | 检测到 5 项张力；激活 li_tianming, lin_yuan, su_yue；触发剧情机会 secret_revealed |

### 客观事件

| seq | time | type | actor | payload |
| --- | --- | --- | --- | --- |
| 41 | 12 | SecretRevealed | su_yue | {'text': '苏月当众说出：卖家与李天明暗中往来', 'public_belief': '卖家与李天明有勾连'} |
| 42 | 12 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 43 | 12 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 44 | 12 | DialogueSpoken | su_yue | {'listener_id': 'lin_yuan'} |
| 45 | 13 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 46 | 13 | DialogueSpoken | lin_yuan | {'listener_id': 'su_yue'} |
| 47 | 13 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |
| 48 | 14 | DialogueSpoken | li_tianming | {'listener_id': 'su_yue'} |
| 49 | 14 | ObservationMade | lin_yuan | {'observed_id': 'li_tianming'} |
| 50 | 14 | DialogueSpoken | su_yue | {'listener_id': 'li_tianming'} |

### 角色决策与校验

| Tick | 角色 | 意图 | 校验 | 拒绝原因 |
| --- | --- | --- | --- | --- |
| 12 | li_tianming | talk / su_yue | accepted | - |
| 12 | lin_yuan | talk / su_yue | accepted | - |
| 12 | su_yue | talk / lin_yuan | accepted | - |
| 13 | li_tianming | talk / su_yue | accepted | - |
| 13 | lin_yuan | talk / su_yue | accepted | - |
| 13 | su_yue | talk / li_tianming | accepted | - |
| 14 | li_tianming | talk / su_yue | accepted | - |
| 14 | lin_yuan | observe / li_tianming | accepted | - |
| 14 | su_yue | talk / li_tianming | accepted | - |

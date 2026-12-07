# 五个音乐智能体项目怎样改变阿卡贝拉编曲流程

这次调查围绕一个排练问题展开。歌手说「第 77–85 小节这句女高唱起来很别扭」时，系统能否找到原始动机，说明为什么写成这样，让人只重听这一句，并保住已经满意的和声与伴唱？我逐项读了五个上游项目的流程、关键脚本和测试，在本机验证了可运行的部分，并在《Everytime You Kissed Me》的 198 小节工作谱上做了对照。

## 五份项目各自解决了什么

### kiri603 · 先查音符在哪一步消失

这是对本项目的扒谱环节最直接的参考。它把一颗音从分轨、音高检测、量化、乐器适配一路追到记谱。吉他谱中一个八度的移位，可能来自指板制约，也可能来自识谱器的八度错误。定位损失需要录音中的绝对音高、独立起音和谱上的实际发音三份记录。它还要求预先指定要检查的范围，否则只复核已经写出来的音，很容易遗漏一整条消失的旋律。本机运行了上游证据、节奏与保真三个测试模块，46 项通过。[逐音复核方法](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/transcription-fidelity.md) · [独立起音与频谱脚本](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/scripts/transcription_evidence.py) · [可演奏性与编配](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/arranging.md)

在人声系统中，相应的约束是乐句的音区、连续发音时间、音节、换气和两边的入口。新流程允许编曲前写下「在哪几小节、听哪一层、要回答什么」。每层分别记录观测到的音、来源明确的静默和证据空白。另一路分析直接在原混音上找频谱瞬态，然后在起音前后比较基频与泛音的能量变化。它不读取既有音符或和弦，也不把候选绑定到歌手。这样一来，Demucs 与 BS-RoFormer 的结果即使都经过 Basic Pitch，仍有一份用不同方法得到的旁证。密集合奏、镲片、弱音和缓慢进入的元音仍会让它给出多解或漏检。[本地原混音分析](../vibacappella/acoustic_attacks.py) · [本曲九个听辨问题](../examples/eykm-listening-questions.json)

### jtydhr88 · 让段落意图真正管住后面的音

它的 ARR-SPEC 先描述曲式、动机、前景和配器，随后才进入渲染。织体与对位章节把两条线放在一起考察，分别看节奏疏密、纵向音程、进行方向以及最高点何时出现。这解释了为什么两条单独看还算合理的伴唱线，合起来却一直抢主唱。上游也给原创作曲规定了调外和弦和段长非对称等要求。为已有歌曲移编时，调性和曲式要服从录音，这类风格偏好适合留给作者选择。[整体编曲规格](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-workflow/SKILL.md) · [织体层次](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-texture-layering/SKILL.md) · [对位的四个观察角度](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-counterpoint/SKILL.md)

新流程让 LLM 写下段落前景、S/A/T 各自的分工、起落、低音处理、VP、密度和发展意图。后续小节实际继承这些参数，局部句子可覆盖它们。工作窗口优先避开已知旋律的延音，并检查前一段是否已有相同音程与起音间隔的材料。例如这首歌第 152–160 小节与第 16–24 小节的主唱资料连续匹配 30 个起音，整体上移半音。编曲者因而可以比较两次返回时谁在回应主唱。这个匹配只涵盖所给旋律资料，填词、伴唱或和声可以有各自的发展。你的人类谱在前奏让女高保持完整旋律、其他声部托住，在间奏又把运动线交给男高，这正是段落规划需要表达的选择。[段落与旋律再现](../vibacappella/form.py) · [动机发展参考](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-development/SKILL.md)

### bitwize · 把「想改什么」和「成品里出现什么」连起来

它的成品复核器会把制作意图拆成具体问题，例如某句歌词、速度要求或应当避开的乐器，并分别保存观察结果。编辑器先找父版本、核对修改范围，再决定局部编辑或整首翻做。它的状态文件也有明确的来源，可以从作品资料重建。这些做法对修改多轮的总谱尤其重要。修长笛的版本可以沿用前一次已接受的低音和主唱。[成品复核实现](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/servers/bitwize-music-server/handlers/take_check.py) · [父版本与修改范围](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/servers/bitwize-music-server/handlers/take_edit.py) · [状态来源](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/reference/state-schema.md)

本地每个候选记录父谱、证据版本、声部、小节范围和逐项编辑理由所需的信息。采纳时重新核对这些条件并保存选择理由。父谱或原曲证据改变后要针对新上下文试听。重复采纳同一个候选不会重复添加音符。新增一项扒谱问题只重新打开受影响的审校窗口，历史任务保留原来的分段方式。[候选与采纳](../vibacappella/takes.py) · [编曲与审校入口](../vibacappella/agent.py)

### AgriciDaniel · 把局部重做变成可以公平试听的实验

它的 repaint 在后端把音频和一段起止秒数交给 ACE-Step，返回新的渲染。可迁移的设计是限定修改位置，保留其他材料，比较几种处理。本地把范围细化到「哪些小节里的哪一位歌手」。上游另有自动排名接口，我拿现有全曲 MP3 检查时，CLAP、DNSMOS、SongEval、LLM 与综合分数均为空值。因此本地试听显示可核查的发音和音区，审美选择交给听者。[局部重做实现](https://github.com/AgriciDaniel/claude-music/blob/5aa0173a6b329e059568bef4253e2a62efe8b412/skills/claude-music/scripts/music_engine.py) · [排名接口的实际实现](https://github.com/AgriciDaniel/claude-music/blob/5aa0173a6b329e059568bef4253e2a62efe8b412/skills/claude-music/scripts/rank.py)

目前支持女高、女低或男高的一句。音区候选按整颗延音选择八度，连同进出这句的音程一起检查。节奏候选还可选取同一乐器、同音级的邻近起音，或让前音延续过弱的装饰音。明确的歌词、已标记动机、已有休止、和弦所需色彩以及跨边界延音受到保护。每个候选都和同一份六声部伴奏混合，采用统一增益。来回切换能保持播放位置，也可以随机隐去名称，先独听再听合奏。[候选总谱和试听生成](../vibacappella/audition.py)

### KaleLjl · 核对真正交给演唱者的文件

它把 MIDI、分析记录和渲染音频组织成同一组，并提供脚本读取实际的 MIDI 通道与 program change。这对于排练谱很实用。长笛轨能证明排练音轨用了长笛音色，原曲中是谁在演奏仍要回到录音辨认。我用上游脚本读取了已有的 EYKM 总谱 MIDI，Lead 和 SATB 播放成钢琴，VP 用打击通道，口哨用长笛。现在系统的日常导出也会重新读取成品 MIDI，检查轨名、通道、音色及实际音符，并附上清单。即使音高时值都正确，口哨误导出成钢琴也会被发现。[文件组织](https://github.com/KaleLjl/music-skill/blob/2ad5fd36d8a8ca838c1949c58b50744fcfe0a3f0/references/organize-midi-data-bundles.md) · [乐器读取脚本](https://github.com/KaleLjl/music-skill/blob/2ad5fd36d8a8ca838c1949c58b50744fcfe0a3f0/scripts/analyze_instruments.py) · [本地成品回读](../vibacappella/export.py)

## 拿这首歌验证了什么

198 小节沿用已有的 13 个段落标注。以四小节为单次工作的上限，源旋律的进入、收尾及跨小节延续得到 54 个编曲窗口。五个段落找到较早旋律的候选对应。原始资料没有命名段落的曲目会保留未标记状态，目前仍需补充可靠的曲式标注。下表中「双路匹配」指候选的绝对音高和起音都在两份分离结果中匹配。百分比无法衡量没被任何一路找到的音，两路也共享同一个 Basic Pitch 识谱器。

| 原曲位置 | 实际观测 | 对编曲的影响 |
| --- | --- | --- |
| 第 9 小节钢琴 | 原混音在 17.570、18.049、18.518 秒的首选音高依次为 G4、B4、D5。第一个瞬态比谱上的小节线早约 2.8 毫秒。 | 第一击如果严格按音频小节切开，会被归到第 8 小节末。现在小节线前后 30 毫秒内的观察可在两侧查到，实际秒数保留。以上三音仍须结合同窗钢琴轨辨认。 |
| 长笛间奏，第 44–59 小节 | 46 个长笛候选中，22 个双路匹配，24 个仍要辨认。 | 对着原曲和无主唱的伴奏逐句哼旋律，再定口哨的音、时值和收尾。 |
| 叠层无词人声，第 98–113 小节 | 34 个伴唱候选中，12 个双路匹配。 | 从一次进入跟到同一歌手的收尾，尤其要听交叠处。 |
| 器乐过渡与尾部 | 第 139–145 小节键盘候选 9/10 双路匹配，第 182–191 小节伴唱 1/5，第 192–198 小节键盘 18/24。 | 过渡先核对动机与低音落点。人声尾句和钢琴尾奏分别听，单独处理音色归属和句末留白。 |

原混音的能量分析还会在第 9 小节稍后给出其他候选。上表列的是与琶音次序相关的三次观察。它既能找回落在小节线边缘的起音，也会把其他乐器的变化列进来。试听页允许从每次观察的原始秒数开始重听。

### 女高第 77–85 小节

| 指标 | 现有编曲 | 调整音区 | 调整音区与起音 |
| --- | ---: | ---: | ---: |
| 实际起音 | 24 | 24 | 24 |
| 偏离八分音符网格的起音 | 11 | 11 | 9 |
| 高于本句首选上限 E5 的秒数 | 1.786 | 0.833 | 0.952 |
| 女高总发声秒数 | 11.667 | 11.667 | 11.667 |
| 女高与其他声部同时同音的秒数 | 0 | 0 | 0 |

两个候选都把第 77、81 小节各一个 F5 移低八度。节奏候选又把第 77 小节的一次起音稍后放，把第 84 小节的一次起音稍前放，各移一个十六分音符，都有该曲吉他分轨的起音候选可追溯。三版仍各有一次真正的十六分发音。节奏版让两个起音落回八分网格，音区版则让女高处在 E5 以上的时间更短。这里适合盲听决定偏好。其余六声部和片段之外的谱面已经逐项比对。每份九小节 MusicXML 与 MIDI 也都从成品读回核验。示例保留为候选，已发布的整曲版本仍可作为基准。

## 接下来最值得做的音乐工作

1. **先定一份小而可靠的参考。** 从长笛、叠层人声、桥段、器乐过渡、人声尾句与钢琴尾奏各选一个完整乐句。请编曲者在原曲时钟上听定起音、音高、保留到哪里以及乐器归属，允许标「暂时分不开」。随后可分别衡量漏音、多写的音、八度偏差和误认歌手。这样的样本才能验证换识谱器究竟有无收益。
2. **给内声部更多可选择的音乐写法。** 现有候选主要调整八度与发音。下一种应比较「主唱乐句从头托住」和「主唱收声后回答」，允许在主歌与再现之间移交动机。先用两次副歌作成对听审，记录歌手为何接受某一次分工，再决定哪些做法值得推广。
3. **用人声检验换气、衬词与调性连接。** 钢琴采样能听清音程与对齐，持续元音、辅音起音和真实换气的负担要用排练验证。第 144–146 小节可以比较直接进入新调、内声部共同音延续、低音提前暗示三种读法。先听原曲低音方向，保住和弦色彩，再判断哪种连接符合段落的情绪。

## 本地入口与验证范围

在 agent_system 目录调用。RUN 是已有分析与总谱的工作副本，OUTPUT 是新的试听目录。原曲复核页需要保留与其相对的原有分轨目录。独立的 MP3、MusicXML 和 MIDI 可以单独使用。

```sh
python -m vibacappella form RUN --targets examples/eykm-listening-questions.json
python -m vibacappella probe-attacks RUN ORIGINAL.flac
python -m vibacappella audition-line RUN OUTPUT --part Soprano --start 77 --end 85 --source-listening SOURCE_REVIEW_DIR
python -m vibacappella select-take RUN TAKE_ID --reason "Keep the shorter high-register exposure in this verse"
```

本曲实测目录可以直接打开女高试听和原曲复核。原曲页的九个小节按钮会定位到各自的问题，也可在同一时刻切换音轨。[女高三版并排试听](../../outputs/EYKM_Phrase_Workshop/index.html) · [原曲与分轨逐段复核](../../outputs/EYKM_Phrase_Workshop/source-listening.html)

前三条分别建立问题、提取独立观察、生成试听。最后一条才会采纳候选，编号在试听目录的 comparison.json 中。既有分轨、逐音比对及已接受扒谱的导入方式保存在前一轮的记录里。[原曲与扒谱复核流程](SOURCE_REVIEW.md)

本项目 81 项自动测试通过。试听页已在浏览器验证盲听、同位置切换、九个问题跳转及实际音频加载。另在工作副本采纳一次节奏候选，198 小节整谱结构检查通过，同一命令再次运行保持同一修订。

本次在真实工作谱上执行了原混音分析、乐句分段、局部候选、音频渲染与谱面回读。完整的四小节集成示例还走过编曲、独立审校、总谱和分谱导出。该示例使用脚本驱动工具调用。另用合成材料尝试了已配置的 Prime 接口，默认模型返回 HTTP 503，本曲旧配置里的 Flash 模型返回 HTTP 404。这次没有取得在线模型编曲结果。五个项目的链接均固定到实际调查的代码版本。

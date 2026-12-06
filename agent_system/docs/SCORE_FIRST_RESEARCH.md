# 阿卡贝拉编曲系统怎样先写谱、再演奏

研究对象是 `codex/recording-score-rebuild` 的 `0728cfd`，对照是用户提供的《Everytime you kissed me.mscz》。建议重写从录音候选到多声部乐谱的中间层。已有的分轨、原声复听、带来源的音高观测、冻结记录、MusicXML 导出和排练音色可以继续使用。换制谱引擎解决不了已经丢掉的声部。把当前整谱的 MusicXML 交给 MuseScore 4.7.5 重新演奏，七个声部的 1,625 个音全部在与项目 MIDI 相同的拍位、以相同音高进入。MuseScore 的实际发音长度较短，中位数为项目 MIDI 的 94.8%。[当前编曲流程](RECORDING_REDUCTION.md) · [冻结版本](VOCAL_GESTURE_EVALUATION.md)

## 人工谱和分支成品怎样组织同一句

两份谱都把同一条 C–B–A–B 内声写在各自的第 95–98 小节。人工谱让女高维持 D5，女中唱变化音，男高用 G3 数三拍，男低在强拍的 G2 和错开半拍的 D3 之间来回。系统让女高、女中相隔八度同唱 C–B–A–B，男低基本持续 G2。两种写法都交代了和声，人工谱还把维持脉动的任务分给了两个低声部。四小节内，女高、女中、男高、男低的新起音数，人工是 **1、6、12、15**，系统是 **4、4、2、1**。试听只取两份冻结谱的这四个声部，统一用钢琴、相同力度和增益，四分音符每分钟 120 拍。先听人工谱六秒，停 0.9 秒，再听系统谱六秒。段首从上小节延续的音保留原来的发音位置。[四小节对听](../../work/evaluation/score-first-study/satb-95-98.mp3)

| 全曲按谱面统计 | 人工 MSCZ | 上一份系统谱 | 分支当前谱 |
| --- | ---: | ---: | ---: |
| 小节数 | 195 | 195 | 194 |
| 女高 / 女中 / 男高 / 男低的独立起音 | 456 / 452 / 429 / 424 | 385 / 357 / 251 / 236 | 298 / 245 / 155 / 191 |
| 男高整小节休止 / 最长连续休止 | 4 / 1 | 35 / 17 | 58 / 17 |
| 四部伴唱中至少一人起音的不同拍位 | 817 | 653 | 405 |
| 其中一人独自进入 / 四人同时进入 | 352 / 176 | 296 / 56 | 147 / 67 |

同一拍位的和弦在一份声部里只算一人进入，跨小节延音计入发声，装饰小音符另计。人工谱的 VP 全曲留空，合唱比较只用 SATB。上述数字刻画写法，不能单独充当审美得分。上一版到当前版，平均同时发声的伴唱人数由 3.20 增至 3.52，但全组产生新起音的拍位少了 248 个。把四条线同时铺满与写出四人的分工，听起来有很大差别。[三份谱的测量](../../work/evaluation/score-first-study/frozen-scores.json) · [谱面统计工具](../tools/score_texture_profile.py)

转调处也有相似区别。人工谱进入四个升号的第 147 小节时，女高休止后进 E5，前一小节末男高 D4、男低 D3 都下行半音到 C♯，女中从 F♯4 上行到 G♯4。系统在自己的四升号入口，女高提前唱到并延续 A♭4，男低从 A2 到 C♯3，男高仍休止。前者可从每位歌手的上一音读出新调的到达，后者主要靠低音与上声部延音交代。全曲人工写了 10 处调号，系统写了 18 处调号或调式标记，均含开头。两谱的小节划分不同，一处额外的调号也可能只是记谱选择。[系统和声与声部实现](../vibacappella/vocal_score.py) · [独立对照采用的文件与指纹](../../work/evaluation/score-first-study/frozen-scores.json)

## 损失发生在哪一步

| 现象 | 实际代码和数据 |
| --- | --- |
| 音符过早定型 | 一个四分音符有 480 tick，但键盘候选先被按 120 tick 取整，交给编曲模型的每小节语法也只接受整数个十六分音符。模型能改和弦、改分工、写音型，连一个八分三连音的第二音都无法放到准确位置。人工口哨谱第 119 小节就有一组三连音，全曲另有 10 个装饰小音符。[录音候选分桶](../vibacappella/score_material.py) · [模型实际收到的写谱语法](../vibacappella/phrase_director.py) |
| 简化会误删真正的动机 | 对当前共用缩编器输入一拍四个等距、等强的不同高音，选最能保留细节的 `articulated`。高音单独输入保留 4/4，只加一个同时进入并持续的低音，高音变为 2/4。把整段移高五个半音，结果相同。代码用同拍有无其他声部起音判断是否为复音，再按半拍选代表音。这是已经知道正确音高后的确定性损失。[逐拍缩编规则](../vibacappella/vocal_gestures.py) |
| 验收从简化之后才开始数 | 四段器乐中的高线、内线、低线候选为 121 / 64 / 7 个事件，缩编选中 89 / 44 / 5 个。现有验收对选中的 138 个事件全部找到对应发声，也接受相符的延音覆盖。这个分母看不到前一阶段合并的 54 个事件。候选包括扫奏和可能的误检，不能据此认定 54 个都应由歌手重唱。独立原混音检测给出另一把尺，旧小节 1–6 的 28 组起音，与谱面在 110 毫秒内且至少一个音级吻合的从 24 组降至 16 组，两版各多 3 组。过渡段 140–147 的匹配从 42/43 降到 35/43，额外起音从 11 组降至零。[现有谱面验收](../vibacappella/vocal_score.py) · [新增的三阶段评估](../../work/evaluation/score-first-study/assessment.json) · [独立混音检测的漏检与多检](../../work/evaluation/vocal-gestures/keyboard-comparison.json) |
| 自由速度缺少全组合奏指示 | 分支已把原录音对齐与排练速度分开，也会保留异常长的释放。现行写谱路径先按检测的小节线确定总长度，再填格。`recording_clock` 主要按小节调整器乐区速度，`realize_score` 又把这条路径的每个乐句都记成 `anchored/measured`。歌手能见到速度数值，但“谁发出延长结束的提示、谁跟着谁进”没有专门的谱面对象。[原声对齐与排练速度](../vibacappella/rehearsal_clock.py) · [乐句与排练提示](../vibacappella/export.py) |
| 选稿机制偏爱长音 | 首稿 38 句里有 28 句 `held`、8 句 `lift`、2 句 `pulse`。备选生成器把每句统一改为 `held`，并将多音的自写回应缩成最长的一音。逐句复审选过 29 次备选，另有改写。终稿 38/38 句的伴唱方式均为 `held`。这个标签作用于伴唱衬底，键盘、VP 和显式写入的乐句仍可运动。末轮优先回看短音、弱位、跳进、女高休止与音高冲突，从指标里看不到一整句已消失的中声部。[备选写法与选稿指标](../vibacappella/gesture_review.py) · [末轮选段](../vibacappella/phrase_director.py) |
| 有调性估计，转调仍会生硬 | 系统已经用上下文和动态规划找调区，也专门处理持续低音上的挂留。实际配和弦时会联合选 SATB 的当下音高，成本包含与上一音的距离、交叉和和弦成员。这个选择看不到下一次强拍需要哪位歌手怎样到达。终稿的新 138 小节男低 G♭2 与主唱 G4 持续相撞，复核报告留有标记。这类情况需要回到原声，检验是否有意为之。[调区推断](../vibacappella/recording_harmony.py) · [逐段配音](../vibacappella/vocal_score.py) · [冻结后诊断](../../work/evaluation/vocal-gestures/pitch-conflicts.json) |

扒谱本身还有独立的误差。按历史留出的原录音时间窗重算，95 毫秒容差下，主唱 120 音中，上一版与当前版的起音均对齐 103 个，音高和起音都对为 94 → 93，漏音 26 → 27，多音 30 → 31。第一段口哨两版都是 20/25，均漏 5、多 4。此处真值来自原有独立标注。本次上传的 MSCZ 用于上面的谱面比较。原录音里的低音、乐器复调与编曲者新写的 SATB 各有不同的评判依据。[冻结运行及留出集](../../work/evaluation/vocal-gestures/frozen-comparison.json)

## 网上哪些项目值得借鉴

| 上游 | 能迁移到这个项目的做法与适用范围 |
| --- | --- |
| `deer/music.build` 的 MCP 与作曲 skill | Agent 按命名声部写入音名、时值、休止、延音和表情，能另选一段设置渐快渐慢，再读回总谱。它的 `VoiceLeadingRule` 直接检查单线跳进、增音程和重复，适合提供精确反馈。多声部在转调处的去向还需本项目自己求解。[作曲工具协议](https://github.com/deer/music.build/blob/5a783210c0e93684cb0907464ff0b97553320296/plugins/compose/skills/music-composition/SKILL.md) · [声部规则实现](https://github.com/deer/music.build/blob/5a783210c0e93684cb0907464ff0b97553320296/music-rules/src/main/java/build/music/rules/VoiceLeadingRule.java) |
| `jtydhr88/music-composition-skills` | 把前景、中景和背景分工，以及运动方向、峰值错位、节奏疏密写成编曲选择。可给每个乐句写出“哪条线在动、谁维持脉搏、谁留白”，再从成品检查它是否真的发生。这里给的是音乐工作方法，缺少录音逐音真值。[织体分层](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-texture-layering/SKILL.md) · [对位](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-counterpoint/SKILL.md) |
| `HugoOu/dsh-musescore-skills` | 它演示 Agent 写 MusicXML、MuseScore 产出原生谱和回放。在本机运行固定版本自检，9 项中 8 项通过，MSCZ、PDF、PNG、MIDI、MP3 均能生成。一项失败是本机插件在元数据 JSON 前写入启动日志。单独解析 JSON 对象能读到元数据。另实测上游小型写谱器拒绝 `1/3` 拍，所以应借鉴它的渲染回读流程，并保留本项目需要的有理数时值。[制谱 skill](https://github.com/HugoOu/dsh-musescore-skills/blob/0a7cbe2770900256770e09c0c7025ddf0b4a968e/skills/musescore-score/SKILL.md) · [时值实现](https://github.com/HugoOu/dsh-musescore-skills/blob/0a7cbe2770900256770e09c0c7025ddf0b4a968e/skills/musescore-score/scripts/mxml.py) |
| `kiri603/To-Sheet-Music-Skill` 与 YourMT3+ | 前者逐阶段追查音高、起音和素材去向，后者能从混音产生另一套分乐器及人声转录候选。适合在主唱重复字、长笛叠人声、键盘内线处交叉取证。两份分轨共用同一识音器时误差相关。YourMT3+ 作者也报告流行混音上的局限，能否提升本项目仍需本地盲测。[扒谱证据流程](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/transcription-fidelity.md) · [YourMT3+ 论文](https://arxiv.org/abs/2407.04822) |
| Rubato 与 Partitura | Rubato 同时表示书面节奏与演奏时间，验证对象是钢琴。Partitura 的对齐示例分别提供演奏与谱面音符的对应、秒与拍的映射。这是自由速度段可用的数据设计。七声部人声的效果需另测。[Rubato 研究与示例](https://nctamer.github.io/rubato-transcription/) · [Partitura 对齐示例](https://cpjku.github.io/partitura_tutorial/notebooks/02_alignment/Symbolic_Music_Alignment.html) |
| AccoMontage2 与 DeepBach | 前者在音符、乐句与全曲三个尺度评价和声，也把伴奏织体从和弦选择中独立出来。后者允许固定局部音符、节奏、终止位置，在周围声部条件下补写。可借鉴“先定到达点，再求几条线如何过去”。钢琴伴奏与巴赫众赞歌各自有风格边界。[AccoMontage2](https://arxiv.org/abs/2209.00353) · [DeepBach](https://arxiv.org/abs/1612.01010) |

## 下一版的写谱接口

1. **扒谱先产生有歧义的素材。** 每个候选保留原声秒数、起音与收音的不确定范围、绝对音高、声源和识别方法。当前高、中、低三条键盘线只在已判为器乐的段落提取，本曲共四段。应把主唱下面的持续器乐动机也送入候选池，让声部在主唱换气或句尾接走它。先连成可哼出的线，标出主题、重复音节、经过音或疑似扫奏。重复句允许移调匹配。编曲时每个重要动机都有去向，能追到保留、简化、交给另一人或省略的理由。主唱评估用绝对音高，移给歌手的器乐动机另计音程轮廓、节奏和允许的八度移动。[现行素材提取入口](../vibacappella/score_material.py)
2. **让模型写以拍为单位的乐句。** 音符的身份由声部、乐句、小节、拍内分数、书写时值和连音组确定。呼吸、延长、共同起音与指挥给拍可以被多个声部引用。为自由速度段同时提出两三种谱读法，例如同一拍内的琶音、明确节拍上的旋律、散板后听提示齐入。用多声部重音、低音落点、延音和下一句的进入一起选读法。冻结谱后，用保持时间先后顺序的分段映射把拍位连回录音秒数。排练可以选稳定速度或表现性速度，均演奏同一组音符。MusicXML 可表达连音比例和无固定拍号的段落。[MusicXML 连音比例](https://www.w3.org/2021/06/musicxml40/musicxml-reference/elements/time-modification/) · [自由拍号](https://www.w3.org/2021/06/musicxml40/musicxml-reference/elements/senza-misura/)
3. **以全组为单位写织体和转调。** 先在连续几个小节定前景、脉搏、持续音、应答与集体换气，再给歌手写线。一句可同时有活跃的低音、持续的高音和流动的内声。转调窗口从旧调最后的稳定和声延伸到新调第一次站稳。比较共同音、枢纽和弦、半音连接或原曲确有的直接转调。先锁有证据的旋律及到达低音，跨窗口联合搜索其余声部。检查实际音符能否唱出保持、准备、解决。主动休止和有意的平行八度都允许有音乐上的理由。
4. **候选之间真正改变分工。** 同一份素材可试写“内声唱动机、低声部刻画节拍”和“外声部接力、内声持续”等完整方案。评审同时拿到原声候选、已舍弃的动机、纵向起音关系和候选渲染。短音数、声部覆盖率、和弦音覆盖率各自只回答一个问题。终审保留一份能指出具体遗漏的意见，并把相关录音位置带回通用编曲器。原有音色、音域、逐声部回读和版本冻结机制可继续使用。

先用旧引擎作对照，在新乐句表示里打通旋律、长低音与一个运动内声的制谱和回读。随后接入从录音提出的多种拍节读法与素材去向，最后加入跨句配声与候选试听。每次改动都从原始录音生成全谱，冻结后才对照人工谱和旧稿。用另一首歌、移调和变速的相同动机检验能否泛化。

整曲验收时，应在相同录音窗口分声部报告起音命中、音高与起音联合命中、漏音和多音。对器乐主题同时报告简化前候选、保留的轮廓和误加的起音。给自由速度段加一项保持音高与节奏不变、只拉伸演奏时间的测试。转调听前后两句，分别检查低音目标、各声部准备与解决。织体做等响度盲听，让听者标出听到的动机、谁维持脉动、哪里需要指挥给拍，并允许选择原本就该留白的方案。多人同时进入的比例可以说明两个候选怎样不同。多声部转录也可参考 MV2H 分别评价音高、分声部、拍节、时值和和声的做法。[MV2H 评估方法](https://github.com/apmcleod/MV2H/blob/9af5e6e157ffd367968088de2c138d9525b6d909/README.md)

## 本机验证与复算

写了一条独立的两小节四声部练习，含一拍四个真实十六分音、一组三连音、低音长音，以及跨小节准备和解决的内声。music21 10.5.2 生成两份仅速度处理不同的 MusicXML，由 MuseScore 4.7.5 导入原生 MSCZ，再导回 MIDI 和 MusicXML。两版 MIDI 的 **22 个独立起音**逐一符合预写的声部、音高与拍位。原生谱往返后，合并延音线的书写时值逐个相同，三个三连音音符的 3:2 比例也保留。同一个第二小节入口从 **2.500 秒**变成 **3.237 秒**。实验验证了制谱与演奏的接口。真实录音里的拍节推断和重编后的听感仍要通过下一轮整曲盲测。[固定速度试听](../../work/evaluation/score-first-study/steady.mp3) · [伸缩速度试听](../../work/evaluation/score-first-study/rubato.mp3) · [可编辑练习谱](../../work/evaluation/score-first-study/rubato.mscz)

本次使用 `phrase-final-eykm` 和 `vocal-gesture-eykm` 两份已冻结全谱，两份都追溯到同一原始 FLAC，复用了从该录音分离出的波形。谱面统计直接读取本次附件的 MuseScore 临时导出。原生文件 SHA-256 为 `1bc2a25f60166489af6fb0acf8993c27b4ea24231d12bbe83a3c34c30d07820c`。历史留出集另有自己的指纹。结论基于代码、实谱、原录音已有独立测量和本机制谱实验。此次调研的模型调用费用为零。两份歌曲成品沿用各自的冻结版本。[对照数据](../../work/evaluation/score-first-study/frozen-scores.json) · [此前完整运行和模型用量](VOCAL_GESTURE_EVALUATION.md)

原有 `assess` 命令现会按高、内、低三线输出 `keyboard_events_by_stage`，分别给出缩编前候选、选中事件、总谱可核实的发声覆盖数。缺少该阶段证据的历史运行仍可使用。[评估入口](../vibacappella/assessment.py)

下列命令从 `agent_system` 运行。`ARTIST_MSCZ` 指向本次上传的人工谱。两份谱的声部顺序不同，分别指定四位伴唱的 ID。加 `--bars 95 98` 可复算试听段的起音数。谱面统计仅需 Python 标准库，末行的演奏实验另需 music21、mido 及 MuseScore 4。

```sh
scratch=$(mktemp -d)
"/Applications/MuseScore 4.app/Contents/MacOS/mscore" -o "$scratch/artist.musicxml" "$ARTIST_MSCZ"
python3 tools/score_texture_profile.py "$scratch/artist.musicxml" --parts P3 P4 P5 P6
python3 tools/score_texture_profile.py runs/vocal-gesture-eykm/exports/revision-00001-render-003/scores/Full_Score.musicxml --parts P2 P3 P4 P5
python3 -m vibacappella assess runs/phrase-final-eykm runs/vocal-gesture-eykm "$scratch/assessment.json"
python3 tools/score_clock_probe.py "$scratch/clock" --musescore "/Applications/MuseScore 4.app/Contents/MacOS/mscore"
```

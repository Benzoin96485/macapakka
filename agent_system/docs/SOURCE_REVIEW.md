# 从原录音到可唱的乐句

这套流程分别记录录音在什么时刻发出了什么音、编曲选择保留哪个乐句，以及每位歌手实际要起音几次。三份记录使用同一套小节与秒数映射。可以在编曲前核对扒谱，也可以对已有总谱做同一项检查。

## 分轨与扒谱

1. 保留原始录音和时间锚点。Demucs 的四轨或六轨提供人声、低音、打击与其他乐器的候选。六轨另有钢琴和吉他。BS-RoFormer 从同一个未经分离的原曲估计人声，原混音减去估计人声得到另一份伴奏。两套结果各自保留原始增益。
2. 在录音的四个位置，将同一模型的全部分轨相加，与原曲比较波形的时差和相关性。这能发现错录音或错位。BS 两轨能重建原曲是做差的结果，不能证明分离质量。
3. 对各候选分轨运行 Basic Pitch。用录音中的绝对 MIDI 音高和起音比对原有记录。起音容差为 120 ms，并要求两边的音至少有一段重合。同音只在持续段出现、相差一个八度、同一个检测被重复引用、未匹配到，都有各自的状态。同类原始记录中的单次检测只计一次起音。两份分轨使用相同识谱器，结果有共同的偏差。
4. 先对听原曲，再切换分轨。对额外检测核对旋律方向、音区与乐器特征。一个混合人声轨可以同时包含主唱、多个伴唱及泛音。“其他”轨和伴奏轨都可能含长笛。选中一个音的音高与认定是谁演奏它是两个判断。
5. 接受一段人工听辨的乐句时，记录分轨、候选 ID、替换的旧 ID 和听辨理由。长笛音另外记录音色归属置信度。系统产生新的录音证据文件，原始记录可回溯。重叠伴唱可作为多条 backing 候选接受，编配时交给不同的可用歌手。

## 在项目中使用

下列命令从 `agent_system/` 运行。分析环境可用 `python -m pip install -e '.[audio,bs-roformer]'` 安装 Python 依赖，另需可执行的 FFmpeg。BS-RoFormer 命令使用下方链接对应的模型实现、配置和权重。分轨与复核都在本地运行。

```sh
python -m vibacappella.separation_views original.flac work/bs-roformer \
  /path/to/Music-Source-Separation-Training /path/to/viperx-config.yaml \
  /path/to/trained-vocal-checkpoint.ckpt --device mps

python -m vibacappella review-audio runs/song original.flac outputs/song-review \
  --demucs /path/to/full-length-demucs-stems --bs-roformer work/bs-roformer \
  --render-dir /path/to/matching-score-export

python -m vibacappella fidelity runs/song --start 7 --end 10
python -m vibacappella accept-source runs/song selections.json revised-evidence.json
python -m vibacappella analyze original.flac --run-dir runs/song-revised --evidence revised-evidence.json
```

`review-audio` 接受任一套分轨。已有两套时可以比对两个版本。仅有录音分析结果时，省略 `--render-dir` 即可在写谱前使用。已有导出时，系统先核对总谱内容，再把旧版混音加入试听页。试听页能按任意小节范围循环；切换声轨时保留位置。代理可以用 `inspect_fidelity` 查询谱面与来源，用 `inspect_audio_candidates` 按分轨和小节查看额外检测。接受修订后，在新运行中用同一份录音与新的证据继续编曲。

`selections.json` 包含原有 `evidence_digest` 及 `phrases` 列表。每个乐句给出 `bars`（含首尾）、`layer`（flute、piano、guitar、bass、lead 或 backing）、`view`、`candidate_ids` 和 `listening_basis`；可用 `replace_ids` 明确替换同段同类来源。长笛还需填写此次听辨得到的 `instrument_confidence`。分轨起止时间和原始音高从检测记录中读取。每次分轨或识谱器变化都会改变缓存身份。

本次运行使用 ZFTurbo 实现及 Viperx ep317 人声权重，配置与检查点必须成对使用。项目的声部模型负责给音符提出候选，乐句取舍与歌手分工保留在编曲层。[预训练模型与对应配置](https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/a939b38dcf606c6e444aadacd133ef741e4df507/docs/pretrained_models.md) · [Viperx 配置](https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/a939b38dcf606c6e444aadacd133ef741e4df507/configs/viperx/model_bs_roformer_ep_317_sdr_12.9755.yaml)

## 为歌手取舍

- **钢琴前景。** 对裸露、等间隔、同向的短分解和弦，先挑出连续的源音，整组选择可唱的八度。动机中的新起音跨小节仍要听得到。来源不足或走向有多种解释时，保留候选供听审。这项自动识别目前覆盖单小节、三至五个起音的特定织体。
- **伴唱节奏。** 连奏背景可以指定一种乐器来源。钢琴、吉他同时有候选时，默认按乐句选其一。优先保留实际检测到的八分脉冲，避免先到的微小偏拍残片抢走主起音。歌词、已指定的前景和有意写出的节奏型另行处理。谱面审查分列独立十六分短音、偏拍进入或收声、长音拆写出的十六分连线。
- **女高音区。** 常规上限是实音 E5。需要较亮的高音时，用乐句字段 `soprano_highlight` 交代音色目的，可用音域仍至 A5。审查显示超出 E5 的小节、实际音高、唱了多少秒和例外说明。
- **调性衔接。** 有调号资料时，审查比较换调两侧的实际和弦、共同音、每位歌手的进出与休止。只有段落资料时，也能比较段落边界。需要连贯感时，`carry_common_tone` 可让一位伴唱把已有的和声支撑音延至下一小节的八分或四分时值。它逐段检查和弦相容、声部碰撞及换气。有意直切的段落可原样保留。
- **试听。** `compare-scores RUN revised-score.json example.mp3 --start A --end B` 调用与排练包相同的采样渲染器。两次演奏使用同一增益，先旧后新，中间留 0.8 秒。总谱的结构检查、原曲证据覆盖以及真人听审各自记录。

## 七份参考与采用的做法

| 参考 | 在本项目中的用途 |
| --- | --- |
| Demucs | 采用六轨作为乐器候选，保留原混音，专门复核实验性钢琴轨的串音。[模型说明](https://github.com/adefossez/demucs/blob/829d21890023800713e5dd231c67e43ecc06069b/README.md) |
| BS-RoFormer | 使用实际训练过的人声模型得到另一种分离结果。记录检查点、配置和输出文件的摘要。[架构与预训练实现入口](https://github.com/lucidrains/BS-RoFormer/blob/0f3717ff7b0528b6f866f16cc751985b0d926b08/README.md) |
| bitwize-music-studio | 用可编辑谱面记录意图，再单独检查最终回放里听得到的起音。两种输出进入同一套复核。[成品复核](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/skills/check-take/SKILL.md) · [谱面流程](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/reference/sheet-music/workflow.md) |
| KaleLjl | 将分轨名称、识谱候选和乐器归属分开记录。MIDI 播放音色不能证明录音用了该乐器。[音频转 MIDI 的局限](https://github.com/KaleLjl/music-skill/blob/2ad5fd36d8a8ca838c1949c58b50744fcfe0a3f0/references/audio-to-midi-limitations.md) |
| kiri603 | 保留原始观察、不同候选、已接受的扒谱和人声改编。分别比较绝对音高、真实起音和持续覆盖。[扒谱保真](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/transcription-fidelity.md) · [分轨对照](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/separation.md) |
| jtydhr88 | 在段落交界检查共同音和实际声部连接，以音色意图决定高音，以脉冲和发音决定节奏。[转调](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-modulation/SKILL.md) · [人声指导](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-vocal-direction/SKILL.md) |
| AgriciDaniel | 采用局部时间窗复核和轨道级检查。以同钟循环比较原曲、不同分轨与改编回放。[音轨分析](https://github.com/AgriciDaniel/claude-music/blob/5aa0173a6b329e059568bef4253e2a62efe8b412/skills/claude-music-analyze/SKILL.md) · [限定时间窗](https://github.com/AgriciDaniel/claude-music/blob/5aa0173a6b329e059568bef4253e2a62efe8b412/skills/claude-music-repaint/SKILL.md) |

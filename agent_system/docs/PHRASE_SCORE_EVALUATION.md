# EYKM 听审修订与整曲试听

两首作品都从原录音重新生成。EYKM 的听审基准是 195 小节的旧谱。人工谱和旧版只在候选总谱冻结后进入评估。所有修订都在共用编曲器中完成。排练录音里主唱与 SATB 用三角钢琴，口哨用长笛，VP 用鼓组。

| 作品 | 全曲 | 可编辑总谱 | 总谱与分谱 | 按小节对听 |
| --- | --- | --- | --- | --- |
| Everytime You Kissed Me | [MP3](../runs/phrase-final-eykm/exports/revision-00001/audio/Full_Mix.mp3) | [MusicXML](../runs/phrase-final-eykm/exports/revision-00001/scores/Full_Score.musicxml) | [总谱 PDF](../runs/phrase-final-eykm/exports/revision-00001/scores/Full_Score.pdf) · [各声部分谱](../runs/phrase-final-eykm/exports/revision-00001/scores/) | [原曲、初稿、定稿](../runs/phrase-final-eykm/exports/revision-00001/review.html) |
| How Far I’ll Go | [MP3](../runs/phrase-verified-how-far/exports/revision-00001/audio/Full_Mix.mp3) | [MusicXML](../runs/phrase-verified-how-far/exports/revision-00001/scores/Full_Score.musicxml) | [总谱 PDF](../runs/phrase-verified-how-far/exports/revision-00001/scores/Full_Score.pdf) · [各声部分谱](../runs/phrase-verified-how-far/exports/revision-00001/scores/) | [原曲、初稿、定稿](../runs/phrase-verified-how-far/exports/revision-00001/review.html) |

对听页以小节定位，同一位置可以切换原录音、这次编曲的初稿和定稿。下列片段另含听审过的历史版本，每段按**原录音 → 旧谱 → 本次总谱**顺序播放，按响度匹配。 [第 9–11 小节](../../work/evaluation/phrase-score/bars-009-011.mp3) · [第 18–20 小节](../../work/evaluation/phrase-score/bars-018-020.mp3) · [第 24–26 小节](../../work/evaluation/phrase-score/bars-024-026.mp3) · [第 41–44 小节](../../work/evaluation/phrase-score/bars-041-044.mp3) · [第 94–99 小节](../../work/evaluation/phrase-score/bars-094-099.mp3) · [第 145–149 小节](../../work/evaluation/phrase-score/bars-145-149.mp3) · [第 189–195 小节](../../work/evaluation/phrase-score/bars-189-195.mp3)

## 模型能决定什么

在同一套旧接口上，把选稿模型换成 Astra，36 句里有 21 句换了伴唱方案。主唱、和声标签和时间轴由原接口锁定。在另外一次去掉小节身份的和声辨读中，按当时的十题规则，Astra 得 7 题，GLM 得 1 题。那套评测把第 95 小节的变化范围设错，本次以人工谱第 95–98 小节及一条实际唱出的内声部核对。两次试验分别衡量模型的选稿和和声判断能力。[旧接口同素材换模型](../../work/evaluation/eykm-listening-review/astra-replay/model-comparison.json) · [原始和声小测](../../work/evaluation/eykm-listening-review/harmony-trial/comparison.json)

新接口把可改写的音符、声部和和声交给模型。它先分配整曲声部，再逐句扒谱，另做一次含上下文的和声复查，然后对照初稿实录波形与原录音复审。每项主唱改动须有对应的原始分轨或独立转录观测。持续低音上的内声部按原八度跨小节跟踪。局部音高、起音、响度和初稿的逐声部节奏测量传给 Astra，音频在本地分析和回放。[编曲工作流与五个参考项目](RECORDING_REDUCTION.md) · [实际模型改谱记录](../runs/phrase-final-eykm/exports/revision-00001/phrase-readback.json)

## 逐曲输入与独立验证

EYKM 使用原始 FLAC。第一轮独立做了 BS-RoFormer 和六轨 Demucs 分离，随后两轮复用这次分出的波形，重新分析并重编全部 195 小节。三轮使用同一份录音，指纹为 `cd778800ffa27af355596d968563eba26520a95cd367935b2f0952778505b2db`。How Far 使用自己的原录音及此前从该录音分出的 Demucs 音轨，独立生成 56 小节。它覆盖逐句编曲和二次审谱，EYKM 最后一轮又加入了跨小节原八度复核。How Far 缺少对齐的人工主唱参考，能核实总谱、分谱和整曲回放，主唱准确率尚无相同口径的数据。[EYKM 输入和输出凭据](../runs/phrase-final-eykm/exports/revision-00001/generation.json) · [How Far 凭据](../runs/phrase-verified-how-far/exports/revision-00001/generation.json)

独立回归用另外两组调、速度和自制录音，验证密集钢琴顶声、内声和低音的起音，主唱错音与真重复音节，两路声源中的跨小节内声部以及四声部谱上实际唱出的解决。主动破坏测试谱的内声部或抽掉录音中第二路旁证时，验收会报错。六个历史运行使用各自冻结的决定重放，六份总谱的指纹均与原件一致。[音频与跨调测试](../tests/test_phrase_reading.py)

## EYKM 的 16 条听审意见

小节号沿用收到反馈的旧总谱。下表读取冻结的总谱，以及由它导出的 MusicXML、MIDI 和音频。涉及钢琴的比例按独立检测到的起音组计数，允许 110 毫秒误差，并要求至少一个音级相符。和弦内奏出多少音、音区与声部走向是否完整，需另外核对。[逐声部结果](../../work/evaluation/phrase-score/feedback-details.json) · [总谱和 MIDI 复核](../../work/evaluation/phrase-score/score-checks.json) · [原曲瞬态与钢琴分轨的独立对照](../../work/evaluation/phrase-score/keyboard-comparison.json)

| # | 位置 | 导出谱上的结果 |
| --- | --- | --- |
| 1 | 前奏、主唱前琶音、尾声 | 第 1–6 小节在原混音可测的 28 组起音中从 10 组升到 24 组。第 7–9 小节仍只覆盖钢琴分轨的 1/3 组。第 10 小节旧谱完全漏写，现有四个分配给歌手的音、三处起音，覆盖钢琴的 3/4 组。第 189–195 小节覆盖钢琴的 17/26 组，旧谱为 5/26。新版仍有 12 组谱上起音未在该钢琴检测中配对。 |
| 2 | 速度 | 第 1–9 小节的 MIDI 速度从 26 条、每分钟 33.35–141.71 拍变成 5 条、99.1–114.9 拍。第 11–188 小节从 534 条变为一个四分音符速度 126.2。排练拍速由乐段控制，复听仍可回到原录音时间。 |
| 3 | 12、16、20、149 | 前三处整小节均为 Gm。第 149 小节整小节为 G♯m，第 27–28 小节为 Fm–Cm。 |
| 4 | 18、33–34 | 第 18 小节前两拍为 E♭，第三拍仍误转 Gm。第 33 小节为 D♭–E♭7，第 34 小节为 A♭–Cm。第 33–34 小节持续 A♭ 的要求未达到。 |
| 5 | 男低音域 | 旧谱有 14 次起音低于 F2，最低 C2。新版最低 F2，低于 F2 的起音为零。 |
| 6 | 19、35–38、170–171 主唱 | 对齐人工谱的起音与音高联合命中分别为 2/4、11/13、1/5。三处与旧谱相同。第 19 小节单计起音从 4/4 降到 3/4。[35–38 对听](../../work/evaluation/phrase-score/bars-035-038.mp3) · [170–171 对听](../../work/evaluation/phrase-score/bars-170-171.mp3) |
| 7 | 挂留的准备与解决 | 第 25 小节从 Csus4 入，第三拍多写了 Csus2，第 26 小节才到 C。第 41→42 和 59→60 小节均为 Fsus4→F。第 95–98 小节按每小节一个和弦完成 Gsus4–G–Gsus2–G。女中实唱 C4–B3–A3–B3，每个音都占足一整小节，低音保持 G2，在第 96 小节末留了呼吸。人工谱同一内声部高一个八度。[四小节原谱、旧谱与新版测量](../../work/evaluation/phrase-score/artist-passages.json) |
| 8 | 28 男低 | Cm 上男低两次起音都是 C3，三拍均有根音。 |
| 9 | 女声长期休止、第 42 小节 | 主唱进来后，旧谱女高第 82 小节、女中第 42 小节才出现。新版分别在第 12、18 小节进入。第 42 小节女中整小节唱 A4。 |
| 10 | VP | 3/4 拍里，第 42–43、82–94、106–117、120–132 小节各自稳定复用同一型，落在第 1 拍、第 2 拍后半、第 3 拍。第 177–182 小节改用三次整拍。五段的 138 个起音都在检测鼓点的 80 毫秒内。旧谱在这项距离上也全部命中，可听差异在于拍型能否辨认。新版前四段共用同一个型，段落间仍缺变化。[82–85 对听](../../work/evaluation/phrase-score/bars-082-085.mp3) |
| 11 | 44 口哨 | 口哨整小节休止。整曲口哨的漏音与多音另见下表。 |
| 12 | 18 男高、56 ATB | 四处各有一个十六分休止，现已全部消失。 |
| 13 | 53–55、136–137 男低；162–163 男高男低 | 第 53–55 小节男低每小节在第一拍起一次。第 136–137 小节仅在 136 第一拍起音。第 162–163 小节男高在 162 第 1、2 拍和 163 第 1 拍进入，男低只在 162 第一拍起音。[53–56 对听](../../work/evaluation/phrase-score/bars-053-056.mp3) · [162–163 对听](../../work/evaluation/phrase-score/bars-162-163.mp3) |
| 14 | 106 女中 | 跨到该小节附近的女中为 D4–C4–D4–F4，最大相邻距离为小三度。[105–107 对听](../../work/evaluation/phrase-score/bars-105-107.mp3) |
| 15 | 140–147 钢琴桥段与转调 | 八小节覆盖钢琴分轨 9/9 组，旧谱为 1/9。最要紧的 146–147 小节覆盖 6/6 组，旧谱为 0/6。原混音另检出 12 组瞬态，新谱配对 11 组并多出 7 组谱上起音。谱面第 146 小节 E♭m，第 147 小节 Asus4–A，第 148 小节换四升号、C♯m。拾回钢琴轮廓有实证，过门的低音和功能是否把转调写准，仍需听审。 |
| 16 | 157 女高 | 第 155–158 小节女高连续休止。旧谱第 157 小节孤立的两次起音已消失。[155–158 对听](../../work/evaluation/phrase-score/bars-155-158.mp3) |

## 主唱自检的收益和边界

同一份 120 音人工主唱参考，起音容差为 95 毫秒。音高按实际 MIDI 音高比较。漏音与多音均按音高、起音同时匹配的一对一结果计数。错音是起音能对齐、音高不同的子集。本次分三轮全曲生成，三次冻结后分别复查这组题，第二、三轮的改动已参考前轮结果。这组数字适合比较对已知问题的修复。独立移调和变速测试另用自制录音。[旧谱和本版逐项对照](../../work/evaluation/phrase-score/eykm-final.json) · [第一轮](../../work/evaluation/phrase-score/eykm-first.json) · [第二轮](../../work/evaluation/phrase-score/second/eykm.json)

| 版本 | 音高和起音均对 / 120 | 起音对 / 120 | 漏音 | 多音 | 已对齐起音中的错音 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 听审过的旧谱 | 92 | 102 | 28 | 33 | 10 |
| 第一次整曲重编 | 83 | 93 | 37 | 36 | 10 |
| 增加两路起音旁证 | 93 | 103 | 27 | 32 | 10 |
| 本版 | **94** | **103** | **26** | **30** | **9** |

人工谱主唱全曲 324 个起音，忽略时间、仅比对印谱音高顺序时，旧谱匹配 281 个，本版 286 个。口哨留出段共 25 音，新旧均为 20 音的音高和起音同时命中，均漏 5 音，多音从 3 增为 4。全曲和声仍有 319 处带待核标记。排练工作量检查还标出了两处过长乐句。

Astra 在本版 EYKM 对 36 句做 18 组写谱后复核，提交了 65 处小节替换和 13 次声部分工调整。共用的终检另核实 器乐转写所选的 121 个顶声、64 个内声和 7 个低声起音均实际发声。原录音中检出的跨小节内声有两个乐段、共 10 小节，在录音的第二路视图、印出的和弦和指定歌手上均复核通过。入选起音覆盖率和完整钢琴转录准确率是两种不同的测量。[跨小节声部与录音一致性](../../work/evaluation/phrase-score/final-acoustic-audit.json)

## 文件与费用

两首各有 1 份总谱与 7 份分谱的 PDF、MusicXML、MIDI，以及 16 条整曲音轨（含单声部、声部突出和去主唱版）。EYKM 总谱 22 页，完整 MP3 长 4:42；How Far 总谱 11 页，完整 MP3 长 2:44。PDF 已逐页渲染，MusicXML 和 MIDI 已与冻结乐谱逐音符核对，浏览器已实际切换三种回放。部分休止较长的分谱上和弦标记较密。[EYKM 文件清单](../runs/phrase-final-eykm/exports/revision-00001/manifest.json) · [How Far 文件清单](../runs/phrase-verified-how-far/exports/revision-00001/manifest.json)

五次全曲运行使用 Prime 的 `openai/gpt-6.2-astra`。按服务端报账，EYKM 三轮分别为 $5.29、$5.88、$6.49，How Far 两轮为 $5.13、$2.20，合计 $24.99。EYKM 本版为 132 次请求、704,618 tokens。回放、出谱及冻结后的人工谱比对使用本地工具。[EYKM 历史听审版](../runs/lead-reviewed-eykm/exports/revision-00001-render-003/review.html) · [How Far 历史听审版](../runs/verified-lead-how-far/exports/revision-00001-render-003/review.html)

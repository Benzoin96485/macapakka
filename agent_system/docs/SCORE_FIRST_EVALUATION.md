# 《Everytime You Kissed Me》七声部重编

本版共 194 小节，26 页。可编辑总谱和整曲试听分别是同一份 MuseScore 文件和它的原生回放。排练包另含七份分谱、每个声部各一条突出音轨，以及可离线打开的四段对听。[MuseScore 总谱][native] · [总谱 PDF][pdf] · [整曲试听][mp3] · [四段对听][listen] · [排练包][bundle]

## 四处可以直接对听的地方

| 原录音时间 | 谱上的写法 |
| --- | --- |
| 0:07–0:20 | 第 6 小节七份分谱同时进入自由速度，第 11 小节同时回到原速。速度由同一条指挥拍控制。引子中仍写有每分钟 137 拍到 33 拍的大幅变化。 |
| 1:45–1:57 | 第 73 小节由男高接钢琴短句，第 78 小节换女中。全曲有六处这类从主唱或口哨后方提取的应答。 |
| 2:50–2:58 | 人工谱第 119 小节将 C6、B5、G5 写在同一拍的三连音里。新版写了两个 E5，G5 更晚才到。此处的旋律和节奏都值得回听。 |
| 3:30–3:40 | 约 3:33 转入升 C 小调。新版女中从 F♯4 走到 E4，男低从 A2 走到 C♯3。人工谱男低从 D3 下行半音到 C♯3，男高也从 D 下行到 C♯。 |

对听页可以在原录音、重编前、第二稿和人工谱之间切换。系统两版的片段使用同一组采样和增益。人工谱由 MuseScore 直接播放，再用原录音的和声变化近似对齐。单独检验了四段的旋律或低音起音。[四段对听][listen]

## 素材与织体

| 全曲指标 | 重编前 | 第一稿 | 第二稿 | 人工谱 |
| --- | ---: | ---: | ---: | ---: |
| 女高整小节休止 | 5 | 75 | 12 | 6 |
| 女中整小节休止 | 2 | 80 | 3 | 8 |
| 男高整小节休止 | 58 | 20 | 24 | 4 |
| 男低整小节休止 | 0 | 0 | 0 | 4 |
| 四个伴唱声部同一位置一起起音 | 67 | 25 | 100 | 176 |

三份系统谱各有 194 个小节，人工谱文件有 195 个。表中起音按各自谱面的拍位统计，连音线延续排除在外。旧版男高最长连续休止 17 小节，第二稿缩至 9 小节，人工谱最长 1 小节。[逐声部统计][metrics]

在钢琴露出的段落，旧版辨出 192 个候选起音，138 个进入总谱。第二稿辨出 189 个，谱上能追溯到 158 个，其中高线 100 个、内声部 52 个、低音 6 个。伴唱声部合计有 29 个独立发声的十六分短音，旧版为 3 个。算上主唱、口哨与四部伴唱，至少两个声部唱同一音高的时间从 25.3 秒升至 44.2 秒。短音的咬字和同音重叠仍需排练判断。[素材、音程与节奏统计][metrics]

## 扒谱核对

沿用同一批事先留出的录音片段，允许起音偏差 95 毫秒。下表的漏音和多音按“音高与起音同时匹配”计算，音高唱错也可能产生一漏一多。四个伴唱声部用的是创作性编配，只比较谱面织体。[同窗口逐项结果][metrics]

| 声部与版本 | 参考音数 | 起音吻合 | 音高与起音同时吻合 | 漏音 | 多音 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 主唱，重编前 | 120 | 103 | 93 | 27 | 31 |
| 主唱，第二稿 | 120 | 103 | 94 | 26 | 30 |
| 口哨，重编前 | 25 | 20 | 20 | 5 | 4 |
| 口哨，第二稿 | 25 | 20 | 20 | 5 | 4 |

人工谱的口哨另有十个装饰音和一组三连音，第二稿均未写出。全曲标记的调号也仍较频繁，计入开头，新版标了 17 处，人工谱标了 10 处。[人工谱与系统谱对照][metrics]

## 生成与回放

两稿均重新分析同一份原始 FLAC，沿用了这份录音已经分离的人声与乐器波形。节拍、音符候选、和声与全曲七个声部各自重新生成。旧版及上传的人工谱只在各稿定稿之后用于评估。第一稿用了 GLM-5.4 和 Astra，Prime 回执 4.95292114 美元。第二稿用了 Astra，79 次请求合计 3.94283724 美元。[第一稿生成记录][firstgen] · [第二稿生成记录][gen]

MuseScore 重新打开原生总谱后导出 MIDI 及完整 MP3。七个声部共 2,056 个起音，音高与记谱拍位逐一吻合。原生速度图与写谱用的速度图在核验点上的最大误差为 0.00011 秒。主唱和四部伴唱用钢琴演示，口哨用长笛，VP 用鼓组。[原生回放核验][proof] · [分声部排练页][practice]

[native]: ../runs/score-first-ensemble-eykm/exports/revision-00001/scores/Full_Score.mscz
[pdf]: ../runs/score-first-ensemble-eykm/exports/revision-00001/scores/Full_Score.pdf
[mp3]: ../runs/score-first-ensemble-eykm/exports/revision-00001/audio/MuseScore.mp3
[listen]: ../runs/score-first-ensemble-eykm/evaluation/listening.html
[bundle]: ../runs/score-first-ensemble-eykm/evaluation/Everytime-You-Kissed-Me-rehearsal.zip
[metrics]: ../runs/score-first-ensemble-eykm/evaluation/comparison.json
[gen]: ../runs/score-first-ensemble-eykm/generation.json
[firstgen]: ../runs/score-first-eykm/generation.json
[proof]: ../runs/score-first-ensemble-eykm/exports/revision-00001/native-performance.json
[practice]: ../runs/score-first-ensemble-eykm/exports/revision-00001/review.html

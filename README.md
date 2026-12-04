生成头顶的树冠。
做pv要用到的
<img width="1280" height="720" alt="unique_000" src="https://github.com/user-attachments/assets/e175a0a2-bec9-417c-b3e9-ddceca1550f3" />
<img width="1278" height="960" alt="seq_contact" src="https://github.com/user-attachments/assets/316bdff3-20eb-479a-a259-c2623f822005" />
<img width="1280" height="720" alt="unique_000" src="https://github.com/user-attachments/assets/5b392cc8-480a-4c3d-92bf-f604738b5809" />


完整模型分工见 [`MODEL_PLAN.md`](MODEL_PLAN.md)，架构设计见 [`artifacts/03_design.md`](artifacts/03_design.md)，Web 生成器用法见下文。

## 目录

```text
refs/                 参考视频、参考帧、分帧、contact sheet
artifacts/            S0 测量、盲测图与评分
artifacts/probe/      四张盲测图 + 各模型结果
src/                  S0 与盲测脚本
.opencode/agents/     项目级子代理（模型已绑定）
out/                  后续生成器的输出
```


```bash
# 1. 参考片客观测量：重复帧、全局位移、拖影方向、rolling shutter、色彩
python src/s0_analyze.py

# 1b. 光流场：判断是平面平移还是弧形场
python src/s0_streak_field.py

# 1c. 树干倾角：把静态 roll 和运动倾斜分开
python src/s0_trunk_tilt.py

# 2. 生成四张已知答案的盲测图（答案写在系统临时目录，不进工作区）
python src/make_probe.py

# 3. 汇总各模型结果并打分
python src/score_probe.py --gt "%TEMP%\opencode\probe_key.json"

# 4. 校验 spec 的帧率/快门/模糊是否自洽
python src/validate_spec.py artifacts/02_spec.json

# 5. 用 S0 同一套仪器验收生成结果（视频或连续 unique 帧目录）
python src/measure_output.py --input out/iter01/preview.mp4 --spec artifacts/02_spec.json
```

## 当前结论

- 参考片有效帧率 **8.33fps**（每 3 帧重复），运动段屏幕位移约 **−31px / 0.12s**。
- 按 65° 水平 FOV 估算 yaw 约 **19.5°/s**；树干加权中位倾角 **2.0°**，所以是 2° 静态 roll，不是 4°。
- 拖影以**连续长曝光**为主（01 报告置信 0.95），离散回声默认关闭。
- 光流场是**弱弧形**：左右端方向差约 21°、R²=0.949，平面平移 + 可选轻微逐列剪切即可。
- 盲测（满分 12）：**Gemini 4 Argon 12/12（2.2°）**、Qwen4-Max 11/12（4.8°）、Haiku 5.5 11/12（6.8°）、Grok 4.7 9/12（13.5°）。
- 锁定：S1 = Gemini 4 Argon；Qwen4-Max 降本备选；Haiku 只做预检；Grok 不用于视觉。
- 主 spec：1280×720 / 25fps / unique 8.333 / hold 3 / yaw 19.52 / shutter 0.11s / blur 45px / roll 2° / arc_shear 16° / parallax **0.12**。
- S3 设计：平面三层 + 16° 逐列剪切，不做球面 remap；解析连续曝光，67 张 unique → 200 帧；预算 262ms/帧、544MiB。

## 出片路线（质量优先）

**最终画面一律由 Python 引擎渲染**（与之前你认可的预览同一套代码），网页只做调参与预览，不再用 WebGL 出片。

- 质量引擎：`src/canopy_rot.py` —— 真·旋转采样（`u = yaw + atan((x-cx)/f)`），宽幅等角条带 + 每层线性合成 + 连续曝光 + bloom/CA/色调曲线。
- 调参面板：`src/serve.py` 提供静态页面 + `POST /render`，网页滑杆改参数后由 Python 渲染高清帧/视频（B 方案）。

```bash
# 最省事：双击项目根目录的 start_panel.bat（或桌面快捷方式 Canopy Motion）
# 它会启动服务并自动打开 http://localhost:8130/

# 也可以手动启动
python src/serve.py --port 8130

# 停止服务：双击 stop_panel.bat

# 或直接命令行出片
python src/canopy_rot.py --preset soft --out artifacts/preview/rot_frame.png
python src/canopy_rot.py --preset soft --video artifacts/preview/rot2s.mp4 --seconds 2
```


- 面板「随机所有参数」：一次随机全部画面参数与声化参数，并自动渲染 720p 预览。
- 验收：`python src/measure_output.py --input <视频或帧目录> --spec artifacts/02_spec.json`。

## 声音：实时扫描线声化（预览/演奏）

面板里已内置实时声化器：画面上的**竖直扫描线**读当前帧的一列像素，按 vOICe / scanline spectral 的映射发声道——

- 上下 → 音高（顶高底低，默认 110–3520 Hz，指数分布）；
- 亮度 → 音量；
- **R / G / B → 三组失谐振荡器**（默认 ±9 cent），并分到立体声左/中/右；
- 垂直频带数可调（12–64）；固定线可拖动，或切「自动扫描」以 0.1–12 Hz 来回扫；
- 听感处理：低通（默认 3.2kHz）+ 高频衰减（顶带≈20%）+ **每列快起音/慢释音包络**，扫过白斑像拨弦/颗粒；
- 「录制声音」把声化结果录成 audio/webm。

这对应实验艺术里的两条谱系：扫描线声化（The vOICe、La Macchina/Scanline spectral、Sonifyd）与整幅光栅/光声学（ANS、Oramics、McLaren、Yeo & Berger 的 raster scanning）。后续可加「整幅光栅→波表」模式，并把录音与成片合成。

## 碎块模式（任意图 → 随机分层 + 运动）

把任意照片拆成带羽化的碎块，按**细节强度加权**在等角条带上随机重排（随机位置/缩放/翻转/±22° 旋转/亮度抖动），分远中近三层各自虚化，再走同一套旋转曝光与后期。

```bash
python src/canopy_fragments.py --image 256efb85030b4f4018adacf745cd98a7.jpg --out artifacts/preview/frag_still.png
python src/canopy_fragments.py --image 256efb85030b4f4018adacf745cd98a7.jpg --video artifacts/preview/frag2s.mp4 --seconds 2 --reshuffle 0
```

- `--reshuffle 0`：一份静态布局，相机转过去（连贯）。
- `--reshuffle 1`：每帧重建布局（沸腾/datamosh）。
- `--reshuffle N`：每 N 个 unique 帧重建一次。

面板：渲染模式选「碎块重组（任意图）」，输入图片路径，调碎块密度/大小/羽化/景深分层/重洗周期；「重新洗牌」换随机种子。

## 按拍出图（130 BPM）

```bash
python src/beat_sequence.py --engine canopy --bpm 130 --seconds 60
```

- 130 BPM 四四拍：每拍 `0.4615s`，一分钟 **130 张**，每张随机参数（色调/密度/柔焦/曝光/转速/快门/倾角等）。
- 输出：`out/beats/beat_000.png … beat_129.png`（1280×720），以及 `out/beat_25fps.mp4`（1500 帧）和 `out/beat_26fps.mp4`（1560 帧，每拍正好 12 帧）。
- `out/beats/beats.json` 记录每拍的种子与参数，可复现。

## 下一步

- 已补「仰拍弱弧」：相机 `pitch_deg=21°`，`measure_output` 测得 `flow_shear 8.9°`、`delta_dx −7.1`，2 秒成片 **all_pass=true**。
- 已校准 rolling shutter 口径：俯仰使上下条带逐帧位移出现差异，正好落入 `[-12,−2.5]`。
- 剩余：声化参数细调 + 整幅光栅模式 + 录音与成片合成；8 秒成片正式 P0/P1 验收。

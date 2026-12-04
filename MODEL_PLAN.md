# 林间旋转树冠 · 曳光生成器
## OpenCode Go 模型分工方案

> 目标：把「看懂参考片 → 反推参数 → 写出高效生成器 → 视觉验收」拆成一条可复现的流水线。
>
> 原则：**视觉模型只描述，不写代码；编码模型不看原片，只读 spec；每一步都有 JSON 契约和验收指标。**

---

## 0. 结论先行

| 角色 | 模型（OpenCode Go） | 变体 | 一句话职责 |
|---|---|---|---|
| 主控 / 主力编码 | `opencode-go/deepseek-v4.1-flash` | `max` | 编排、维护 spec、写 80% 代码 |
| 视觉解码 | `opencode-go/gemini-4-argon` | `high` | 读视频/分帧，产出镜头与伪影报告 |
| 参数反推 | `opencode-go/gpt-6-luna` | `high` | 把视觉描述变成物理参数与验收线 |
| 架构 / 难数学 | `opencode-go/kimi-k3.1-pro` | `high` | 投影、回声、rolling shutter 的方案设计 |
| 性能审查 | `opencode-go/mimo-v2.6-pro` | — | profile、向量化、内存与 IO |
| 视觉预检 | `opencode-go/claude-haiku-5-5` | `high` | 低成本筛掉明显失败的帧 |
| 视觉终检 | `opencode-go/gemini-4-argon` | `high` | 对比参考/生成，打分并给参数增量 |
| 批量扫参 | `opencode-go/hy4-flash` | `high` | 低成本跑参数网格、命名、整理 contact sheet |

**一句话**：Gemini 负责「看」，Luna 负责「算」，Kimi 负责「想清楚」，DeepSeek 负责「写」，Mimo 负责「跑得快」，Haiku/Hy4 负责「省钱」。

**盲测后锁定**：S1 = Gemini 4 Argon（12/12）；Qwen4-Max 作为降本备选（11/12）；Haiku 只做预检；Grok 淘汰（9/12）。

---

## 1. 素材现状（S0 客观测量，已完成）

工作区里的参考片：`15.2s / 852×480 / 25fps`。

已经测到的硬指标（这些数字会直接约束后面的 spec）：

- **有效帧率约 8.33fps**：每 3 帧重复一次（25 / 3）。这不是拖影的来源，但会让播放有定格/频闪感，spec 里要单独建模 `hold_frames`。
- **屏幕位移约 −31px / 0.12s**（只统计运动段），即 3.6% 画面宽 / 0.12s、0.30 画面宽 / 秒；按 65° 水平 FOV 估算约 **19.5°/s** 的 yaw（按屏幕速度算，不是真实转速）。
- **树干近垂直，但有一个小的静态 roll**：S0c 对 165 条近竖直线段测加权中位倾角 **2.0°**（p10–p90 0°–12.4°）。所以 roll ≈ 2°，不是 S1 估的 4°，也不是 0；全局拖影轴 3° ≈ roll 2° + 运动上仰 1°。
- **拖影以连续长曝光为主**：单帧内高光被拉成连续短条，树干边缘是平滑模糊；4× 裁切没有看到「同一高光的多个离散副本」。之前怀疑的「串珠」，更可能是树冠缝隙里许多离散高光各自被拉长后的排列，而不是回声。
- **运动场是弱弧形，不是强球面**：S0b 光流场（frame 217→220）在 9 个高置信格上从左到右为 **+11.0° → +5.7° → −4.9°**，R²=0.949，整幅只转 ~21°；3 个低纹理格已剔除。所以「上凹弧」真实存在但很弱，**平面水平位移 + 可选轻微逐列剪切**就够，不必上球面相机。
- **轻微 rolling shutter**：上/中/下三条带的位移相差约 3–7px，树干边缘有轻微波浪。
- **色彩**：绿色 hue 中位约 88°（10–90 分位 74–106°），饱和度约 0.68；高光接近青白并溢出（1–4% 像素 V>0.97，随镜头段变化），边缘有横向色差。

> **修正后的初判**：核心效果 = **中速 yaw + 接近 360° 快门的长曝光 + 3 帧定格封装 + 轻 rolling shutter + 高光 bloom/青蓝调色 + 2° 静态 roll**。弧形场是弱量（~16° 左右端差值），作为可选逐列剪切；离散回声作为**可选的第二假设**保留，默认关闭。

> **S1/S2 已产出**：`artifacts/01_shot_report.json`（Gemini 视觉解码，continuous 置信 0.95）+ `artifacts/02_spec.json`（唯一主值 + 一致性检查 + 搜索范围），`python src/validate_spec.py` 通过。

> **S3 已产出**：`artifacts/03_design.md`。平面三层 billboard + 16° 逐列剪切（左 +10°/中 +2°/右 −6°，残差约 1°），不做球面 remap；生产路径用解析连续曝光，`N=49` 仅作遮挡对照；67 张 unique 帧 → 200 容器帧；预计 262ms/帧、544MiB。**视差从 0.35 修正为 0.12**（增益 1.12/1.00/0.88）：参考片相干光流幅度比实测只有 1.0–1.25，0.35 会造出 2.08 倍的分层速度，纯 yaw 不应有深度视差。验收钩子：关闭 post 后光流幅度比 ≤1.3。

> **探针记录（4 模型盲测）**：Gemini 12/12（平均角度误差 2.2°）、Qwen 11/12（4.8°）、Haiku 11/12（6.8°）、Grok 9/12（13.5°）。S1 锁定 Gemini，Qwen 备选，Haiku 只做预检。

---

## 2. 流水线

```mermaid
flowchart LR
  A[参考视频 / 分帧] --> B[S0 客观测量<br/>脚本 · 无模型]
  B --> C[S1 视觉解码<br/>Gemini 4 Argon]
  C --> D[S2 参数反推<br/>GPT-6 Luna]
  D --> E[S3 架构设计<br/>Kimi K3.1 Pro]
  E --> F[S4 实现<br/>DeepSeek V4.1 Flash]
  F --> G[S5 性能审查<br/>Mimo V2.6 Pro]
  G --> H[S6 视觉验收<br/>Haiku 预检 + Gemini 终检]
  H -->|deltas| F
  H -->|pass| I[S7 批量变体<br/>Hy4 Flash]
```

### S0 · 素材与客观测量（无模型）

先用传统 CV 把「能测的」测出来，给视觉模型一个锚点，防止它编故事：

- 帧间相位相关 → 全局位移、yaw 速率
- 分行带相位相关 → rolling shutter 强度
- 帧差 → 重复帧/定格规律
- 结构张量 / FFT → 拖影主方向与长度
- Farneback 光流场 → 平面平移 vs 弧形场（S0b）
- 近竖直线段倾角 → 静态 roll vs 运动倾斜（S0c）
- 高光阈值 → bloom / 过曝比例
- HSV 直方图 → 主色相、饱和度、青蓝偏移

产出：`artifacts/00_measurements.json`（数字）+ `artifacts/00b_motion_field.json` + `artifacts/00c_trunk_tilt.json` + `refs/frames/`（统一 768px 长边的帧）。

### S1 · 视觉解码（Gemini 4 Argon · high；降本备选 Qwen4-Max）

只做两件事：

1. **看整段/接触表**：镜头运动、俯仰、FOV、快门/回声类型、色彩、伪影。
2. **看 2–3 张原分辨率裁切**：确认是「连续长曝光」还是「离散回声」；连续就估快门占帧间隔的比例，离散就数副本数量与间隔。两种结论要能指出证据。

产出：`artifacts/01_shot_report.json`，每条判断必须带 `evidence`（帧号 + 区域）和 `confidence`。

**约束**：不写代码、不改文件（只写 `artifacts/`）、不猜没有证据的参数。

### S2 · 参数反推（GPT-6 Luna · high）

把 shot report + S0 数字翻译成生成器参数，并定义验收线：

- `yaw_rate_deg_s`、`pitch_deg`、`fov_deg`
- `shutter_s`（或 `shutter_angle`）、`output_hold_frames`
- `echo_count`（默认 1 = 关闭）、`echo_spacing_frames`、`echo_decay`
- `continuous_blur_px`（校验目标）、`rolling_shutter`
- `bloom`、`ca_px`、`grain`、`highlight_tint`
- 每个参数的搜索范围与「通过/不通过」阈值

产出：`artifacts/02_spec.json`。**这是全流程唯一的参数源**，后面谁都不许口头改。

### S3 · 架构设计（Kimi K3.1 Pro · high）

只设计，不写完整实现：

- 用 equirect 全景 + remap，还是直接 3D billboard？（性能/真实感取舍）
- 回声放在屏幕空间还是世界空间？如何避免「糊成一团」？
- rolling shutter 用逐行时间偏移怎么落到 remap 上？
- 分层 parallax（近/中/远）怎么用最少的采样次数实现？
- 目标：720p 下 ≥ 2fps，单帧内存 < 1GB。

产出：`artifacts/03_design.md`（数据流 + 公式 + 性能预算）。

### S4 · 实现（DeepSeek V4.1 Flash · max）

按 `02_spec.json` + `03_design.md` 写：

- `src/canopy_gen.py`：场景、相机、回声、后处理、CLI
- 先出 720p 单帧，再出 4s 预览，最后 1080p
- 依赖只用 `numpy + opencv-python`，ffmpeg 负责编码
- 每轮只改一个变量，输出到 `out/iterXX/`

产出：可运行代码 + `out/iterXX/frame_*.png` + `preview.mp4`。

### S5 · 性能审查（Mimo V2.6 Pro）

- 用 `cProfile` / 计时定位热点
- 优先做：remap 缓存、float32、分层降采样、避免每帧重建 map
- 只给 patch 建议，不改视觉参数

产出：`artifacts/05_perf.md` + 优化后的耗时对比。

### S6 · 视觉验收（Haiku 预检 + Gemini 终检）

- **Haiku 预检**：每轮先看 2 张，明显崩了（方向错、全糊、色彩偏）就直接打回，不烧 Gemini。
- **Gemini 终检**：参考帧 vs 生成帧，按 6 个维度打分，给出参数增量。

产出：`artifacts/qa/iterXX.json`。`verdict=pass` 才进入下一阶段。

**先跑客观闸门再烧视觉**：`python src/measure_output.py --input <视频或连续 unique 帧目录> --spec artifacts/02_spec.json`。它用与 S0 相同的相位相关/结构张量/光流/行带测量，直接对照 `02_spec.json` 的 acceptance。参考片自测已 `all_pass=true`；若该脚本判 fail，不必调用 Gemini。注意：稀疏分帧目录会被标记 `blur_proxy_valid=false`，此时只用于方向/色彩检查。

### S7 · 批量变体（Hy4 Flash · high）

- 跑 `yaw_rate × shutter_s × bloom` 的网格；回声作为可选维度，默认关闭
- 自动命名、拼 contact sheet、写一行描述
- 人只看图，不再调用贵模型

---

## 3. 分工表（含成本）

单价来自 OpenCode Go 当前报价，单位：USD / 百万 token（输入/输出）。

| 环节 | 主模型 | 备选 | 单价 | 单轮调用 | 单轮估算 |
|---|---|---|---|---|---|
| S0 测量 | 无（脚本） | — | 0 | — | $0 |
| S1 视觉解码 | `gemini-4-argon#high` | `qwen4-max#high` | 4 / 20 | 2 次（接触表 + 裁切） | ~$0.25 |
| S2 参数反推 | `gpt-6-luna#high` | `kimi-k3.1-pro#high` | 0.1 / 0.5 | 1 次 | ~$0.01 |
| S3 架构 | `kimi-k3.1-pro#high` | `gpt-6-luna#high` | 2 / 10 | 1 次 | ~$0.10 |
| S4 实现 | `deepseek-v4.1-flash#max` | `kimi-k3.1-pro#high` | 0.15 / 0.6 | 3–5 次 | ~$0.08 |
| S5 性能 | `mimo-v2.6-pro` | `gpt-6-luna#high` | 0.435 / 0.87 | 1 次 | ~$0.02 |
| S6 预检 | `claude-haiku-5-5#high` | `qwen3.8-flash` | 0.1 / 0.5 | 3 次 | ~$0.03 |
| S6 终检 | `gemini-4-argon#high` | `grok-4.7#high` | 4 / 20 | 3 次 | ~$0.45 |
| S7 批量 | `hy4-flash#high` | `mimo-v2.6-flash` | 0.07 / 0.281 | 10–20 次 | ~$0.05 |

**首版总预算约 $1–2**，其中 70% 花在 Gemini 的「看」上。所以下面的省钱规则很关键。

### 省钱规则

1. **Gemini 每轮最多 2 次**：一次看 6–9 张 768px 的接触表，一次看 2–3 张原分辨率裁切。
2. **不要每帧都看**：只抽 6–9 张，覆盖全片；细节用裁切，不用提高整段分辨率。
3. **Haiku 先筛**：明显失败不进入 Gemini。
4. **缓存 shot report**：视觉方向不变就不重跑 S1。
5. **一轮只改一个变量**：否则 QA 的 delta 无法归因。
6. **S7 不调用视觉模型**：批量变体只拼图，人来选。

---

## 4. 交接契约

三段 JSON，谁产出、谁消费都写死，避免模型之间「口头传话」。

### `01_shot_report.json`（S1 产出）

```json
{
  "source": { "file": "refs/reference_canopy.mp4", "fps": 25, "unique_fps": 8.33, "size": [852, 480] },
  "camera": {
    "motion": "yaw",
    "yaw_rate_deg_s": [15, 30],
    "pitch_deg": [55, 70],
    "fov_deg": [60, 75],
    "roll_deg": [0, 3],
    "confidence": 0.8
  },
  "exposure": {
    "mode": "continuous_long_exposure",
    "shutter_s": [0.09, 0.12],
    "output_hold_frames": [3, 3],
    "echo_count": 1,
    "echo_spacing_frames": null,
    "echo_decay": null,
    "continuous_blur_px": [22, 34],
    "confidence": 0.85
  },
  "artifacts": {
    "rolling_shutter": 0.3,
    "chromatic_aberration": 0.4,
    "bloom": 0.7,
    "grain": 0.2
  },
  "palette": {
    "green_hue": [75, 120],
    "highlight_tint": "cyan",
    "saturation": 0.68,
    "clipped_highlights": 0.02
  },
  "evidence": [
    { "frame": 120, "region": [250, 180, 550, 300], "observation": "高光被拉成连续短条；4× 裁切未见同一高光的离散副本" }
  ]
}
```

> 注意：视觉模型给**范围**，不给假精确的单值；单值由 S2 结合 S0 数字决定。

### `02_spec.json`（S2 产出）

```json
{
  "version": 1,
  "render": { "width": 1280, "height": 720, "fps": 25, "unique_fps": 8.33, "hold_frames": 3, "duration_s": 8, "seed": 1234 },
  "scene": {
    "pitch_deg": 62, "fov_deg": 68, "layers": 3,
    "leaf_density": 0.85, "trunks": 3, "defocus_px": [0, 3, 12]
  },
  "camera": { "yaw_rate_deg_s": 20, "yaw_jitter": 0.03, "pitch_wobble_deg": 1.5, "parallax": 0.12, "arc_shear_deg": 16 },
  "exposure": {
    "shutter_s": 0.11, "shutter_angle_deg": 330,
    "echo_count": 1, "echo_spacing_frames": 0, "echo_decay": 0,
    "continuous_blur_px": 40, "rolling_shutter": 0.25
  },
  "post": {
    "bloom": 0.6, "ca_px": 1.2, "grain": 0.04,
    "vignette": 0.15, "highlight_tint": [0.85, 0.95, 1.0]
  },
  "acceptance": [
    { "metric": "motion_direction", "target": 0, "tolerance_deg": 10 },
    { "metric": "trail_length", "target": 0.04, "tolerance_rel": 0.25 },
    { "metric": "trail_continuity", "target": "continuous" }
  ]
}
```

### `qa_report.json`（S6 产出）

```json
{
  "iteration": 2,
  "scores": {
    "motion_direction": 4.5,
    "trail_length": 3.8,
    "trail_continuity": 4.2,
    "canopy_structure": 3.5,
    "color": 4.0,
    "artifacts": 3.2
  },
  "verdict": "pass",
  "deltas": { "shutter_s": "+10%", "yaw_rate_deg_s": "+5%", "bloom": "+0.1" },
  "evidence": ["out/iter02/frame_0120.png"],
  "notes": "拖影略短、定格感偏弱；先加 10% 快门，不要加回声。"
}
```

---

## 5. 验收指标

| 维度 | 指标 | 通过线 | 测量方式 |
|---|---|---|---|
| 运动方向 | 主拖影角度误差 | ≤ 10° | 结构张量 / FFT |
| 拖影长度 | 画面宽占比误差 | ≤ 20% | 自相关 |
| 拖影形态 | 连续 / 离散分类 | 一致 | 视觉 + 亮度剖面 |
| 树冠结构 | 叶片尺度、密度、分层 | 目视 4/5 | 视觉 |
| 色彩 | 绿色主色相、高光青蓝 | ΔE ≤ 8 | 直方图 + 视觉 |
| 伪影 | rolling shutter / CA / bloom | 方向一致 | 行位移 + 视觉 |

**判定**：6 项平均 ≥ 3.5，且没有任何一项 < 2.5，才算 pass。

---

## 6. 能力探针（已跑完，S1 已锁定）

用 4 张 1024×576 的图做盲测，答案写在系统临时目录，模型只拿到图：

| 图 | 内容 | 已知答案 |
|---|---|---|
| `probe_a` | 连续运动模糊 | 20°，48px，continuous，绿色/中性 |
| `probe_b` | 离散回声 | 15°，4 个副本，间距 30px，绿色/中性 |
| `probe_c` | 连续模糊 + 青色偏 | 35°，32px，continuous，cyan |
| `probe_ref` | 真实参考帧 | 约 3–4°，continuous |

评分：方向 4 项（误差 ≤ 10°）、形态 4 项、副本 1 项（±1）、色彩 3 项。满分 12。

| 模型 | 方向 | 形态 | 副本 | 色彩 | 总分 | 平均角度误差 | 结论 |
|---|---|---|---|---|---|---|---|
| `gemini-4-argon#high` | 4/4 | 4/4 | 1/1 | 3/3 | **12/12** | 2.2° | **锁定 S1/S6** |
| `qwen4-max#high` | 4/4 | 4/4 | 1/1 | 2/3 | 11/12 | 4.8° | S1 降本备选 |
| `claude-haiku-5-5#high` | 3/4 | 4/4 | 1/1 | 3/3 | 11/12 | 6.8° | 只做预检 |
| `grok-4.7#high` | 2/4 | 3/4 | 1/1 | 3/3 | 9/12 | 13.5° | 不用于视觉 |

关键发现：

- **Gemini 4 Argon** 在四张图上方向全对、形态全对、副本数正好 4，是唯一 12/12；真实参考帧上 direction 8° vs S0 的 3°（5° 误差），可用。
- **Qwen4-Max** 只错了一个色彩题，角度平均误差 4.8°，单价 $1.5/$4.5（Gemini 是 $4/$20），适合做 S1 的降本备选。
- **Haiku** 总分 11/12，但在 35° 的 C 图上只报了 15°（差 20°），说明它不适合精确角度；用于「明显失败」预检没问题。
- **Grok** 在 C 图上判成 `none`，方向误差 35°，不进入视觉链路。

> 注意：合成图是「干净版树冠」，比真实素材容易；S1 仍然要强制 `evidence` + `confidence`，并用 S0 的 CV 数字兜底。
>
> 色彩题有歧义：绿色树叶本身会被描述成 green/neutral，所以 A/B 放宽，只硬性要求 C 的青色。最终色彩以 S0 直方图为准。

**决策**：S1 = `gemini-4-argon#high`；Qwen4-Max 作为成本回退；Haiku 只做预检；Grok 淘汰。

> 视频原生输入不是必须的：这个项目用「分帧 + 原分辨率裁切」更可控、更便宜。只有运动连续性判断不清时，才让模型看 3–5 秒短视频。

---

## 7. 在 OpenCode 里落地

已创建以下子代理（项目级，V2 路径）：

| 文件 | 模型 | 权限 |
|---|---|---|
| `.opencode/agents/vision-analyst.md` | `gemini-4-argon#high` | 只读 + 写 `artifacts/` |
| `.opencode/agents/spec-architect.md` | `gpt-6-luna#high` | 只读 + 写 `artifacts/` |
| `.opencode/agents/render-architect.md` | `kimi-k3.1-pro#high` | 只读 + 写 `artifacts/` |
| `.opencode/agents/render-coder.md` | `deepseek-v4.1-flash#max` | 读写 `src/` + shell |
| `.opencode/agents/perf-reviewer.md` | `mimo-v2.6-pro` | 只读 + shell（可 profile） |
| `.opencode/agents/visual-precheck.md` | `claude-haiku-5-5#high` | 只读 + 写 `artifacts/qa/` |
| `.opencode/agents/visual-qa.md` | `gemini-4-argon#high` | 只读 + 写 `artifacts/qa/` |

**主会话**建议用 `opencode-go/deepseek-v4.1-flash#max`：它负责编排和大部分编码，遇到难数学再叫 `render-architect`。

调用示例（直接对主会话说）：

```text
用 vision-analyst 读 refs/frames 和 refs/crop_dash.png，
按 MODEL_PLAN.md 的契约写 artifacts/01_shot_report.json；不要写代码。
```

```text
用 spec-architect 读 00_measurements.json + 01_shot_report.json，
产出 02_spec.json；参数给范围，不给假精确值。
```

```text
用 render-architect 只设计投影、长曝光与定格封装、可选离散回声、rolling shutter 的数学与数据流，
写 artifacts/03_design.md；不要写完整实现。
```

```text
用 render-coder 按 02_spec.json + 03_design.md 实现 src/canopy_gen.py，
先出 720p 单帧；每轮只改一个变量。
```

```text
用 visual-precheck 先看 out/iter01 的两张；通过后再用 visual-qa 对比参考帧，
写 artifacts/qa/iter01.json。
```

注意事项：

- 子代理是**全新上下文**：给它文件路径 + 契约，不要把整段聊天记录塞进去。
- 主会话不要直接把大 JSON 贴进对话，读文件、只回结论。
- 视觉代理没有 shell 权限，避免它「顺手跑一下」。
- 如果项目还在 V1，把 `.opencode/agents/` 改成 `.opencode/agent/`。

---

## 8. 风险与回退

| 风险 | 表现 | 回退 |
|---|---|---|
| Gemini 太贵 / 限流 | 单轮成本失控 | 降 `qwen4-max#high`；Haiku 预检比例提高；只保留 1 次终检 |
| 视觉模型幻觉 | 参数与画面不符 | 强制 `evidence` + `confidence`；以 S0 的 CV 数字为准 |
| 模型不支持图像 | 读图报错 | 探针阶段就换掉；不要等到 S4 |
| 定格感不对 | 太顺滑或太卡 | `hold_frames` 单独调；先保证长曝光方向对，再调定格 |
| 回声假设是错的 | 加了回声反而像故障 | 默认 `echo_count=1` 关闭；把回声当可选风格，不当默认 |
| rolling shutter 过头 | 树干扭成麻花 | 上限 0.35；先关掉，确认 yaw 对了再加 |
| 代码性能不达标 | 720p < 1fps | Mimo 先 profile；remap 缓存 / 分层降采样 / 多进程 |
| 只对一帧过拟合 | 单帧像、视频不像 | QA 必须看 3 帧 + 2s 预览，不只看静帧 |

---

## 9. 建议的执行顺序

1. **S0 + 探针**：把测量脚本和模型能力探针跑完，确定「谁真的能看图」。
2. **S1 + S2**：产出 `01_shot_report.json` 和 `02_spec.json`，先不写生成器。
3. **S3**：Kimi 出设计，重点确认「长曝光 + 3 帧定格」和「rolling shutter」的实现路径；回声只做可选分支。
4. **S4**：DeepSeek 出 v0 单帧，再出 4s 预览。
5. **S6**：Haiku 预检 + Gemini 终检，迭代 3 轮左右。
6. **S7**：Hy4 跑参数网格，人选最终版本。

---

## 10. 为什么不让一个模型全包

- **能力错配**：视觉模型写长代码容易丢约束；代码模型看视频容易幻觉或根本不支持。
- **成本差 50 倍**：Gemini 输出 $20/M，DeepSeek 输出 $0.6/M。让 Gemini 写代码是烧钱。
- **可复现**：JSON 契约把「看」和「写」解耦，换模型不影响流程。
- **可回滚**：哪一步错了就重跑哪一步，不用整条链重来。
- **可验收**：每一环都有明确产物，不靠「感觉对了」。

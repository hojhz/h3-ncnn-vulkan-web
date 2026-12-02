# h3-webui

`h3-ncnn-vulkan` 的本地网页控制台。零依赖（只用 Python 标准库），把命令行包装成可视化界面。

## 启动

双击 `启动.bat`，或命令行：

```bash
cd /d/ai/h3-webui
python server.py
```

浏览器打开 <http://127.0.0.1:18751>。（8751 撞上 Windows 排除端口 8745–8844，已改 18751。）

## 已经连好的东西

- **exe**：`D:/h3-ncnn-vulkan/h3-ncnn-vulkan.exe`（已实测 `--help` 可运行，参数对齐）
- **模型目录**：`D:/h3-ncnn-vulkan/models/h3`（已下载，见下）
- **输出目录**：`D:/ai/h3-webui/outputs`
- **权重临时目录**：`D:/h3-weight-tmp`（`H3_WEIGHT_TMPDIR`）
- 以上都写在 `config.json`，点页面右上角「⚙ 设置」可改。

## 模型状态

已下载到位：`D:/h3-ncnn-vulkan/models/h3/`，约 135GB，含 `processor/vocab.txt`、全部 `.param`、`text_encoder`、`vae`、`audio_vae`、`transformer/fl2va`。已实测模型加载通过、正常出片。

仅缺 `transformer/ref2va/` 下 5 个文件（约 70GB），只影响「多模态参考 ref2va」模式；t2va（文生视频）/ fl2va（首尾帧）不受影响。需要补时从模型源下载整个 `h3/transformer/ref2va/` 目录即可：

- ModelScope（国内快）：https://www.modelscope.cn/models/nihuisyzl/h3-ncnn
- HuggingFace：https://huggingface.co/nihui-szyl/h3-ncnn/tree/main/h3

**目录层级坑**：官方包是 `h3/` 开头，必须落在 `D:/h3-ncnn-vulkan/models/h3/`（exe 默认 `-m`）。少一层 `models/` 会报 `cannot open .../processor/vocab.txt`。

**权重分页临时目录**：8GB 显存跑全模型时，text encoder / DiT 会把权重分页到磁盘，默认 C 盘空间不够会报 `insufficient temporary disk space for paged Text encoder`。已在 config.json 设 `weight_tmpdir: D:/h3-weight-tmp`（对应环境变量 `H3_WEIGHT_TMPDIR`），保持 D 盘有 40GB+ 空闲。

## 显存档位（RTX 2060 SUPER 8GB）

| 分辨率 | 帧数 | 需要显存 |
|---|---|---|
| 640×352 | 124 | 3072 MiB |
| 832×480 | 56 | 2688 MiB |
| 832×480 | 124 | 4992 MiB ← 推荐 |
| 832×480 | 243 | 8704 MiB |
| 1280×736 | 124 | 10240 MiB ❌ |

**实测结论（2026-12-01）**：8GB 卡的自动模式会算到 ~7234MiB 峰值，加载瞬间波动会报 `available VRAM fell below the workspace required by Text encoder`。**界面「显存预算」已默认填 6144**，强制多分页留余量，实测越过该错误、正常进入 DiT 迭代。代价是慢：640×352 / 22帧 / 50步 约需 50 分钟（conditioning ~272s + DiT load ~165s + 49次迭代各 ~55s），首次要把 ~34GB 权重写入 `D:/h3-weight-tmp`。追求速度就减少帧数或步数（如 `-l 17` 用 16 次迭代）。

**内存报错 `available memory fell below the planned peak for DiT core`**：自动 RAM 预算会算到 12067 MiB，而本机 16GB 实际可用约 11930 MiB，进 DiT core 时刚好差一点。用 `--estimate-memory` 实测：设 `--ram-budget 8192` 后 Text encoder / DiT core 峰值压到 8184 MiB，磁盘分页增到 34580 / 28812 MiB，留出约 3.7GB 余量。**界面「内存预算」已默认填 8192**（16GB 机器适用），保持 D:/h3-weight-tmp 有 40GB+ 空闲即可。机器可用内存更少时把这个值再调小（如 6144）。

## 界面功能

**生成台**（`/`）：
- 三种模式：文生视频 / 首尾帧 / 多模态参考
- 参数面板：分辨率预设、帧数、步数、种子、GPU、rough 加速、显存/内存预算
- 参考图上传（首尾帧、多模态参考模式）
- 实时日志轮询、任务队列
- 作品画廊：在线预览 + 下载
- 一键「估算显存」（调用 `--estimate-memory`）
- 结构化提示词模板按钮（画面 + 声音描述）

**导演台**（`/director`）：分镜编排 / 批量渲染
- 项目：新建 / 切换 / 改名 / 删除，数据存 `projects.json`
- 分镜时间线：添加 / 编辑 / 复制 / 删除 / 上下移动排序，每镜独立保存提示词与全部生成参数（默认 640×352 / 56 帧 / 17 步 / 内存 8192 / 显存 6144）
- 批量渲染：一键「全部渲染」把待渲染分镜按顺序入队，**串行执行**（h3 吃满显存/内存，不能并发）；也可「只渲染这一镜」
- 队列实时状态、成片库在线预览与下载
- 渲染完的分镜状态自动变「完成」；「停止」会清空队列并终止当前任务

## 常见问题

- **提示词乱码**：已修复。exe 在中文 Windows 下输出 GBK，后端会先试 UTF-8 再回退 GBK 解码，日志正常显示中文。
- **设置抽屉关不掉**：已修复。`[hidden]{display:none !important}` 兜底，强刷浏览器即可。
- **端口 8751 起不来**：Windows 保留端口段 8745–8844，已统一用 18751。

## 文件

- `server.py` — 后端（配置 / 生成 / 日志 / 停止 / 上传 / 估算 / 画廊 / 导演台项目与批量队列）
- `index.html` / `style.css` / `app.js` — 生成台前端
- `director.html` / `director.css` / `director.js` — 导演台前端
- `config.json` — 配置；`projects.json` — 导演台项目/分镜数据（自动生成）
- `启动.bat` — 一键启动
- `outputs/` — 输出视频
- `uploads/` — 上传的参考图

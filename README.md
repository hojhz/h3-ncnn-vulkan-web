# h3-webui

`h3-ncnn-vulkan` 的本地网页控制台。零依赖（只用 Python 标准库），把命令行包装成可视化界面。

## 启动

双击 `启动.bat`，或命令行：

```bash
cd /d/ai/h3-webui
python server.py
```

浏览器打开 <http://127.0.0.1:18751>

## 需要的东西

- **exe**：`D:/h3-ncnn-vulkan/h3-ncnn-vulkan.exe`（已实测 `--help` 可运行，参数对齐）
- **模型目录**：`D:/h3-ncnn-vulkan/models/h3`
- **输出目录**：`D:/ai/h3-webui/outputs`
- **权重临时目录**：`D:/h3-weight-tmp`（`H3_WEIGHT_TMPDIR`）
- 以上都写在 `config.json`，点页面右上角「⚙ 设置」可改。

## 模型状态
自行下载
- ModelScope（国内快）：https://www.modelscope.cn/models/nihuisyzl/h3-ncnn
- HuggingFace：https://huggingface.co/nihui-szyl/h3-ncnn/tree/main/h3

**目录层级坑**：官方包是 `h3/` 开头，必须落在 `D:/h3-ncnn-vulkan/models/h3/`（exe 默认 `-m`）。少一层 `models/` 会报 `cannot open .../processor/vocab.txt`。

**权重分页临时目录**：8GB 显存跑全模型时，text encoder / DiT 会把权重分页到磁盘，已在 config.json 设 `weight_tmpdir: D:/h3-weight-tmp`（对应环境变量 `H3_WEIGHT_TMPDIR`），保持 D 盘有 40GB+ 空闲。

## 显存档位

| 分辨率 | 帧数 | 需要显存 |
|---|---|---|
| 640×352 | 124 | 3072 MiB |
| 832×480 | 56 | 2688 MiB |
| 832×480 | 124 | 4992 MiB ← 推荐 |
| 832×480 | 243 | 8704 MiB |
| 1280×736 | 124 | 10240 MiB  |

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
- 分镜时间线：添加 / 编辑 / 复制 / 删除 / 上下移动排序，每镜独立保存提示词与全部生成参数
- 批量渲染：一键「全部渲染」把待渲染分镜按顺序入队，**串行执行**
- 支持选择上一分镜尾帧抽取为下一分镜参考图，保证连贯性
- 队列实时状态、成片库在线预览与下载
- 渲染完的分镜状态自动变「完成」；「停止」会清空队列并终止当前任务

## 常见问题

- **提示词乱码**：已修复。exe 在中文 Windows 下输出 GBK，后端会先试 UTF-8 再回退 GBK 解码，日志正常显示中文。

## 文件

- `server.py` — 后端（配置 / 生成 / 日志 / 停止 / 上传 / 估算 / 画廊 / 导演台项目与批量队列）
- `index.html` / `style.css` / `app.js` — 生成台前端
- `director.html` / `director.css` / `director.js` — 导演台前端
- `config.json` — 配置；`projects.json` — 导演台项目/分镜数据（自动生成）
- `启动.bat` — 一键启动
- `outputs/` — 输出视频
- `uploads/` — 上传的参考图

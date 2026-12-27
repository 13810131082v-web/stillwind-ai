<div align="center">
<img src="web/favicon.svg" width="76" alt="Stillwind logo">

# 微动 AI · Stillwind

**保留原画，让一张静图轻轻呼吸。**

AI 负责看懂画面、写运动脚本；本机渲染器负责精确执行。  
不重绘五官，不把你的插画丢进视频模型里整张重抽。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab) ![License](https://img.shields.io/badge/license-MIT-7de3d2) ![Status](https://img.shields.io/badge/status-MVP-f6c177)

<img src="examples/assets/silver-demo.gif" width="320" alt="银发微风：6 秒无缝循环微动演示">

*内置离线示例「银发 · 微风经过」· 6 秒循环 · 12 fps GIF（MP4 为 24 fps 原分辨率）*
</div>

## 这是什么

一张好看的插画，只差一点点动态就能变成壁纸。**微动 AI** 是一个本地优先的「微动壁纸工作台」：

- **AI 导演**：多模态模型查看图片与你写下的意图，输出可编辑的运动方案，不生成图片像素。
- **弹性摆动 `sway`**：把发丝、衣角、丝带、叶片等当作有根的发条/丝带，从固定端到自由端弯曲轻摆。
- **水波起伏 `wave`**：给水面、倒影、雾气、薄纱铺上缓慢滚动的双层波纹。
- **光晕呼吸 `glow`**：只调节灯、烛火或光斑的亮度，不移动轮廓。
- **手绘微调**：在图片上用鼠标直接涂抹，调整每一层的强度、来回次数、弯曲程度和相位。
- **闭环输出**：低清循环预演，导出原始分辨率的循环 MP4 或轻量 GIF。整个循环使用整数周期，首尾衔接无跳帧。

![微动 AI 工作台](docs/screenshot.png)

## 马上体验（不花一分钱 API 费用）

需要 **Windows 10/11、Python 3.11+**，首次安装依赖需要联网。

```bat
:: 在项目目录双击，或在终端执行：
start.bat
```

首次启动会在项目内创建独立 `.venv` 并安装依赖，随后自动打开浏览器。也可以手动启动：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m stillwind.server
```

macOS / Linux 使用 `chmod +x start.sh && ./start.sh`，只需 Python 3 与虚拟环境支持。

启动后打开 **http://127.0.0.1:8765**。点左侧「银发 · 微风经过」即可看到离线成品；不用配置任何密钥。

顶部导航的「创作者」会打开独立的名片页 `/creator.html`，展示创作者「婉好你的手」与公开的 Gmail 联系方式。邮箱保存在 `web/creator.html` 顶部的 `CREATOR_EMAIL` 常量中，页面会生成 `mailto:` 链接并启用一键复制。

> 服务默认只监听本机回环地址。所有图片、编辑中间文件、导出的成片都在 `data/`，该目录已加入 `.gitignore`。

## 接入 AI 导演

界面右上角 **AI 设置** 支持任意 OpenAI Chat Completions 风格且**能看图**的接口，默认填的是 DeepSeek：

| 设置 | 默认值 | 说明 |
|---|---|---|
| 接口根地址 | `https://api.deepseek.com` | 也可以填 `https://…/v1` 或本机 HTTP 推理服务 |
| 模型名 | `deepseek-flash` | 需要模型本身支持图像输入；换成你账户有权限的视觉模型 |
| API Key | 无 | 网页内填写仅保存在当前标签页内存；也可用环境变量 |

```powershell
$env:STILLWIND_API_KEY = "sk-你的密钥"
$env:STILLWIND_BASE_URL = "https://api.deepseek.com"
$env:STILLWIND_MODEL = "deepseek-flash"
.\start.bat
```

也兼容 `DEEPSEEK_API_KEY` 环境变量。**密钥不会写进项目文件、日志或成片。** 只有当你点击「让 AI 看这张图」时，当前图片才会发送到你配置的模型服务；仅打开示例、手动画或导出都不联网调用模型。

写好意图比选大模型更重要。可以试试：

- 「微风从左边吹来，只让刘海和衣摆轻轻摆动，脸和耳饰不要动。」
- 「让画面里的光源轻轻呼吸，其他部分静止，安静一点。」
- 「水面缓慢起伏，倒影跟着轻晃，保持构图稳定。」

模型返回的是严格 JSON 运动脚本：每条 `sway` 笔触从固定端写到自由端，幅度朝自由端渐大；`radius` 决定笔触宽窄，`strength`、`cycles`、`flex`、`phase` 分别控制幅度、每循环往返次数、弯曲与错峰。**自动描线可能不够精准，请把它当作初稿**：可隐藏/删除某层，或者直接清空该层重画。

## 手动创作 & 导出

1. 上传一张 JPG / PNG / WebP / BMP。图片超过 2560px 会自动等比缩小；透明区域铺深海蓝底。
2. 在右侧「运动图层」选择 **＋摆动 / ＋水波 / ＋光晕**，也可以先用 AI 生成初稿。
   - **摆动**：按住鼠标，从固定端（发根、衣角缝线）往自由端（发梢、衣摆）涂；白色小圈标出固定端。
   - **水波**：在整片水面、倒影或烟雾区域涂抹。
   - **光晕**：在光源上点一下或短涂；只改变亮度。
3. 用右下滑杆调整选中图层：强度、来回次数、弯曲/卷曲、相位、笔刷粗细；顶部控制总强度与 4/6/8 秒循环时长。点击小圆点可暂时隐藏一层对比。
4. 点 **生成/更新动态预览**。低清预演 12 fps，几秒内可看到实际成片效果；任何改动都会停止旧预览。
5. **导出 MP4**：原始分辨率，24 fps，H.264，适合做动态壁纸或上传视频平台。**GIF**：最长边 640px、12 fps，体积小适合分享。
6. 右下角进度卡到 100% 后点「保存到本机」。

键盘：`Space` 预览/暂停，`Esc` 关闭弹窗或暂停播放。建议一次只让少量区域动起来；脸、眼睛、文字、首饰保持不动通常最自然。

## 工作原理

```text
图片 + 自然语言意图
        │  （仅点击 AI 按钮时）
        ▼
多模态模型 ──► JSON 运动方案 ──► 校验/归一化 ──► 可编辑图层
                                                   │
                              手动涂抹 / 滑杆微调 ──┘
                                                   ▼
                     本机确定性渲染：弹性位移 + 柔和水波 + 亮度呼吸
                                                   │
                              12fps 低清 H.264 ◄───┼───► 24fps 原始分辨率 MP4 / GIF
```

- 所有位移场都**以原图为基准重新采样**，不会把上一帧的模糊带到下一帧；人脸等未涂区域保持恒等映射，编码前逐像素不变。
- 摆动层沿笔触投影：起点权重为 0，自由端权重最大；相位沿笔触传播，因此是一缕一缕地弯，而不是一块刚性贴纸平移。
- 时间函数均为 `sin(2π × 整数次数 × t / T + …)` 的组合，`t=T` 与 `t=0` 同姿，因此可无缝循环。
- AI 只产生这份脚本，渲染器从不执行模型返回的代码，也不访问文件系统。所有数值均有限范围校验、坐标归一化、图层数/笔触数/点数有上限。
- 后端只使用 Python 标准库 HTTP 服务；前端零框架、零 CDN、零遥测。FFmpeg 由 `imageio-ffmpeg` 随依赖提供。

核心文件：

```text
stillwind/
  director.py   AI 导演：OpenAI 兼容视觉请求、结构化 JSON、错误处理
  plans.py      运动方案白名单校验与归一化
  renderer.py   摆动物理、水波、光晕、循环编码、上传预处理
  examples.py   手工雕琢的离线示例方案
  server.py     本地 API、任务队列、静态资源
web/            工作台 UI（原生 HTML/CSS/JS）
examples/       示例插画与可直接播放的 MP4/GIF
tests/          14 项后端/渲染/AI 协议/API 集成测试
scripts/        UI 冒烟测试与示例重渲染
```

## 本地 API（自动生成客户端时可用）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/health` | 版本、默认模型、环境变量是否已配置（不返回密钥） |
| GET | `/api/examples` | 离线示例列表 |
| POST | `/api/examples/silver/open` | 创建示例项目并返回图片元数据与运动方案 |
| POST | `/api/projects` | 原始图片字节上传，返回 `id`、宽高 |
| GET | `/api/projects/{id}/image` · `/preview` | 原图 / 最近生成的低清预览 MP4 |
| POST | `/api/projects/{id}/analyze` | AI 导演；JSON：`intent`，可选 `api_key/base_url/model` |
| POST | `/api/projects/{id}/preview` | 同步生成预览；JSON：`plan`、`duration`、`master` |
| POST | `/api/projects/{id}/export` | 建立导出任务；JSON 同上，加 `format: "mp4" \| "gif"` |
| GET | `/api/jobs/{job}` | 进度、阶段、结果（完成后含原始分辨率、帧数、用时） |
| GET | `/api/jobs/{job}/download` | 下载成片（附件） |

## 测试

```powershell
$env:STILLWIND_QUIET = "1"
.\.venv\Scripts\python.exe -W ignore::ResourceWarning -m unittest discover -s tests -v
```

覆盖：方案注入式脏数据清洗、RGBA/损坏图片上传、三种运动的像素变化与确定性、**周期闭合**、人脸区域逐像素不动、真实 MP4/GIF 编码解码、AI 请求格式/用量/错误脱敏（本地假视觉服务）、HTTP 上传/预览/异步导出全链路。另附 `scripts/ui-smoke.mjs`：用专用无头 Chrome 经 DevTools 实际点开示例、鼠标画光晕、改参数、重新预览、导出 MP4、无密钥降级、上传图片并手画摆动层。

重新生成仓库里的演示 GIF/MP4：

```powershell
.\.venv\Scripts\python.exe scripts\render_demo.py
```

## 当前边界与下一步

这是可运行的 **MVP v0.1.0**，不是已经打磨完的商业成品。诚实地说明边界：

- **已在本机实测**：离线示例、上传播放、手动画摆动/光晕、预览与 MP4/GIF 导出、Windows 无头 Chrome 完整交互。水波等三类运动由自动测试覆盖。
- **AI 云端调用**：请求格式、返回解析与错误路径用本地模拟视觉服务验证；真实供应商调用需要用你自己的有效 API Key 再验一次，额度耗尽或接口字段变化会以可读错误提示呈现，不会静默失败。
- **自动识图精度**：模型隔着图片估算归一化坐标，复杂构图中可能描偏，尤其细小发丝；目前没有内置分割大模型。最稳的方法是 AI 出草稿 + 手动涂抹修正。
- **运行形态**：目前是通过本地浏览器访问的工作台 + `start.bat` 启动，还不是签名安装包或原生桌面托盘程序；由浏览器完成自动打开。
- **渲染范围**：仅做小幅弹性位移、波纹和亮度变化，不生成新画面，不支持眨眼/口型、人物整体运动、音频或背景替换；GIF 是 Web 安全调色板，画质和色数低于 H.264。
- **素材授权**：仓库自带示例插画来自本项目制作时的用户提供图片，仅用于本地功能验证；若要公开推广，请先换成你拥有公开分发权的演示图。示例运动参数在 `stillwind/examples.py`。

接下来值得做：任意插画的自动分割/线稿提取以提升 AI 蒙版准确率、画笔撤销与多段独立宽度、Lively Wallpaper 一键设置、原生 Windows 壳与安装包、更多安全预设（雪飘、烛焰、帘动）。欢迎用真实图片反馈失败案例。

## 许可

本项目代码采用 [MIT License](LICENSE)。你上传图片及生成成片的权利归你；第三方依赖遵循各自许可（NumPy / OpenCV / Pillow / SciPy / imageio-ffmpeg 及其内置 FFmpeg）。  
「微动 AI · Stillwind」目前没有付费服务或云后端；使用自己的 AI API 时，费用由模型供应商按你的用量结算。

# Rainyun-Qiandao-V2 (Patchright)

![GitHub Workflow Status](https://img.shields.io/github/actions/workflow/status/chizw/Rainyun-Qiandao/rainyun-sign.yml?style=flat-square)
![Python Version](https://img.shields.io/badge/python-3.9+-blue.svg?style=flat-square)
![License](https://img.shields.io/badge/license-GPL%20v3.0-green.svg?style=flat-square)
![GitHub Stars](https://img.shields.io/github/stars/chizw/Rainyun-Qiandao?style=flat-square)
![GitHub Forks](https://img.shields.io/github/stars/chizw/Rainyun-Qiandao?style=flat-square)

## Star 历史

[![Star History Chart](https://api.star-history.com/svg?repos=chizw/Rainyun-Qiandao&type=Date)](https://star-history.com/#chizw/Rainyun-Qiandao&Date)

## 项目概述

Rainyun-Qiandao-V2 是一个基于 Patchright（打补丁的 Playwright）和 ICR（Image Captcha Recognition）的雨云自动签到工具。它驱动真实 Google Chrome，用与真人一致的环境、交互节奏和会话行为完成新版 Cap 验证，并通过 ICR 识别登录/签到中的点选验证码，实现雨云账户的自动每日签到以赚取积分。

## 功能特性

![Features](https://img.shields.io/badge/features-18+-orange.svg?style=flat-square)

### 核心功能
- ✅ 自动完成雨云账户登录
- ✅ 使用 ICR 模块进行验证码自动识别（旋转分析+模板匹配）
- ✅ 支持自定义随机延时（5-20秒），避免被系统识别为自动化脚本
- ✅ 支持在本地环境和 GitHub Actions 中运行
- ✅ Patchright 驱动真实 Google Chrome，无需 ChromeDriver
- ✅ 详细的日志记录，便于排查问题

### 多账户支持
- ✅ 支持多账户签到，每个账户独立运行，互不干扰
- ✅ 支持并发处理，可配置最大并发线程数
- ✅ 批量重试机制，等待所有账户完成后统一重试失败账户
- ✅ 账户处理间隔 5-15 秒随机延时

### 反检测（针对 Cap 验证）
- ✅ Patchright 在浏览器源码层抹除自动化标志（`navigator.webdriver`、CDP 泄漏），不依赖可被识破的 JS 指纹补丁
- ✅ 真实 UA / UA-CH / WebGL / 插件特征天然自洽，不伪造易穿帮的随机指纹
- ✅ 不做 locale / timezone / viewport 模拟：避免主线程与 Worker 特征不一致（Cap `worker_mismatch`）及窗口几何穿帮
- ✅ 人类化鼠标轨迹（贝塞尔移动 + hover 停留 + 按压时长）与逐字输入节奏
- ✅ Cap 状态机：实时读取组件状态并监听 challenge/redeem 请求，失败自动归因

### Cookie 缓存
- ✅ Cookie 缓存功能，支持免密登录
- ✅ GitHub Actions 缓存支持，持久化 Cookie

### 通知推送
- ✅ 支持统一通知，汇总所有账户签到结果
- ✅ 支持7种通知推送方式（Push+、SMTP、Bark、钉钉、飞书、Telegram、Server酱）

## 技术栈

![Python](https://img.shields.io/badge/Python-3.9+-3776AB?style=flat-square&logo=python&logoColor=white)
![Patchright](https://img.shields.io/badge/Patchright-1.64+-D97706?style=flat-square)
![OpenCV](https://img.shields.io/badge/OpenCV-4.9+-5C3EE8?style=flat-square&logo=opencv&logoColor=white)
![Chrome](https://img.shields.io/badge/Chrome-Latest-4285F4?style=flat-square&logo=google-chrome&logoColor=white)

- Python 3.9+
- Patchright 1.64+（Playwright 反检测分支，驱动系统 Chrome）
- ICR 验证码识别模块（旋转分析+模板匹配）
- OpenCV 图像处理
- Google Chrome 浏览器

## 安装步骤

### 1. 环境要求

![Requirements](https://img.shields.io/badge/requirements-Python%203.9%2B%20Chrome-blue.svg?style=flat-square)

- Python 3.9 或更高版本（Docker 与 GitHub Actions 使用 Python 3.13；本地建议 3.12 及以上，需能安装 Patchright 与 OpenCV wheel）
- Google Chrome 浏览器

### 2. 克隆项目

```bash
git clone https://github.com/chizw/Rainyun-Qiandao.git
cd Rainyun-Qiandao
```

### 3. 安装依赖

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. 配置浏览器

本项目使用 Patchright 直接驱动系统安装的 Google Chrome，无需下载或配置 ChromeDriver。

- Linux 无桌面环境：通过 `xvfb-run -a python rainyun.py` 提供虚拟显示；
- 如 Chrome 安装在非标准位置，可设置 `BROWSER_CHANNEL`（默认 `chrome`）或改为 `chromium`；
- 不要添加 `--disable-gpu`、`--disable-plugins` 一类参数：这些是自动化环境的强特征。

## 使用方法

### Docker 运行

镜像面向 `linux/amd64`，与 GitHub Actions 一样使用 Python 3.13、Google Chrome Stable，由 Patchright 直接驱动（无需 ChromeDriver），并由 Xvfb 提供 1920x1080 虚拟屏幕（浏览器使用 1280x720 真实窗口，避免窗口几何特征穿帮）。

镜像包当前为私有。拉取前请使用有包读取权限的 GitHub 账号登录 `ghcr.io`。

```bash
docker pull --platform linux/amd64 ghcr.io/jupiterfeng/rainyun-qiandao:latest
```

将下面这一行填入宿主机的定时任务，只需替换 `your_username` 和 `your_password`。每次触发执行一轮签到，容器退出后自动删除，命名卷会保留 Cookie。

```bash
docker run --rm --init -e 'RAINYUN_USER=your_username' -e 'RAINYUN_PASS=your_password' --mount source=rainyun-qiandao-cookies,target=/app/temp/cookies ghcr.io/jupiterfeng/rainyun-qiandao:latest
```

需要 SMTP 邮件通知时，定时任务可改用下面这条命令。示例使用 SSL 端口 465，`SMTP_EMAIL` 填登录及发件邮箱，`SMTP_PASSWORD` 填 SMTP 授权码或密码，`SMTP_NAME` 填发件人显示名称。通知默认发给 `SMTP_EMAIL`。

```bash
docker run --rm --init -e 'RAINYUN_USER=your_username' -e 'RAINYUN_PASS=your_password' -e 'SMTP_SERVER=smtp.example.com:465' -e 'SMTP_SSL=true' -e 'SMTP_EMAIL=you@example.com' -e 'SMTP_PASSWORD=your_smtp_auth_code' -e 'SMTP_NAME=雨云签到' --mount source=rainyun-qiandao-cookies,target=/app/temp/cookies ghcr.io/jupiterfeng/rainyun-qiandao:latest
```

如需指定其他收件人，在镜像名前加入 `-e 'SMTP_TO=recipient@example.com'`。已拉取过镜像的宿主机可先运行上面的 `docker pull` 命令更新 `latest`。

多账号可在定时任务环境中设置 `RAINYUN_USER` 和 `RAINYUN_PASS`，用实际换行分隔各账号和密码，并将命令中的两项 `-e` 参数改为 `-e RAINYUN_USER -e RAINYUN_PASS`。

### 本地运行

#### 方法一：通过环境变量配置

##### 单账户配置

```bash
# Windows (PowerShell)
$env:RAINYUN_USER = "your_username"
$env:RAINYUN_PASS = "your_password"

# Linux/macOS
export RAINYUN_USER="your_username"
export RAINYUN_PASS="your_password"

# 运行脚本
python rainyun.py
```

##### 多账户配置

支持多行格式，每行一个用户名/密码，数量需匹配：

```bash
# Windows (PowerShell)
$env:RAINYUN_USER = "user1`nuser2`nuser3"
$env:RAINYUN_PASS = "pass1`npass2`npass3"

# Linux/macOS
export RAINYUN_USER="user1\nuser2\nuser3"
export RAINYUN_PASS="pass1\npass2\npass3"

# 运行脚本
python rainyun.py
```

#### 方法二：通过 .env 文件配置（推荐）

创建 `.env` 文件（已添加到 .gitignore）：

```env
RAINYUN_USER=your_username
RAINYUN_PASS=your_password
DEBUG=false
LINUX_MODE=false
MAX_WORKERS=2
MAX_RETRIES=2
```

多账户配置：

```env
RAINYUN_USER=user1
user2
user3
RAINYUN_PASS=pass1
pass2
pass3
DEBUG=false
LINUX_MODE=false
MAX_WORKERS=2
MAX_RETRIES=2
```

### 使用 GitHub Actions 自动签到

![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-Automated-2088FF?style=flat-square&logo=github-actions&logoColor=white)

1. Fork 本仓库
2. 进入仓库的 `Settings` > `Secrets and variables` > `Actions`
3. 添加以下密钥：

| Secret名称 | 说明 | 必需 |
|-----------|------|------|
| RAINYUN_USER | 雨云用户名（支持多行，每行一个用户名） | ✅ |
| RAINYUN_PASS | 雨云密码（支持多行，每行一个密码，需与用户名数量匹配） | ✅ |

4. 可选的通知推送配置：

| Secret名称 | 说明 | 推送方式 |
|-----------|------|----------|
| PUSH_PLUS_TOKEN | Push+用户令牌 | 微信 |
| PUSH_PLUS_USER | Push+群组编码（可选） | 微信 |
| SMTP_SERVER | SMTP服务器地址 | 邮件 |
| SMTP_SSL | 是否使用SSL (true/false) | 邮件 |
| SMTP_EMAIL | SMTP 登录和发件邮箱 | 邮件 |
| SMTP_TO | 可选收件邮箱，留空时发送到 `SMTP_EMAIL` | 邮件 |
| SMTP_PASSWORD | 邮箱密码 | 邮件 |
| SMTP_NAME | 发件人姓名 | 邮件 |
| BARK_PUSH | Bark设备码或完整URL | iOS |
| DD_BOT_SECRET | 钉钉机器人密钥 | 钉钉 |
| DD_BOT_TOKEN | 钉钉机器人令牌 | 钉钉 |
| FSKEY | 飞书Webhook密钥 | 飞书 |
| TG_BOT_TOKEN | Telegram机器人令牌 | Telegram |
| TG_USER_ID | Telegram用户ID | Telegram |
| PUSH_KEY | Server酱密钥 | Server酱 |

5. 工作流将每天北京时间 07:30（UTC 23:30）自动运行，也可以手动触发（手动触发默认不推送通知，可在触发时勾选开启）

## 配置说明

### 环境变量

> 表中「默认值」为代码内置默认值；GitHub Actions 工作流会在 `rainyun-sign.yml` 中覆盖部分值。

| 变量名 | 说明 | 默认值 | 必需 |
|--------|------|--------|------|
| RAINYUN_USER | 雨云用户名（支持多行，每行一个用户名） | - | ✅ |
| RAINYUN_PASS | 雨云密码（支持多行，每行一个密码，需与用户名数量匹配） | - | ✅ |
| MAX_WORKERS | 最大并发线程数 | 3 | ❌ |
| MAX_RETRIES | 失败账号的最大重试轮数（总尝试次数 = 该值 + 1） | 2 | ❌ |
| CHECKIN_RETRY_WAIT | 每轮重试前的等待秒数 | 60 | ❌ |
| MAX_DELAY | 账号错峰启动的随机延时上限（秒，实际在 5 ~ 该值之间随机） | 15 | ❌ |
| TIMEOUT | 元素等待超时（**毫秒**） | 15000 | ❌ |
| CAP_TIMEOUT | 点击 Cap 验证后等待签到生效的秒数（含 PoW 求解时间） | 90 | ❌ |
| BROWSER_CHANNEL | Patchright 使用的浏览器通道：`chrome`（系统 Chrome）或 `chromium` | chrome | ❌ |
| WINDOW_SIZE | 浏览器真实窗口尺寸（宽,高）。不要用 Playwright viewport 模拟，否则会触发 Cap 窗口几何检查 | 1280,720 | ❌ |
| LINUX_MODE | 是否按 Linux 环境判断无头模式（有 `DISPLAY` 时仍用有头模式） | 按系统判断 | ❌ |
| HEADLESS | 是否强制启用无头模式。无桌面的 Linux 可通过 `xvfb-run -a python rainyun.py` 运行新版签到 | false | ❌ |
| DEBUG | 是否启用调试模式（true/false） | false | ❌ |
| NOTIFY_ONLY_FAILURE | 仅在有失败账号时推送通知（true/false） | false | ❌ |
| NOTIFY_ENABLED | 是否推送通知（设为 `false` 可静默运行，主要供手动调试使用） | true | ❌ |
| CHECKIN_MAX_RETRIES | `MAX_RETRIES` 的旧名称，仅在未设置 `MAX_RETRIES` 时生效 | 2 | ❌ |

### 关键设置

- 账号错峰启动：随机延时 5 ~ `MAX_DELAY` 秒（默认 5-15 秒）
- 元素等待超时：`TIMEOUT` 默认 15000 毫秒（即 15 秒）
- 页面加载超时：60 秒（避免页面挂起时长时间阻塞）
- Cap 验证结果等待：`CAP_TIMEOUT` 默认 90 秒；失败会标注类别（`cap_not_started` / `cap_challenge_failed` / `cap_solving_timeout` / `cap_token_rejected` / `cap_solved_but_unconfirmed`）
- 验证码识别使用 ICR 模块，支持旋转分析和模板匹配；验证码最多尝试 5 次
- 验证码图片全程内存传递，不写入共享文件，多账号并发互不影响

### 通知机制

为保证「失败一定有通知」且「每轮最多一条」，脚本内通知与工作流兜底通知互斥：

| 场景 | 工作流状态 | 通知来源 |
|------|-----------|---------|
| 签到正常结束（无论账号成败） | success | 脚本内汇总通知 |
| 全部账号失败 | failure | 脚本内汇总通知（已通知，工作流不再补发） |
| 环境失败（Python/依赖/Chrome 安装）或脚本崩溃 | failure | 工作流兜底通知（纯 curl，不依赖 Python） |
| 签到成功但通知渠道全部失败 | failure | 工作流兜底通知 |

- 通知内容包含运行时间（北京时间）、触发方式（定时任务/手动触发）、运行日志链接
- 手动触发工作流时，`notify` 输入默认关闭推送，避免调试干扰每日通知
- 兜底通知仅在脚本未能成功发出通知时发送；脚本会写入 `.notify_sent` 标记供工作流判断

## Cookie 缓存功能

### 本地缓存

- Cookie 保存在 `cookies/` 目录
- 每个账户使用独立的 Cookie 文件（基于用户名哈希）
- 支持 7 天免登录

### GitHub Actions 缓存

- 使用 `actions/cache` 持久化 Cookie
- 缓存键基于用户名生成
- 每次运行自动恢复和保存 Cookie

## 并发与重试机制

### 并发处理

```
开始并发处理 N 个账户...
    ↓
[Worker-1] 处理账户 1
[Worker-2] 处理账户 2  (并发执行)
    ↓
收集失败账户
    ↓
等待 5-15 秒
    ↓
第 1 轮重试失败账户
    ↓
...
```

### 重试策略

- 等待所有账户完成后统一重试失败账户
- 每轮重试前等待 `CHECKIN_RETRY_WAIT` 秒（默认 60 秒）
- 重试轮数由 `MAX_RETRIES` 控制（默认 2，即最多 3 次尝试）

## 测试

项目包含基础回归测试（标准库 `unittest`，不引入额外依赖，**不访问真实网络、不触发真实签到或推送**）：

```bash
# 在项目根目录执行
python -m unittest discover -s tests -v
```

覆盖范围：账号解析与配置校验、签到按钮定位（Playwright 假页面）、通知链路返回值、一言服务超时与失败处理、图像加载失败检测、验证码并发安全回归、Cap 状态机与失败归因、人类化点击主流程、旧版 Cookie 缓存迁移，以及反检测配置回归（禁止 locale/timezone/viewport 模拟与 init script 注入）。

## 常见问题

### 1. Linux 系统怎么使用？

参考 [Linux 环境配置指南](https://github.com/SerendipityR-2022/Rainyun-Qiandao/issues/1#issuecomment-3096198779)。

### 2. 找不到元素或等待超时（`TimeoutError`）

- 网页加载缓慢，尝试延长超时等待时间（`TIMEOUT`）
- 更换连接性更好的网络环境
- 日志中出现 `cap_solving_timeout` 时，可适当调大 `CAP_TIMEOUT`
- 日志中出现 `cap_token_rejected` / `cap_challenge_failed` 时，优先检查网络与 IP 环境是否被风控

### 3. 验证码识别失败

ICR 模块使用旋转分析和模板匹配算法，识别率较高。脚本会自动重试，多次尝试后通常能成功通过验证。

### 4. 依赖安装失败

确保 Python 版本为 3.9+，使用以下命令安装依赖：

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

如果遇到依赖冲突，可以尝试：

```bash
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

### 5. GitHub Actions 中 Chrome 初始化失败

- 确保系统安装了 Google Chrome（工作流会自动安装 `google-chrome-stable`）
- 检查 GitHub Actions 日志中的错误信息
- 无桌面环境必须通过 `xvfb-run` 启动有头 Chrome

### 6. 多账户并发时会互相干扰吗

不会。每个账号使用独立的 Patchright 实例与浏览器进程，互不共享端口与 Cookie 文件；写入 Cookie 采用临时文件 + 原子替换。

## GitHub Actions 优化

项目已集成 GitHub Actions 缓存功能，以加快每次运行的速度，主要缓存：

- Python 依赖
- Cookie 缓存

## 版本历史

### v3.0 (2026-12-11)

- ✨ 浏览器层由 Selenium + ChromeDriver 迁移到 Patchright + 真实 Google Chrome：在浏览器源码层抹除自动化标志，不再需要 ChromeDriver
- ✨ 移除 `stealth.min.js` 与随机指纹脚本：JS 猴补可被 `toString`/属性描述符识破，且伪造的 UA（Chrome 153）与容器真实 Chrome（159）不一致，反而成为检测破绽
- ✨ 新增人类化鼠标轨迹（贝塞尔移动、hover 停留、按压时长）与逐字输入，补齐 Cap 依赖的 pointer 事件链
- 🔒 不做 locale/timezone/viewport 覆盖：实测 Playwright 的 locale 模拟只改写主线程 `navigator.languages`，Worker 仍为原生值，Cap 服务端据此返回 `worker_mismatch`；viewport 模拟则会让窗口 outer 尺寸超出虚拟屏幕
- ✨ 新增 Cap 状态机与网络观测：点击后实时读取组件状态、记录 challenge/redeem 状态码，失败归因为 `cap_not_started` / `cap_challenge_failed` / `cap_solving_timeout` / `cap_token_rejected` / `cap_solved_but_unconfirmed` 等稳定类别
- ✨ 使用真实窗口（`WINDOW_SIZE`，默认 1280x720）+ Xvfb 1920x1080 虚拟屏幕，保证窗口几何自洽
- ✨ 新增 `CAP_TIMEOUT` 与 `BROWSER_CHANNEL` 配置；旧版 Selenium Cookie 缓存自动转换，无需重新登录
- 🐛 移除了 `--disable-gpu`、`--disable-plugins`、`--disable-extensions` 等会暴露自动化环境的启动参数
- 🧪 测试更新为 Playwright 假页面，新增 Cap 状态机、失败归因、Cookie 迁移与人类化点击回归

### v2.6 (2026-12-06)

- 🐛 修复签到完全失效：runner 镜像升级为 Ubuntu 26.04 后不再提供 Python 3.9 构建；改用 Python 3.15
- 🐛 修复雨云页面改版后签到按钮定位失效（`no such element`）：改为按可见文本多策略定位，并保留旧路径兜底
- 🐛 修复失败时可能收不到通知：通知渠道线程异常不再被静默吞掉，通知失败会如实上报并触发工作流兜底通知
- 🐛 修复多账号并发时验证码图片互相覆盖/删除：验证码图片改为内存传递
- 🐛 修复并发期间卸载 selenium 模块导致的重复导入，模块导入加锁
- 🐛 修复验证码处理无上限递归导致运行时长耗尽
- 🐛 修复账号未配置时使用占位凭据登录、重复用户名结果互相覆盖、Cookie 缓存失败时丢失全部缓存
- 🐛 修复 `MAX_RETRIES`、`CHROMEDRIVER_PATH` 配置此前未被代码读取
- 🔒 弱哈希 MD5 改为 SHA-256
- 🔒 日志中短用户名不再完整暴露
- ✨ 通知内容补充运行时间、触发方式与运行日志链接；手动触发默认不推送
- ✨ 工作流增加运行超时（30 分钟）与并发限制

### v2.5 (2026-02-23)

- ✨ 新增随机浏览器指纹功能
- ✨ 新增 Cookie 缓存功能，支持免密登录
- ✨ 新增并发处理支持，可配置最大线程数
- ✨ 新增批量重试机制，等待所有账户完成后统一重试
- ✨ 新增页面加载超时处理和重试机制
- 🐛 修复 GitHub Actions 中 Chrome 初始化失败问题
- 🐛 修复多账户并发时的端口冲突问题
- 🐛 修复登录流程检测问题
- 📝 更新 GitHub Actions 工作流配置

### v2.4 (2026-02-12)

- ✨ 新增云端版本配置

### v2.3 (2026-02-11)

- ✨ 新增 ICR 验证码识别模块（旋转分析+模板匹配）
- ✨ 支持多账户签到
- ✨ 集成 7 种通知推送方式
- 🐛 修复 wait 变量作用域问题
- 🐛 修复 ChromeDriver 执行格式错误
- 🐛 修复依赖冲突问题
- 📝 更新 GitHub Actions 配置

## 贡献指南

欢迎提交 Issue 和 Pull Request 来改进本项目：

1. Fork 本仓库
2. 创建您的特性分支 (`git checkout -b feature/amazing-feature`)
3. 提交您的更改 (`git commit -m 'Add some amazing feature'`)
4. 推送到分支 (`git push origin feature/amazing-feature`)
5. 开启一个 Pull Request

## 许可证

![License](https://img.shields.io/badge/license-GPL%20v3.0-green.svg?style=flat-square)

本项目采用 GNU GENERAL PUBLIC LICENSE 许可证 - 查看 [LICENSE](LICENSE) 文件了解详情。

## 免责声明

- 本工具仅用于学习和个人使用
- 使用本工具应遵守雨云官方的用户协议和相关规定
- 作者不对因使用本工具可能产生的任何后果负责

## 工具依赖

- [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) - 反检测的 Playwright 分支，驱动真实 Chrome
- [Playwright](https://playwright.dev/) - 浏览器自动化框架（Patchright 的上游）
- [OpenCV](https://opencv.org/) - 开源计算机视觉库

## 鸣谢

- [SerendipityR-2022](https://github.com/SerendipityR-2022) - 项目初始版本
- [LeapYa](https://github.com/LeapYa/Rainyun-Qiandao) - 多账号并发签到、浏览器指纹随机化注入、Cookie 持久化与失效检测、Docker ChromeDriver 适配逻辑

---

![GitHub last commit](https://img.shields.io/github/last-commit/chizw/Rainyun-Qiandao?style=flat-square)
![GitHub issues](https://img.shields.io/github/issues/chizw/Rainyun-Qiandao?style=flat-square)
![GitHub closed issues](https://img.shields.io/github/issues-closed/chizw/Rainyun-Qiandao?style=flat-square)

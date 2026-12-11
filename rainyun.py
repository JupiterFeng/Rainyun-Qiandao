import logging
import os
import random
import time
import sys
import threading
import json
import hashlib
import re
import subprocess
from datetime import datetime, timedelta, timezone

# 模块级 logger：原先仅在 __main__ 中赋值，模块级函数引用会导致 NameError，
# 也使本模块无法被导入复用或测试（实测 parse_accounts() 即触发 NameError）
logger = logging.getLogger(__name__)

def _safe_int_value(value, default, name="", min_value=None):
    """整数解析失败或低于下界时回退默认值，避免误配置导致整轮签到崩溃。

    min_value 用于拦截「能解析但语义非法」的值，例如 MAX_WORKERS=0 会让
    ThreadPoolExecutor 抛错、MAX_RETRIES=-1 会让重试循环一次都不执行。
    """
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        if value not in (None, ""):
            logger.warning(f"配置 {name}={value!r} 无效，使用默认值 {default}")
        return default
    if min_value is not None and parsed < min_value:
        logger.warning(f"配置 {name}={parsed} 小于允许下限 {min_value}，使用默认值 {default}")
        return default
    return parsed

def _safe_int_env(env_name, default, min_value=None):
    return _safe_int_value(os.getenv(env_name), default, env_name, min_value)

# 模块级配置（供导入复用与测试；语义与原 __main__ 定义保持一致）
timeout = _safe_int_env("TIMEOUT", 15000, min_value=1000) // 1000   # 等待超时（TIMEOUT 原以毫秒配置）
debug = os.getenv("DEBUG", "false").lower() == "true"
linux = os.getenv("LINUX_MODE", str(sys.platform.startswith("linux"))).lower() == "true"
user = os.getenv("RAINYUN_USER", "").split("|")[0]
pwd = os.getenv("RAINYUN_PASS", "").split("|")[0]

EARN_URL = "https://app.rainyun.com/account/reward/earn"
HOME_URL = "https://app.rainyun.com/"

_browser_modules = None
# 并发账号会同时首次调用 import_browser_modules，需串行化避免重复导入
_browser_lock = threading.Lock()

# 通知发送是否失败：供 __main__ 判断是否以非零退出，触发工作流兜底通知
notification_failed = False

def import_browser_modules():
    """惰性导入 Patchright（打补丁的 Playwright）。

    一期方案：不再使用 Selenium / ChromeDriver / stealth.min.js 猴补，也不伪造 UA。
    Patchright 在浏览器源码层抹除了自动化的可观测标志（navigator.webdriver、
    CDP Runtime 泄漏、--enable-automation 等），驱动真实 Google Chrome，
    因此 UA、UA-CH、WebGL、插件等所有环境特征天然自洽，无需也无法被
    「指纹脚本」伪造——伪造本身就是 Cap 交叉校验的破绽。
    """
    global _browser_modules
    if _browser_modules is None:
        with _browser_lock:
            if _browser_modules is None:
                from patchright.sync_api import (
                    sync_playwright,
                    TimeoutError as PlaywrightTimeoutError,
                    Error as PlaywrightError,
                )

                _browser_modules = {
                    'sync_playwright': sync_playwright,
                    'TimeoutError': PlaywrightTimeoutError,
                    'Error': PlaywrightError,
                }
    return _browser_modules

def setup_sigchld_handler():
    import signal

    def sigchld_handler(signum, frame):
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
                if pid == 0:
                    break
            except ChildProcessError:
                break
            except Exception:
                break

    if os.name == 'posix':
        signal.signal(signal.SIGCHLD, sigchld_handler)
        logger.info("已设置子进程自动回收机制")

def cleanup_zombie_processes():
    try:
        if os.name == 'posix':
            try:
                result = subprocess.run(['pgrep', '-f', 'chrome|chromedriver'],
                                      capture_output=True, text=True, timeout=5)
                if result.stdout:
                    pids = result.stdout.strip().split('\n')
                    zombie_count = 0

                    for pid in pids:
                        if pid:
                            try:
                                stat_result = subprocess.run(['ps', '-p', pid, '-o', 'stat='],
                                                           capture_output=True, text=True, timeout=2)
                                if 'Z' in stat_result.stdout:
                                    zombie_count += 1
                            except Exception as stat_error:
                                logger.debug(f"读取进程状态失败: {stat_error}")

                    if zombie_count > 0:
                        logger.info(f"检测到 {zombie_count} 个僵尸进程")
                        subprocess.run(['pkill', '-9', '-f', 'chrome.*--type='],
                                     timeout=5, stderr=subprocess.DEVNULL)
            except Exception as cleanup_error:
                logger.debug(f"僵尸进程扫描失败: {cleanup_error}")
    except Exception as e:
        logger.debug(f"僵尸进程清理失败: {e}")

def mask_username(username: str) -> str:
    """日志脱敏：短用户名不再完整暴露（原实现对 ≤6 字符的用户名直接回显全文）。"""
    if not username:
        return "***"
    if len(username) <= 6:
        return f"{username[0]}***"
    return f"{username[:3]}***{username[-3:]}"

def init_browser(proxy: str = None):
    """启动真实 Chrome（Patchright 驱动）。

    返回 (page, context, browser, playwright)，调用方负责按序关闭。

    刻意不添加 --disable-gpu / --disable-plugins / --disable-extensions 一类参数：
    这些是自动化环境的强特征（插件数=0、软件渲染等），会直接暴露给 Cap 的
    环境探针。只保留容器运行必需的 --no-sandbox 与 --disable-dev-shm-usage。
    """
    modules = import_browser_modules()
    headless = os.getenv("HEADLESS", "false").strip().lower() in ("1", "true", "yes")
    if not headless and linux and not os.getenv("DISPLAY"):
        headless = True

    launch_kwargs = {
        "channel": os.getenv("BROWSER_CHANNEL", "chrome") or "chrome",
        "headless": headless,
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    # 真实窗口尺寸：不能使用 Playwright 的 viewport 模拟——模拟会让
    # innerWidth/innerHeight 恰好等于 screen，同时 outerHeight 大于屏幕，
    # 触发 Cap 的 viewport_override / window_exceeds_screen 门禁检查。
    window_size = os.getenv("WINDOW_SIZE", "1280,720").strip()
    if re.match(r"^\d{3,4},\d{3,4}$", window_size):
        launch_kwargs["args"].append(f"--window-size={window_size}")
    if proxy:
        launch_kwargs["proxy"] = {"server": f"http://{proxy}"}
        logger.info(f"浏览器已配置代理: {proxy}")

    playwright = modules['sync_playwright']().start()
    try:
        browser = playwright.chromium.launch(**launch_kwargs)
        # 不覆盖 locale / timezone / color_scheme：Playwright 的 locale 模拟只改写
        # 主线程 navigator.languages（如 zh-CN），Worker 中仍是原生值（zh-CN,zh），
        # Cap 的 worker_mismatch 检查会据此判定浏览器被自动化工具接管。
        # 让浏览器完整继承系统环境，主线程与 Worker 天然一致。
        context = browser.new_context(
            no_viewport=True,
        )
        page = context.new_page()
        # 页面加载超时：避免 goto 在页面挂起时长时间阻塞
        page.set_default_timeout(timeout * 1000)
        page.set_default_navigation_timeout(60000)
    except Exception:
        try:
            playwright.stop()
        except Exception:
            pass
        raise

    logger.info(
        f"浏览器已启动: channel={launch_kwargs['channel']} headless={headless} "
        f"（真实浏览器环境，无指纹伪造）"
    )
    return page, context, browser, playwright

def _locator_text(locator):
    """读取元素可见文本；失败回退 textContent，仍失败返回空串。"""
    try:
        return (locator.inner_text() or "").strip()
    except Exception:
        try:
            return (locator.text_content() or "").strip()
        except Exception:
            return ""

def _poll_locators(page, selector, predicate, timeout_s, interval=0.3):
    """在 selector 的匹配集合中轮询 predicate，返回首个命中元素或 None。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            for element in page.locator(selector).all():
                try:
                    if element.is_visible() and predicate(element):
                        return element
                except Exception:
                    continue
        except Exception:
            pass
        time.sleep(interval)
    return None

# ---------------------------------------------------------------------------
# 三期：人类化鼠标轨迹
# ---------------------------------------------------------------------------

def _bezier(t, p0, p1, p2, p3):
    """三次贝塞尔曲线单点求值。"""
    u = 1 - t
    return (u ** 3) * p0 + 3 * (u ** 2) * t * p1 + 3 * u * (t ** 2) * p2 + (t ** 3) * p3

class HumanMouse:
    """带轨迹与按压时长的真实鼠标事件。

    Cap 的行为层检测关注事件链完整性（pointerenter/hover/mousedown/mouseup）
    与轨迹熵。元素级 click() 是单点零熵事件，容易被判为机器人；这里改用
    贝塞尔轨迹移动 + hover 停留 + 按下停留，模拟真人操作节奏。
    """

    def __init__(self, page):
        self.page = page
        self.x = random.uniform(320, 980)
        self.y = random.uniform(220, 620)

    def move_to(self, x, y):
        start_x, start_y = self.x, self.y
        steps = random.randint(14, 26)
        ctrl1_x = start_x + (x - start_x) * random.uniform(0.15, 0.45)
        ctrl1_y = max(0.0, start_y + random.uniform(-90, 90))
        ctrl2_x = start_x + (x - start_x) * random.uniform(0.55, 0.85)
        ctrl2_y = max(0.0, y + random.uniform(-90, 90))
        for step in range(1, steps + 1):
            t = step / steps
            ease = t * t * (3 - 2 * t)  # smoothstep，接近真人先加速后减速
            px = _bezier(ease, start_x, ctrl1_x, ctrl2_x, x)
            py = _bezier(ease, start_y, ctrl1_y, ctrl2_y, y)
            self.page.mouse.move(px, py)
            self.x, self.y = px, py
            time.sleep(random.uniform(0.006, 0.018))

    def click_at(self, x, y, hover=(0.25, 0.8)):
        self.move_to(x, y)
        time.sleep(random.uniform(*hover))
        self.page.mouse.down()
        time.sleep(random.uniform(0.07, 0.16))
        self.page.mouse.up()

    def click_locator(self, locator, hover=(0.25, 0.8), read_pause=None):
        """移动并点击定位器。read_pause 模拟点击前阅读/犹豫停顿。"""
        try:
            locator.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        if read_pause:
            time.sleep(random.uniform(*read_pause))
        try:
            box = locator.bounding_box()
        except Exception:
            box = None
        if not box or box.get("width", 0) <= 0 or box.get("height", 0) <= 0:
            # 无法取到几何信息时退回 Playwright 的真实输入事件（仍非 JS click）
            locator.click(timeout=5000)
            return
        # 落点取元素内部随机位置，而非恒为几何中心
        x = box["x"] + box["width"] * random.uniform(0.35, 0.65)
        y = box["y"] + box["height"] * random.uniform(0.35, 0.65)
        self.click_at(x, y, hover=hover)

# ---------------------------------------------------------------------------
# 三期：Cap 组件状态机与网络观测
# ---------------------------------------------------------------------------

CAP_CLAIM_KEYWORDS = ("领取", "签到", "claim")
CAP_SOLVED_KEYWORDS = ("verified", "solved", "success", "验证通过", "已验证", "验证成功", "已通过", "通过验证")
CAP_ERROR_KEYWORDS = ("error", "fail", "expired", "失败", "错误", "过期", "拒绝", "重试")
CAP_SOLVING_KEYWORDS = ("solving", "loading", "pending", "running", "验证中", "正在验证", "计算中", "请稍候")

def classify_cap_state(text=None, class_attr="", data_attr=""):
    """把 Cap 组件（含 Shadow DOM）的可观测特征归类为状态机状态。

    返回：solved / error / solving / triggered / unknown。
    判定顺序为 solved → error → solving：Cap 成功态常同时含「验证」字样，
    必须先判定成功；error 优先于 solving，避免「验证失败」被判为进行中。
    """
    blob = f"{text or ''} {class_attr or ''} {data_attr or ''}".lower()
    if any(keyword in blob for keyword in CAP_SOLVED_KEYWORDS):
        return "solved"
    if any(keyword in blob for keyword in CAP_ERROR_KEYWORDS):
        return "error"
    if any(keyword in blob for keyword in CAP_SOLVING_KEYWORDS):
        return "solving"
    if any(keyword in blob for keyword in CAP_CLAIM_KEYWORDS) or "验证" in blob or "verify" in blob:
        return "triggered"
    return "unknown"

def read_cap_state(page):
    """读取 cap-widget 当前状态；Playwright 的 CSS 选择器会自动穿透开放 Shadow DOM。"""
    try:
        widget = page.locator("cap-widget").first
        if widget.count() == 0:
            return "absent"
        if not widget.is_visible():
            return "hidden"
        class_attr = widget.get_attribute("class") or ""
        data_blob = ""
        for attr_name in ("data-state", "data-status", "aria-label", "title"):
            value = widget.get_attribute(attr_name)
            if value:
                data_blob += f" {attr_name}={value}"
        return classify_cap_state(_locator_text(widget), class_attr, data_blob)
    except Exception:
        return "unknown"

CAP_NETWORK_HINT = re.compile(r"(cap|captcha|challenge|pow)", re.I)

class CapNetworkMonitor:
    """记录 Cap 相关请求的状态码（只记录 URL 路径与状态，不记录 token/查询串）。

    用于失败归因：challenge 下发失败 / token 兑换被拒 / 求解超时，
    避免再出现「点了按钮，干等 60 秒，不知道卡在哪一层」。
    """

    def __init__(self):
        self.events = []

    def attach(self, page):
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)

    def _record(self, url, status, body="", method=""):
        try:
            safe_url = (url or "").split("?")[0][:150]
            if not CAP_NETWORK_HINT.search(safe_url):
                return
            event = {"url": safe_url, "status": status, "method": method}
            if body:
                # 仅用于失败归因的短错误体（如 "invalid solution"），截断避免写入大段内容
                event["body"] = body[:200]
            self.events.append(event)
            if len(self.events) > 40:
                self.events.pop(0)
        except Exception:
            pass

    def _on_response(self, response):
        try:
            body = ""
            if isinstance(response.status, int) and response.status >= 400:
                try:
                    body = (response.text() or "").strip()
                except Exception:
                    body = ""
            self._record(response.url, response.status, body,
                         getattr(response.request, "method", ""))
        except Exception:
            pass

    def _on_request_failed(self, request):
        try:
            self._record(request.url, "failed", "", getattr(request, "method", ""))
        except Exception:
            pass

    def statuses(self):
        return [event["status"] for event in self.events]

def _cap_failure_code(cap_clicked, solved_seen, events):
    """把 Cap 观测结果归因为稳定、可统计的失败类别。

    events 为 CapNetworkMonitor.events（含 url/status），按 URL 区分
    challenge 下发失败与 redeem 兑换被拒，避免把「token 被拒」误报为「挑战失败」。
    """
    statuses = []
    redeem_rejected = False
    challenge_rejected = False
    network_error = False
    for event in events or []:
        status = event.get("status")
        url = event.get("url", "")
        statuses.append(status)
        if status == "failed" or (isinstance(status, int) and status >= 500):
            network_error = True
        if isinstance(status, int) and 400 <= status < 500:
            if "redeem" in url:
                redeem_rejected = True
            elif "challenge" in url:
                challenge_rejected = True
    client_error = any(isinstance(status, int) and 400 <= status < 500 for status in statuses)

    if not cap_clicked:
        return "cap_not_started"
    if redeem_rejected:
        return "cap_token_rejected"
    if solved_seen:
        return "cap_token_rejected" if client_error else "cap_solved_but_unconfirmed"
    if challenge_rejected or network_error or client_error:
        return "cap_challenge_failed"
    return "cap_solving_timeout"

CAP_FAILURE_MESSAGES = {
    "cap_not_started": "未找到可点击的 Cap 验证按钮（cap_not_started）",
    "cap_challenge_failed": "Cap 验证挑战下发失败（cap_challenge_failed）",
    "cap_solving_timeout": "Cap 验证求解超时（cap_solving_timeout）",
    "cap_token_rejected": "Cap 验证结果被服务器拒绝（cap_token_rejected）",
    "cap_solved_but_unconfirmed": "Cap 已通过但签到状态未更新（cap_solved_but_unconfirmed）",
}

def dump_cap_diagnostics(page, monitor, logger_adapter):
    """输出 Cap 状态机诊断：组件状态 + 最近网络请求状态码（脱敏）。"""
    try:
        logger_adapter.warning(f"Cap 诊断 | 组件状态: {read_cap_state(page)}")
        events = monitor.events if monitor else []
        if not events:
            logger_adapter.warning("Cap 诊断 | 未观察到 Cap 相关网络请求")
        for event in events[-8:]:
            suffix = f" | 响应: {event['body']}" if event.get("body") else ""
            logger_adapter.warning(
                f"Cap 诊断 | {event.get('method', '')} {event['status']} {event['url']}{suffix}")
    except Exception as diag_error:
        logger_adapter.warning(f"Cap 诊断输出失败: {type(diag_error).__name__}")

def dismiss_modal_confirm(page, timeout_s):
    """关闭弹窗中的「确认」按钮；不存在时静默返回 False。"""
    modules = import_browser_modules()
    wait_ms = max(100, min(timeout_s if timeout_s is not None else timeout, 5) * 1000)
    try:
        confirm = page.locator(
            "xpath=//footer[contains(@id,'modal') and contains(@id,'footer')]"
            "//button[contains(normalize-space(.), '确认')]"
        ).first
        confirm.wait_for(state="visible", timeout=wait_ms)
        try:
            confirm.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        time.sleep(0.2)
        confirm.click(timeout=3000)
        logger.info("已关闭弹窗：确认")
        time.sleep(0.5)
        return True
    except modules['TimeoutError']:
        pass
    except Exception:
        pass

    try:
        confirm = page.locator(
            "xpath=//button[contains(normalize-space(.), '确认') and contains(@class,'btn')]"
        ).first
        confirm.click(timeout=2000)
        logger.info("已关闭弹窗：确认")
        time.sleep(0.5)
        return True
    except Exception:
        return False

# 「可点击领取」与「已完成」文案。判定顺序必须是 done 优先：
# 「已签到」包含「签到」，若先判 claim 会导致重复点击。
CLAIM_KEYWORDS = ("领取奖励", "签到")
DONE_KEYWORDS = ("已领取", "已签到", "已完成")

CHECKIN_TASK_CSS = "button.daily-check-in-task"
CHECKIN_REWARD_CSS = "button.daily-check-in__reward"
CHECKIN_STATUS_CSS = ".daily-check-in__status"
CHECKIN_REWARD_PATTERN = re.compile(r"(?<![\d.,])500\s*(?:积分|分)")

def classify_checkin_button(text):
    """把按钮文案归类为 claim / done / empty / unknown。

    原实现只在文案精确等于「领取奖励」时点击，其余（含空字符串）一律当作
    「今日已签到」并返回成功，造成假成功：按钮改成「签到」「立即领取奖励」
    或文本为空时，账号被报告为已签到但实际没签，也不会重试。

    返回值：
      claim   —— 尚未签到，需要点击
      done    —— 已签到，不点击
      empty   —— 文本为空，无法判断（不得判为成功）
      unknown —— 无法识别的文案（不得判为成功）
    """
    normalized = (text or "").strip()
    if not normalized:
        return "empty"
    if any(keyword in normalized for keyword in DONE_KEYWORDS):
        return "done"
    if any(keyword in normalized for keyword in CLAIM_KEYWORDS):
        return "claim"
    return "unknown"

def find_earn_element(page):
    """多策略定位签到按钮。

    原先使用绝对路径 XPath（//*[@id="app"]/div[1]/.../span[2]/a），页面结构一变更即失效
    （雨云改版后报 no such element）。此处改为按可见文本匹配，不依赖层级结构，
    最后才回退旧绝对路径，以便兼容新旧页面。

    选择器按「精确文本 → 包含匹配 → 旧路径」排序，并排除导航/页眉/页脚，
    避免命中页面上其他含「签到」字样的无关链接（例如导航栏的「签到中心」）。
    """
    not_nav = ("not(ancestor::nav) and not(ancestor::header) and "
               "not(ancestor::footer) and not(ancestor::aside)")
    candidates = []
    for keyword in ("领取奖励", "已领取", "已签到", "签到"):
        for tag in ("a", "button"):
            candidates.append(f"xpath=//{tag}[normalize-space(.)='{keyword}' and {not_nav}]")
    for keyword in ("领取奖励", "已领取", "已签到", "签到"):
        for tag in ("a", "button"):
            candidates.append(f"xpath=//{tag}[contains(normalize-space(.), '{keyword}') and {not_nav}]")
    candidates.append(
        "xpath=//*[@id='app']/div[1]/div[3]/div[2]/div/div/div[2]/div[2]/div/div/div/div[1]"
        "/div/div[1]/div/div[1]/div/span[2]/a"
    )
    for selector in candidates:
        try:
            for element in page.locator(selector).all():
                if element.is_visible():
                    logger.info(f"签到按钮定位成功，使用选择器: {selector}")
                    return element
        except Exception:
            continue
    return None

def locate_checkin_task(page):
    """优先等待新版每日签到按钮，兼容旧版领取入口。

    新版按钮在慢网络下可能晚于固定等待窗口渲染；一次性判定失败会把
    「页面还没画完」误报成「页面改版」。这里先在较长窗口内等待按钮，
    再在额外窗口内轮询文本入口，避免单次瞬时慢加载导致整天漏签。
    """
    modules = import_browser_modules()
    try:
        task = page.locator(CHECKIN_TASK_CSS).first
        task.wait_for(state="visible", timeout=max(timeout, 15) * 1000)
        return task, True
    except modules['TimeoutError']:
        pass

    deadline = time.monotonic() + max(10, timeout)
    while time.monotonic() < deadline:
        element = find_earn_element(page)
        if element is not None:
            return element, False
        time.sleep(1)
    return None, False

def claim_checkin_reward(page, human, logger_adapter):
    """点击「500 积分」并触发 Cap 验证。返回是否成功点击了 Cap 按钮。"""

    def is_reward(element):
        return element.is_enabled() and bool(CHECKIN_REWARD_PATTERN.search(_locator_text(element)))

    modules = import_browser_modules()
    reward = _poll_locators(page, CHECKIN_REWARD_CSS, is_reward, min(timeout, 15))
    if reward is None:
        logger_adapter.warning("签到弹窗中未找到可领取的「500 积分」选项")
        return False

    human.click_locator(reward, hover=(0.25, 0.8), read_pause=(0.2, 0.6))

    trigger = page.locator("cap-widget .captcha-trigger").first
    try:
        trigger.wait_for(state="visible", timeout=min(timeout, 10) * 1000)
    except modules['TimeoutError']:
        logger_adapter.info("未找到可点击的 Cap 验证按钮，继续等待领取结果")
        return False

    human.click_locator(trigger, hover=(0.4, 1.0), read_pause=(0.3, 1.1))
    logger_adapter.info("已点击 Cap 验证按钮（人类化轨迹）")
    return True

def find_login_button(page):
    """多策略定位登录按钮。

    原实现只用绝对路径 XPath（//*[@id="app"]/div[1]/div[1]/div/div[2]/fade/div/div/span/form/button），
    与签到按钮同类脆弱：Cookie 失效需要重新登录时，登录页一改版即 TimeoutException。
    """
    candidates = [
        "css=form button[type='submit']",
        "css=form input[type='submit']",
        "xpath=//form//button[contains(normalize-space(.), '登录')]",
        "xpath=//button[contains(normalize-space(.), '登录')]",
        "xpath=//form//button",
        "xpath=//*[@id='app']/div[1]/div[1]/div/div[2]/fade/div/div/span/form/button",
    ]
    for selector in candidates:
        try:
            for element in page.locator(selector).all():
                if element.is_visible():
                    logger.info(f"登录按钮定位成功，使用选择器: {selector}")
                    return element
        except Exception:
            continue
    return None

def dump_page_hints(page, keywords=("领取", "奖励", "签到", "积分")):
    """页面结构诊断：只输出标签结构与关键字命中次数，不输出页面文本内容。

    已登录页面可能含账号名、邮箱、积分等隐私数据，写入运行日志后对所有
    可查看日志的人可见，因此仅输出结构性信息。
    """
    log = logging.getLogger(__name__)
    try:
        html = page.content() or ""
        # URL 去掉查询串与片段，避免泄漏 token 等参数
        safe_url = (page.url or "").split("?")[0].split("#")[0]
        log.warning(f"页面诊断 | URL: {safe_url} | HTML 长度: {len(html)}")
        for keyword in keywords:
            log.warning(f"页面诊断 | 关键字[{keyword}] 出现次数: {html.count(keyword)}")
        # 仅提取标签名与 id/class 属性，不含任何文本节点
        structures = re.findall(r'<([a-zA-Z][\w-]*)[^>]*?\b(?:id|class)="([^"]{0,60})"', html)
        seen = []
        for tag, attr in structures:
            item = f"{tag}[{attr}]"
            if item not in seen:
                seen.append(item)
            if len(seen) >= 40:
                break
        log.warning(f"页面诊断 | 结构标签(前{len(seen)}个): {', '.join(seen)}")
    except Exception as diag_error:
        log.warning(f"页面诊断输出失败: {type(diag_error).__name__}")

def _cookie_storage_path(account_id):
    account_hash = hashlib.sha256(account_id.encode()).hexdigest()[:16]
    return os.path.join("temp", "cookies", f"{account_hash}.json")

def save_cookies(page, account_id):
    """保存 Playwright 上下文 Cookie（原子写入，兼容并发账号）。"""
    if not account_id:
        return
    os.makedirs("temp/cookies", exist_ok=True)
    cookie_path = _cookie_storage_path(account_id)
    tmp_path = None

    try:
        cookies = page.context.cookies()
        # 先写临时文件再原子替换：配置中用户名重复时，多个并发任务会写同一路径，
        # 直接用 'w' 打开会互相截断 JSON，导致下次无法加载 Cookie
        tmp_path = f"{cookie_path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(cookies, f, ensure_ascii=False)
        os.replace(tmp_path, cookie_path)
        logger.info("Cookie 已保存到本地")
    except Exception as e:
        logger.warning(f"保存 Cookie 失败: {type(e).__name__}")
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass

def _normalize_cookie_for_playwright(cookie):
    """把旧版 Selenium 格式的 Cookie 转换为 Playwright add_cookies 可接受的结构。

    历史缓存文件（temp/cookies/*.json）是 Selenium 写出的，字段为 expiry/sameSite 等；
    转换后无需用户清空缓存即可继续使用。
    """
    if not isinstance(cookie, dict) or not cookie.get("name"):
        return None
    name = cookie["name"]

    normalized = {"name": name, "value": cookie.get("value", "")}
    if cookie.get("url"):
        normalized["url"] = cookie["url"]
    elif cookie.get("domain"):
        normalized["domain"] = cookie["domain"]
        normalized["path"] = cookie.get("path") or "/"
    else:
        # 旧 Cookie 缺少域名时，默认归属雨云主域
        normalized["url"] = HOME_URL

    if cookie.get("expiry") is not None:
        normalized["expires"] = float(cookie["expiry"])
    elif cookie.get("expires") is not None:
        normalized["expires"] = float(cookie["expires"])

    if "httpOnly" in cookie:
        normalized["httpOnly"] = bool(cookie["httpOnly"])
    if "secure" in cookie:
        normalized["secure"] = bool(cookie["secure"])

    same_site = cookie.get("sameSite")
    if same_site:
        mapping = {"lax": "Lax", "strict": "Strict", "none": "None"}
        normalized["sameSite"] = mapping.get(str(same_site).lower(), "Lax")
    return normalized

def load_cookies(page, account_id):
    """加载本地 Cookie；兼容旧版 Selenium 缓存格式。"""
    if not account_id:
        return False
    cookie_path = _cookie_storage_path(account_id)

    if not os.path.exists(cookie_path):
        logger.info("未找到本地 Cookie，将使用账号密码登录")
        return False

    try:
        with open(cookie_path, 'r', encoding='utf-8') as f:
            raw_cookies = json.load(f)

        if not isinstance(raw_cookies, list):
            logger.warning("加载 Cookie 失败: 文件格式不是列表")
            return False

        cookies = [
            item for item in (_normalize_cookie_for_playwright(c) for c in raw_cookies)
            if item is not None
        ]
        if not cookies:
            logger.warning("加载 Cookie 失败: 无有效条目")
            return False

        page.goto(HOME_URL)
        time.sleep(1)

        try:
            page.context.add_cookies(cookies)
        except Exception as add_error:
            # 部分字段不兼容时逐条添加，避免一条坏 Cookie 拖垮整个会话
            logger.warning(f"批量写入 Cookie 失败，改为逐条写入: {type(add_error).__name__}")
            for cookie in cookies:
                try:
                    page.context.add_cookies([cookie])
                except Exception:
                    continue

        logger.info("已加载本地 Cookie")
        return True
    except Exception as e:
        logger.warning(f"加载 Cookie 失败: {e}")
        return False

def download_captcha_img(page, frame):
    """下载腾讯点选验证码的背景图与图标精灵图（全程内存，不落地共享文件）。"""
    try:
        current_ua = page.evaluate("navigator.userAgent")
    except Exception:
        current_ua = None

    slide_bg = frame.locator("#slideBg").first
    slide_bg.wait_for(state="visible", timeout=10_000)
    img1_url = get_url_from_style(slide_bg.get_attribute("style"))
    logger.info("开始下载验证码图片(1): " + img1_url)
    bg_bytes = download_image_bytes(img1_url, user_agent=current_ua)

    sprite = frame.locator("xpath=//*[@id='instruction']/div/img").first
    img2_url = sprite.get_attribute("src")
    logger.info("开始下载验证码图片(2): " + img2_url)
    sprite_bytes = download_image_bytes(img2_url, user_agent=current_ua)

    return bg_bytes, sprite_bytes

def download_image_bytes(url, user_agent=None):
    """下载图片并返回 bytes；不写文件，避免并发账号共用文件名的竞争。"""
    import requests

    headers = {}
    if user_agent:
        headers['User-Agent'] = user_agent

    try:
        response = requests.get(url, headers=headers, timeout=10)
        if response.status_code == 200:
            return response.content
        logger.error(f"下载图片失败！状态码: {response.status_code}")
        return None
    except Exception as e:
        logger.error(f"下载图片异常: {e}")
        return None

def process_captcha(page, frame, attempt=1, max_attempts=5):
    """处理腾讯点选验证码（ICR 识别 + 人类化点击）。

    frame 可以是 Frame 或 FrameLocator；元素 bounding_box 返回主页面视口坐标，
    因此统一用 page.mouse 点击。
    """
    import ICR
    modules = import_browser_modules()

    try:
        frame.locator("#slideBg").first.wait_for(state="visible", timeout=10_000)
    except modules['TimeoutError']:
        logger.info("未检测到可处理验证码内容，跳过验证码处理")
        return

    bg_bytes, sprite_bytes = download_captcha_img(page, frame)

    positions = []
    if bg_bytes and sprite_bytes:
        try:
            positions = ICR.find_part_positions(bg_bytes, sprite_bytes, 'template')
        except Exception as ocr_error:
            logger.error(f"验证码识别异常: {ocr_error}")
    else:
        logger.error("验证码图片下载失败")

    if positions:
        logger.info(f"识别到 {len(positions)} 个图案位置")
        human = HumanMouse(page)
        for i, (x, y) in enumerate(positions):
            logger.info(f"图案 {i + 1} 位于 ({int(x)}, {int(y)})")
            slide_bg = frame.locator("#slideBg").first
            style = slide_bg.get_attribute("style")

            m_width = re.search(r'width:\s*([\d.]+)px', style or "")
            m_height = re.search(r'height:\s*([\d.]+)px', style or "")
            if not m_width or not m_height:
                raise RuntimeError(f"无法从验证码元素样式解析尺寸: {style!r}")
            bg_width = float(m_width.group(1))
            bg_height = float(m_height.group(1))

            # 直接用内存字节解码，避免并发下共享文件被覆盖/删除
            captcha = ICR.load_image(bg_bytes)
            if captcha is None:
                raise RuntimeError("验证码图片解析失败（内容损坏）")
            raw_w, raw_h = captcha.shape[1], captcha.shape[0]

            final_x = int(x / raw_w * bg_width - bg_width / 2)
            final_y = int(y / raw_h * bg_height - bg_height / 2)

            box = slide_bg.bounding_box()
            if not box:
                raise RuntimeError("验证码元素不可见，无法计算点击坐标")
            human.click_at(
                box["x"] + box["width"] / 2 + final_x,
                box["y"] + box["height"] / 2 + final_y,
                hover=(0.12, 0.35),
            )
            time.sleep(random.uniform(0.5, 1.3))

        confirm = frame.locator("xpath=//*[@id='tcStatus']/div[2]/div[2]/div/div").first
        logger.info("提交验证码")
        confirm.wait_for(state="visible", timeout=10_000)
        human.click_locator(confirm, hover=(0.15, 0.4))
        time.sleep(5)
        result = frame.locator("xpath=//*[@id='tcOperation']").first
        result.wait_for(state="visible", timeout=10_000)
        # class 改为包含判断：精确相等在 class 顺序或新增类名时会误判失败
        if 'show-success' in (result.get_attribute("class") or ""):
            logger.info("验证码通过")
            return
        logger.error("验证码未通过，正在重试")
    else:
        logger.error("验证码识别失败，正在重试")

    if attempt >= max_attempts:
        # 原实现无条件递归且无上限：验证码持续失败会递归到 RecursionError
        # 或撞上工作流超时上限。改为有限次数后向上抛出，由账号级重试兜底
        raise RuntimeError(f"验证码连续 {attempt} 次尝试未通过，放弃本次处理")

    reload_button = frame.locator("#reload").first
    time.sleep(5)
    reload_button.click()
    time.sleep(5)
    process_captcha(page, frame, attempt + 1, max_attempts)

def _find_tencent_captcha_frame(page):
    """在页面子 frame 中寻找腾讯验证码（#slideBg 仅存在于验证码 iframe）。"""
    try:
        frames = page.frames
        main_frame = page.main_frame
    except Exception:
        return None
    for frame in frames:
        if frame == main_frame:
            continue
        try:
            slide_bg = frame.locator("#slideBg")
            if slide_bg.count() > 0 and slide_bg.first.is_visible():
                return frame
        except Exception:
            continue
    return None

def get_url_from_style(style):
    # 与验证码样式解析同理：re.search 返回 None 时直接 .group(1) 会抛误导性 AttributeError
    match = re.search(r'url\(["\']?(.*?)["\']?\)', style or "")
    if not match:
        raise RuntimeError(f"无法从样式解析图片地址: {style!r}")
    return match.group(1)

def read_points(page):
    """读取当前积分；失败返回 None。

    积分属于展示信息，且其 XPath 为绝对路径（改版易失效），
    因此读取失败不应影响签到结论。
    """
    try:
        raw = page.locator(
            "xpath=//*[@id='app']/div[1]/div[3]/div[2]/div/div/div[2]/div[1]/div[1]/div/p/div/h3"
        ).first.text_content(timeout=2000)
        digits = ''.join(re.findall(r'\d+', raw or ""))
        return int(digits) if digits else None
    except Exception as points_error:
        logger.debug(f"读取积分失败: {type(points_error).__name__}")
        return None

def wait_for_checkin_result(page, is_new_ui, points_before, logger_adapter,
                             cap_monitor=None, cap_clicked=False):
    """等待签到生效并归因失败原因。

    返回 (verified_by, failure_code)：
      verified_by —— 命中的成功依据文案；未确认时为 None
      failure_code —— 未确认时的失败类别（见 CAP_FAILURE_MESSAGES）
    """
    modules = import_browser_modules()
    confirm_timeout = _safe_int_env("CAP_TIMEOUT", 90, min_value=10) if is_new_ui else 8
    deadline = time.monotonic() + confirm_timeout
    captcha_handled = False
    modal_dismissed = False
    solved_seen = False

    while time.monotonic() < deadline:
        try:
            if is_new_ui:
                for status in page.locator(CHECKIN_STATUS_CSS).all():
                    if status.is_visible() and "已领取" in _locator_text(status):
                        return "签到弹窗显示已领取", None
                for task in page.locator(CHECKIN_TASK_CSS).all():
                    if task.is_visible() and classify_checkin_button(_locator_text(task)) == "done":
                        return "每日签到入口显示已完成", None
                if cap_clicked:
                    state = read_cap_state(page)
                    if state == "solved":
                        solved_seen = True
                    elif state == "error":
                        logger_adapter.warning("Cap 组件报告验证失败")
                        return None, ("cap_token_rejected" if solved_seen else "cap_challenge_failed")
            else:
                task = find_earn_element(page)
                if task is not None and classify_checkin_button(_locator_text(task)) == "done":
                    return "签到按钮显示已领取或已签到", None
                points_after = read_points(page)
                if points_before is not None and points_after is not None and points_after > points_before:
                    return f"积分 {points_before} -> {points_after}", None

            if not modal_dismissed:
                modal_dismissed = dismiss_modal_confirm(page, 0)
            if not captcha_handled:
                frame = _find_tencent_captcha_frame(page)
                if frame is not None:
                    logger_adapter.info("处理签到验证码")
                    # 先标记已处理：即使识别/提交失败也不要在每轮轮询里重复触发验证码流程
                    captcha_handled = True
                    try:
                        process_captcha(page, frame)
                    except Exception as captcha_error:
                        logger_adapter.warning(f"签到验证码处理失败: {type(captcha_error).__name__}")
                    # 验证码可能耗时较长，处理完成后重置确认截止时间
                    deadline = time.monotonic() + confirm_timeout
        except modules['TimeoutError']:
            pass
        except Exception as loop_error:
            logger_adapter.debug(f"签到结果轮询异常: {type(loop_error).__name__}")
        time.sleep(0.5)

    if not is_new_ui:
        return None, "unconfirmed"
    events = cap_monitor.events if cap_monitor else []
    return None, _cap_failure_code(cap_clicked, solved_seen, events)

def run_checkin(account_user=None, account_pwd=None):
    current_user = account_user or user
    current_pwd = account_pwd or pwd
    page = context = browser = playwright = None
    retry_stats = {'count': 0}
    logged_in = False

    masked_user = mask_username(current_user)

    class PrefixAdapter(logging.LoggerAdapter):
        def process(self, msg, kwargs):
            return '[%s] %s' % (self.extra['prefix'], msg), kwargs

    logger_adapter = PrefixAdapter(logger, {'prefix': masked_user})

    try:
        logger_adapter.info(f"开始执行签到任务...")

        logger_adapter.info("初始化浏览器（真实 Chrome + Patchright，无指纹伪造）")
        page, context, browser, playwright = init_browser()
        human = HumanMouse(page)

        load_cookies(page, current_user)
        logger_adapter.info("正在跳转积分页...")
        page.goto(EARN_URL)
        modules = import_browser_modules()
        # 应用的会话恢复是异步的：携带有效 Cookie 时也会先短暂落在 /auth/login，
        # 随后才跳回目标页。固定 sleep 后立即判断会把「跳转瞬间」误判为 Cookie 失效，
        # 进而卡在已消失的登录表单上。这里等待 URL 稳定（真正失效则超时后走登录流程）。
        try:
            page.wait_for_url(lambda url: "/auth/login" not in url, timeout=6000)
        except modules['TimeoutError']:
            pass
        time.sleep(1)

        if "/auth/login" in page.url:
            logger_adapter.info("Cookie 已失效，使用账号密码登录")

            try:
                username = page.locator("[name='login-field']").first
                password = page.locator("[name='login-password']").first
                username.wait_for(state="visible", timeout=timeout * 1000)
                password.wait_for(state="visible", timeout=timeout * 1000)
            except modules['TimeoutError']:
                logger_adapter.error("登录表单加载超时")
                return {
                    'status': False, 'msg': '登录表单加载超时', 'points': 0,
                    'username': masked_user,
                    'retries': retry_stats['count']
                }

            login_button = find_login_button(page)
            if login_button is None:
                logger_adapter.error("未定位到登录按钮")
                dump_page_hints(page)
                return {
                    'status': False, 'msg': '未找到登录按钮（页面结构可能已更新）', 'points': 0,
                    'username': masked_user,
                    'retries': retry_stats['count']
                }

            # 逐字输入并带随机间隔，避免一次性填充的零熵特征
            username.click()
            username.fill("")
            username.press_sequentially(current_user, delay=random.randint(55, 120))
            password.click()
            password.press_sequentially(current_pwd, delay=random.randint(55, 120))
            human.click_locator(login_button, hover=(0.3, 1.0), read_pause=(0.4, 1.2))

            try:
                captcha_frame = page.frame_locator("iframe#tcaptcha_iframe_dy")
                captcha_frame.locator("#slideBg").first.wait_for(
                    state="visible", timeout=min(timeout, 10) * 1000)
                logger_adapter.warning("触发验证码！")
                process_captcha(page, captcha_frame)
            except modules['TimeoutError']:
                logger_adapter.info("未触发验证码")

            time.sleep(5)
            dismiss_modal_confirm(page, timeout)

            current_url = page.url or ""
            # 除 URL 外额外确认登录表单已消失：若登录失败页既不含 /auth/ 又含 /account，
            # 仅靠 URL 会误判为登录成功
            login_form_present = page.locator("[name='login-field']").count() > 0
            if (not login_form_present and "/auth/" not in current_url
                    and ("/dashboard" in current_url or "/account" in current_url)):
                logger_adapter.info("登录成功！")
                logged_in = True
                save_cookies(page, current_user)
                page.goto(EARN_URL)
                time.sleep(2)
            else:
                logger_adapter.error(
                    f"登录失败，当前页面: {current_url} | 登录表单仍在: {login_form_present}")
                return {
                    'status': False, 'msg': '登录失败', 'points': 0,
                    'username': masked_user,
                    'retries': retry_stats['count']
                }
        else:
            logged_in = True
            logger_adapter.info("Cookie 有效，免密登录成功！")

        if "/account/reward/earn" not in page.url:
            page.goto(EARN_URL)

        time.sleep(1)
        dismiss_modal_confirm(page, timeout)
        dismiss_modal_confirm(page, timeout)

        earn, is_new_ui = locate_checkin_task(page)
        if earn is None:
            logger_adapter.error(f"未定位到签到按钮，当前 URL: {page.url}")
            dump_page_hints(page)
            return {
                'status': False, 'msg': '未找到签到按钮（页面结构可能已更新）', 'points': 0,
                'username': masked_user,
                'retries': retry_stats['count']
            }
        btn_text = _locator_text(earn)
        kind = classify_checkin_button(btn_text)
        logger_adapter.info(f"签到按钮文字: [{btn_text}] -> 判定: {kind}")

        # 无法判断状态时不得当作已签到成功（原实现会把空文本/未知文案一律判为已签到）
        if kind in ("empty", "unknown"):
            logger_adapter.error(f"签到按钮文案无法识别（{kind}），不判定为成功")
            dump_page_hints(page)
            return {
                'status': False,
                'msg': '签到按钮文本为空' if kind == "empty" else '签到按钮文案无法识别',
                'points': 0,
                'username': masked_user,
                'retries': retry_stats['count']
            }

        if kind == "done":
            logger_adapter.info(f"今日已签到（按钮显示: {btn_text}）")
        else:
            points_before = None if is_new_ui else read_points(page)
            logger_adapter.info("打开每日签到弹窗" if is_new_ui else "点击领取奖励")
            human.click_locator(earn, read_pause=(0.8, 2.0))

            cap_monitor = None
            cap_clicked = False
            if is_new_ui:
                # 观测层在点击「领取」前挂载，确保 challenge 请求也能被记录
                cap_monitor = CapNetworkMonitor()
                cap_monitor.attach(page)
                cap_clicked = claim_checkin_reward(page, human, logger_adapter)

            verified_by, failure_code = wait_for_checkin_result(
                page, is_new_ui, points_before, logger_adapter, cap_monitor, cap_clicked)
            if not verified_by:
                detail = CAP_FAILURE_MESSAGES.get(failure_code, "点击后未能确认签到生效")
                logger_adapter.warning(f"点击后未能确认签到生效（{failure_code}）")
                dump_page_hints(page)
                dump_cap_diagnostics(page, cap_monitor, logger_adapter)
                return {
                    'status': False, 'msg': detail,
                    'points': points_before if points_before is not None else 0,
                    'username': masked_user,
                    'retries': retry_stats['count']
                }
            logger_adapter.info(f"签到已确认生效（{verified_by}）")

        # 积分为展示信息且 XPath 为绝对路径，读取失败不影响签到结论
        current_points = read_points(page)
        if current_points is None:
            current_points = 0
            logger_adapter.warning("读取积分失败（不影响签到结论）")
        else:
            logger_adapter.info(f"当前剩余积分: {current_points} | 约为 {current_points / 2000:.2f} 元")
        logger_adapter.info("签到任务执行成功！")
        return {
            'status': True,
            'msg': '今日已签到' if kind == "done" else '签到成功',
            'points': current_points,
            'username': masked_user,
            'retries': retry_stats['count']
        }

    except Exception as e:
        logger_adapter.error(f"签到任务执行失败: {e}")
        import traceback
        logger_adapter.error(f"详细错误信息: {traceback.format_exc()}")
        return {
            'status': False,
            'msg': f'执行异常: {str(e)[:50]}...',
            'points': 0,
            'username': masked_user,
            'retries': retry_stats['count']
        }
    finally:
        # 会话结束后再保存一次 Cookie：登录页返回的 Cookie 可能在后续请求中轮换，
        # 只在登录成功时保存会留下过期快照，导致下次运行反复触发账号密码登录。
        if logged_in and page is not None and context is not None:
            try:
                save_cookies(page, current_user)
            except Exception as save_error:
                logger_adapter.debug(f"结束时保存 Cookie 失败: {type(save_error).__name__}")
        # 按 browser → context → playwright 顺序释放；单步失败不影响其余清理
        if context is not None:
            try:
                context.close()
            except Exception as close_error:
                logger_adapter.debug(f"关闭浏览器上下文失败: {type(close_error).__name__}")
        if browser is not None:
            try:
                browser.close()
                logger_adapter.info("浏览器已安全关闭")
            except Exception as close_error:
                logger_adapter.error(f"关闭浏览器时出错: {close_error}")
        if playwright is not None:
            try:
                playwright.stop()
            except Exception as stop_error:
                logger_adapter.debug(f"停止 Playwright 失败: {type(stop_error).__name__}")

def parse_accounts():
    usernames_raw = os.getenv("RAINYUN_USER", "").replace("\r\n", "\n").replace("\r", "\n")
    passwords_raw = os.getenv("RAINYUN_PASS", "").replace("\r\n", "\n").replace("\r", "\n")

    usernames = [u for u in usernames_raw.split("\n") if u.strip()]
    passwords = [p for p in passwords_raw.split("\n") if p.strip()]

    if len(usernames) != len(passwords):
        logger.warning(
            f"用户名({len(usernames)})与密码({len(passwords)})数量不匹配，仅使用前 "
            f"{min(len(usernames), len(passwords))} 组，请检查配置避免账号漏签"
        )
        min_len = min(len(usernames), len(passwords))
        usernames = usernames[:min_len]
        passwords = passwords[:min_len]

    accounts = [(u.strip(), p.strip()) for u, p in zip(usernames, passwords) if u.strip() and p.strip()]

    if not accounts:
        # 原实现会回退到假凭据 username/password 尝试登录，掩盖"未配置账号"的真实原因；
        # 改为显式失败，由 __main__ 以非零退出并触发工作流兜底通知
        raise ValueError(
            "未检测到有效账号：请检查 RAINYUN_USER / RAINYUN_PASS 配置"
            "（不能为空，且用户名与密码需一一对应）"
        )

    logger.info(f"检测到 {len(accounts)} 个账号")
    for i, (username, _) in enumerate(accounts, 1):
        masked_user = mask_username(username)
        logger.info(f"账号 {i}: {masked_user}")

    return accounts

def run_all_accounts():
    global notification_failed
    import concurrent.futures

    # 兼容读取：优先工作流配置的 MAX_RETRIES，其次旧名 CHECKIN_MAX_RETRIES，默认 2
    # min_value=0：负数会让 while 条件首次即失败，导致一个账号都不签
    max_retries = _safe_int_value(
        os.getenv("MAX_RETRIES") or os.getenv("CHECKIN_MAX_RETRIES"), 2, "MAX_RETRIES", min_value=0)
    # min_value=1：ThreadPoolExecutor 拒绝非正数
    max_workers = _safe_int_env("MAX_WORKERS", 3, min_value=1)
    # 账号启动间隔上限（秒）：错峰启动降低同源风控概率，行为与原实现一致
    stagger_delay = _safe_int_env("MAX_DELAY", 15, min_value=0)

    accounts = parse_accounts()
    # 以 index 作为结果键：用户名重复时后写会覆盖前写，导致账号丢失与统计失真
    results = {}

    for i, (username, password) in enumerate(accounts):
        results[i] = {
            'username': username,
            'password': password,
            'result': None,
            'retry_count': 0,
            'index': i + 1
        }

    pending_indexes = list(range(len(accounts)))
    current_attempt = 0

    while pending_indexes and current_attempt <= max_retries:
        if current_attempt == 0:
            logger.info(f"========== 开始执行签到任务（共 {len(pending_indexes)} 个账号，并发数: {max_workers}） ==========")
        else:
            logger.info(f"========== 第 {current_attempt} 次重试（共 {len(pending_indexes)} 个失败账号） ==========")

        failed_indexes = []
        future_to_index = {}

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            for order, idx in enumerate(pending_indexes):
                if order > 0 and stagger_delay > 0:
                     lower_bound = 5
                     upper_bound = max(5, stagger_delay)
                     actual_delay = random.randint(lower_bound, upper_bound)
                     logger.info(f"随机等待 {actual_delay} 秒后启动下一个账号任务...")
                     time.sleep(actual_delay)

                entry = results[idx]
                account_idx = entry['index']
                retry_info = f"（第 {entry['retry_count'] + 1} 次尝试）" if entry['retry_count'] > 0 else ""
                logger.info(f"========== 启动账号 {account_idx}/{len(accounts)} {retry_info} ==========")

                future = executor.submit(run_checkin, entry['username'], entry['password'])
                future_to_index[future] = idx

            for future in concurrent.futures.as_completed(future_to_index):
                idx = future_to_index[future]
                entry = results[idx]
                account_idx = entry['index']

                try:
                    result = future.result()
                    entry['result'] = result

                    if result['status']:
                        logger.info(f"✅ 账号 {account_idx} {result['msg']}")
                    else:
                        logger.error(f"❌ 账号 {account_idx} 签到失败: {result['msg']}")
                        entry['retry_count'] += 1
                        if entry['retry_count'] <= max_retries:
                            failed_indexes.append(idx)
                except Exception as e:
                    logger.error(f"❌ 账号 {account_idx} 执行异常: {e}")
                    entry['retry_count'] += 1
                    if entry['retry_count'] <= max_retries:
                        failed_indexes.append(idx)

        pending_indexes = failed_indexes
        current_attempt += 1

        if pending_indexes:
            retry_wait = _safe_int_env("CHECKIN_RETRY_WAIT", 60, min_value=0)
            logger.info(f"等待 {retry_wait} 秒后开始重试 {len(pending_indexes)} 个失败账号...")
            time.sleep(retry_wait)

    final_results = [results[i]['result'] for i in range(len(accounts))]
    success_count = len([r for r in final_results if r and r['status']])

    retry_entries = [(results[i]['username'], results[i]['retry_count'], results[i]['result'])
                     for i in range(len(accounts)) if results[i]['retry_count'] > 0]
    if retry_entries:
        logger.info(f"重试统计: {len(retry_entries)} 个账号进行了重试")
        for username, count, res in retry_entries:
            masked_user = mask_username(username)
            final_status = "成功" if res and res['status'] else "失败"
            logger.info(f"  - {masked_user}: 重试 {count} 次, 最终{final_status}")

    failed_count = len(accounts) - success_count
    notify_only_failure = os.getenv("NOTIFY_ONLY_FAILURE", "false").lower() == "true"

    if accounts:
        notify_enabled = os.getenv("NOTIFY_ENABLED", "true").strip().lower() != "false"
        if not notify_enabled:
            logger.info("已按输入关闭通知（NOTIFY_ENABLED=false）")
        elif notify_only_failure and failed_count == 0:
            logger.info("所有账号签到成功，跳过推送通知（NOTIFY_ONLY_FAILURE=true）")
        else:
            try:
                import notify
                logger.info("正在发送通知...")

                # 通知需自带运行标识，避免多轮运行（尤其手动调试）时无法区分是哪一次
                total_count = len(accounts)
                if failed_count == 0:
                    status_mark = "✅"
                elif success_count == 0:
                    status_mark = "❌"
                else:
                    status_mark = "⚠️"

                trigger_event = os.getenv("TRIGGER_EVENT", "").strip()
                trigger_desc = {
                    "schedule": "定时任务",
                    "workflow_dispatch": "手动触发",
                }.get(trigger_event, trigger_event or "未知")

                if os.getenv("GITHUB_RUN_URL", "").strip():
                    beijing_now = datetime.now(timezone.utc) + timedelta(hours=8)
                else:
                    beijing_now = datetime.now()

                notification_title = f"{status_mark} 雨云签到 {success_count}/{total_count} 成功"
                notification_content = (
                    f"运行时间: {beijing_now.strftime('%Y-%m-%d %H:%M')}\n"
                    f"触发方式: {trigger_desc}\n"
                    f"总账户数: {total_count} | 成功: {success_count} | 失败: {failed_count}\n"
                )
                if os.getenv("GITHUB_RUN_URL", "").strip():
                    notification_content += f"运行日志: {os.getenv('GITHUB_RUN_URL').strip()}\n"
                notification_content += "\n详细结果：\n"

                for i, result in enumerate(final_results, 1):
                    if result:
                        if result['status']:
                            notification_content += f"\n{i}. {result['username']}: ✅ {result['msg']} - 积分 {result['points']}"
                        else:
                            notification_content += f"\n{i}. {result['username']}: ❌ 失败 - {result['msg']}"

                send_result = notify.send(notification_title, notification_content)
                # 三态语义：ok=已送达；skipped=运维按 SKIP_PUSH_TITLE 主动跳过（不算失败，
                # 也不应触发兜底）；failed=所有渠道投递失败
                if send_result in ("ok", "skipped"):
                    # 仅在已送达或主动跳过时写标记：工作流据此判断无需再补发，
                    # 避免「结果已知但用户收不到任何提示」
                    try:
                        with open(".notify_sent", "w", encoding="utf-8") as marker:
                            marker.write(notification_title)
                    except Exception as marker_error:
                        logger.warning(f"写入通知标记失败: {marker_error}")
                    if send_result == "skipped":
                        logger.info("通知已按 SKIP_PUSH_TITLE 主动跳过")
                else:
                    logger.error("所有通知渠道均推送失败，将以失败状态结束以便兜底通知")
                    notification_failed = True
            except Exception as e:
                logger.warning(f"发送通知失败: {e}")
                notification_failed = True

    logger.info("任务完成，执行最终清理...")
    cleanup_zombie_processes()

    return success_count > 0


if __name__ == "__main__":
    # 配置（timeout/debug/linux/user/pwd）与 logger 已在模块级初始化，此处不再重复定义
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

    ver = "3.0 (Patchright + Cap 状态机)"
    logger.info("------------------------------------------------------------------")
    logger.info(f"雨云自动签到工作流 v{ver}")
    logger.info("------------------------------------------------------------------")

    setup_sigchld_handler()
    cleanup_zombie_processes()

    try:
        all_succeeded = run_all_accounts()
    except Exception as run_error:
        # 配置缺失等启动期错误：以非零退出，由工作流兜底通知告知用户
        logger.error(f"签到任务执行失败: {run_error}")
        sys.exit(1)

    # 全部账号失败时以非零退出码结束，使工作流标记为失败，
    # 避免「签到失败但运行显示成功」导致长期无人察觉
    if not all_succeeded:
        logger.error("所有账号签到均失败，以失败状态退出")
        sys.exit(1)

    # 签到成功但通知发送失败：同样以非零退出，让工作流兜底通知补发，
    # 避免「结果已知但用户收不到任何提示」
    if notification_failed:
        logger.error("通知发送失败，以失败状态退出以便触发兜底通知")
        sys.exit(2)

# -*- coding: utf-8 -*-
"""针对代码审查（Sourcery + 自查）发现缺陷的回归测试，以及 v3.0 浏览器层改造的测试。

覆盖：按钮文案取值、数值配置下界、异常日志脱敏、Cookie 原子写与旧格式兼容、
页面诊断脱敏、Cap 状态机与失败归因、人类化鼠标点击主流程。

运行：python -m unittest discover -s tests -v
"""

import json
import logging
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
logging.disable(logging.CRITICAL)

import rainyun  # noqa: E402
from fakes import (  # noqa: E402
    FakeBrowser,
    FakeContext,
    FakeElement,
    FakePage,
    FakePlaywright,
)


class ButtonClassifyTests(unittest.TestCase):
    """缺陷：原实现只在文字精确等于「领取奖励」时点击，其余（含空文本）一律判为已签到，
    且未区分「签到」「已领取」等文案，导致假成功。"""

    def test_claim_keywords_must_be_clickable(self):
        for text in ("领取奖励", "签到", "立即领取奖励", "点击签到"):
            with self.subTest(text=text):
                self.assertEqual(rainyun.classify_checkin_button(text), "claim")

    def test_done_keywords_are_already_signed(self):
        for text in ("已领取", "已签到", "今日已领取", "已完成"):
            with self.subTest(text=text):
                self.assertEqual(rainyun.classify_checkin_button(text), "done")

    def test_empty_text_is_not_success(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                self.assertEqual(rainyun.classify_checkin_button(text), "empty")

    def test_unknown_text_is_not_success(self):
        for text in ("登录", "退出", "查看详情"):
            with self.subTest(text=text):
                self.assertEqual(rainyun.classify_checkin_button(text), "unknown")

    def test_done_takes_precedence_over_claim_substring(self):
        # 「已签到」包含「签到」，必须先判 done，否则会重复点击
        self.assertEqual(rainyun.classify_checkin_button("已签到"), "done")


class CapStateClassifyTests(unittest.TestCase):
    """三期状态机：Cap 组件可观测特征 → solved / error / solving / triggered。"""

    def test_solved_states(self):
        cases = [
            ("已验证", "", ""),
            ("", "cap-widget verified", ""),
            ("", "", "data-state=success"),
            ("", "", "aria-label=验证通过"),
        ]
        for text, class_attr, data_attr in cases:
            with self.subTest(text=text, cls=class_attr, data=data_attr):
                self.assertEqual(rainyun.classify_cap_state(text, class_attr, data_attr), "solved")

    def test_error_states(self):
        cases = [
            ("验证失败", "", ""),
            ("", "cap-error", ""),
            ("", "", "data-state=expired"),
            ("验证已过期", "", ""),
        ]
        for text, class_attr, data_attr in cases:
            with self.subTest(text=text, cls=class_attr, data=data_attr):
                self.assertEqual(rainyun.classify_cap_state(text, class_attr, data_attr), "error")

    def test_error_takes_precedence_over_solving(self):
        # 「验证失败」同时含「验证」与「失败」，必须归为 error 而不是进行中
        self.assertEqual(rainyun.classify_cap_state("验证失败，请重试"), "error")

    def test_solving_states(self):
        cases = [
            ("正在验证…", "", ""),
            ("", "solving", ""),
            ("", "", "data-status=pending"),
            ("请稍候", "", ""),
        ]
        for text, class_attr, data_attr in cases:
            with self.subTest(text=text, cls=class_attr, data=data_attr):
                self.assertEqual(rainyun.classify_cap_state(text, class_attr, data_attr), "solving")

    def test_triggered_state(self):
        for text in ("点击验证", "验证", "Verify"):
            with self.subTest(text=text):
                self.assertEqual(rainyun.classify_cap_state(text), "triggered")

    def test_unknown_state(self):
        self.assertEqual(rainyun.classify_cap_state("", "", ""), "unknown")


class CapFailureCodeTests(unittest.TestCase):
    """三期失败归因：把「干等 60 秒」拆成可统计的稳定类别。"""

    @staticmethod
    def events(*pairs):
        return [{"url": url, "status": status} for url, status in pairs]

    def test_trigger_never_clicked(self):
        self.assertEqual(rainyun._cap_failure_code(False, False, []), "cap_not_started")

    def test_no_network_activity_is_solving_timeout(self):
        self.assertEqual(rainyun._cap_failure_code(True, False, []), "cap_solving_timeout")
        self.assertEqual(
            rainyun._cap_failure_code(
                True, False, self.events(("https://cap.rainyun.cn/x/challenge", 200))),
            "cap_solving_timeout")

    def test_network_failures_mean_challenge_failed(self):
        self.assertEqual(
            rainyun._cap_failure_code(
                True, False, self.events(("https://cap.rainyun.cn/x/challenge", "failed"))),
            "cap_challenge_failed")
        self.assertEqual(
            rainyun._cap_failure_code(
                True, False, self.events(("https://cap.rainyun.cn/x/challenge", 500))),
            "cap_challenge_failed")
        self.assertEqual(
            rainyun._cap_failure_code(
                True, False, self.events(("https://cap.rainyun.cn/x/challenge", 403))),
            "cap_challenge_failed")

    def test_redeem_rejected_is_token_rejected_even_without_solved_state(self):
        # 实测场景：challenge 200、redeem 403，widget 随即消失来不及读到 solved
        events = self.events(
            ("https://cap.rainyun.cn/k/challenge", 200),
            ("https://cap.rainyun.cn/k/redeem", 403),
        )
        self.assertEqual(rainyun._cap_failure_code(True, False, events), "cap_token_rejected")

    def test_solved_without_confirmation(self):
        self.assertEqual(rainyun._cap_failure_code(True, True, []), "cap_solved_but_unconfirmed")
        self.assertEqual(
            rainyun._cap_failure_code(
                True, True, self.events(("https://cap.rainyun.cn/k/challenge", 200))),
            "cap_solved_but_unconfirmed")

    def test_solved_then_rejected(self):
        self.assertEqual(
            rainyun._cap_failure_code(
                True, True, self.events(("https://cap.rainyun.cn/k/redeem", 403))),
            "cap_token_rejected")


class NewCheckinFlowTests(unittest.TestCase):
    """新版签到主流程：人类化点击 + Cap 状态机 + 结果确认。"""

    def build_page(self, status_text="等待领取", task_text="去签到"):
        page = FakePage()
        status = FakeElement(text=status_text, box=(50, 600, 200, 30))
        task = FakeElement(text=task_text, box=(100, 100, 160, 44))
        reward = FakeElement(text="500 积分", box=(320, 300, 200, 48))
        other_reward = FakeElement(text="1,500 积分", box=(320, 360, 200, 48))
        widget = FakeElement(text="", box=(500, 200, 60, 60), attrs={"class": ""})
        trigger = FakeElement(text="", box=(510, 210, 40, 40))
        page.register(rainyun.CHECKIN_TASK_CSS, [task])
        page.register(rainyun.CHECKIN_REWARD_CSS, [other_reward, reward])
        page.register(rainyun.CHECKIN_STATUS_CSS, [status])
        page.register("cap-widget", [widget])
        page.register("cap-widget .captcha-trigger", [trigger])
        return page, {
            "status": status, "task": task, "reward": reward,
            "other_reward": other_reward, "widget": widget, "trigger": trigger,
        }

    def run_checkin(self, page):
        now = 0

        def advance(seconds):
            nonlocal now
            now += seconds

        with (
            patch.object(
                rainyun, "init_browser",
                return_value=(page, FakeContext(), FakeBrowser(), FakePlaywright())),
            patch.object(rainyun, "load_cookies"),
            patch.object(rainyun, "save_cookies"),
            patch.object(rainyun, "dismiss_modal_confirm", return_value=False),
            patch.object(rainyun, "dump_page_hints"),
            patch.object(rainyun, "read_points", return_value=500),
            patch.object(rainyun.time, "sleep", side_effect=advance),
            patch.object(rainyun.time, "monotonic", side_effect=lambda: now),
        ):
            return rainyun.run_checkin("test-user", "test-password")

    def test_selects_points_reward_and_waits_for_confirmation(self):
        page, elements = self.build_page()
        elements["trigger"].on_click = lambda: setattr(elements["status"], "text", "已领取")
        result = self.run_checkin(page)
        self.assertEqual((result["status"], result["msg"]), (True, "签到成功"))
        self.assertEqual(result["points"], 500)
        # 人类化轨迹确实点中了目标元素，且只点了一次
        self.assertEqual(elements["task"].clicks, 1)
        self.assertEqual(elements["reward"].clicks, 1)
        self.assertEqual(elements["other_reward"].clicks, 0)
        self.assertEqual(elements["trigger"].clicks, 1)

    def test_unconfirmed_click_returns_classified_failure(self):
        page, elements = self.build_page()
        result = self.run_checkin(page)
        self.assertFalse(result["status"])
        # 点击了 Cap 但组件始终未通过：归因为求解超时，而非笼统的「点击后未能确认」
        self.assertEqual(elements["trigger"].clicks, 1)
        self.assertIn("cap_solving_timeout", result["msg"])

    def test_completed_task_is_reported_without_claiming_again(self):
        page, elements = self.build_page(task_text="已完成")
        result = self.run_checkin(page)
        self.assertEqual((result["status"], result["msg"]), (True, "今日已签到"))
        self.assertEqual(elements["reward"].clicks, 0)
        self.assertEqual(elements["trigger"].clicks, 0)


class CookieNormalizeTests(unittest.TestCase):
    """旧版 Selenium Cookie 缓存必须可直接迁移到 Playwright，无需用户清缓存。"""

    def test_selenium_format_is_converted(self):
        cookie = {
            "name": "session", "value": "v", "domain": ".rainyun.com", "path": "/",
            "expiry": 1800000000, "httpOnly": True, "secure": True, "sameSite": "None",
        }
        normalized = rainyun._normalize_cookie_for_playwright(cookie)
        self.assertEqual(normalized["name"], "session")
        self.assertEqual(normalized["domain"], ".rainyun.com")
        self.assertEqual(normalized["path"], "/")
        self.assertEqual(normalized["expires"], 1800000000.0)
        self.assertIsInstance(normalized["expires"], float)
        self.assertEqual(normalized["sameSite"], "None")
        self.assertTrue(normalized["httpOnly"])
        self.assertTrue(normalized["secure"])

    def test_playwright_format_expires_is_kept(self):
        cookie = {"name": "a", "value": "b", "domain": ".rainyun.com", "path": "/", "expires": 123.0}
        normalized = rainyun._normalize_cookie_for_playwright(cookie)
        self.assertEqual(normalized["expires"], 123.0)

    def test_missing_domain_defaults_to_site_url(self):
        normalized = rainyun._normalize_cookie_for_playwright({"name": "a", "value": "b"})
        self.assertEqual(normalized["url"], rainyun.HOME_URL)

    def test_invalid_entry_returns_none(self):
        self.assertIsNone(rainyun._normalize_cookie_for_playwright({"value": "b"}))
        self.assertIsNone(rainyun._normalize_cookie_for_playwright("not-a-dict"))


class LoadCookiesTests(unittest.TestCase):
    """load_cookies 必须把旧格式转换后写入 Playwright 上下文。"""

    def test_selenium_cache_is_loaded_with_converted_fields(self):
        page = FakePage()
        user = "user@example.com"
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                os.makedirs(os.path.join("temp", "cookies"))
                path = rainyun._cookie_storage_path(user)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump([{
                        "name": "session", "value": "abc", "domain": ".rainyun.com",
                        "path": "/", "expiry": 1800000000, "sameSite": "Lax",
                    }], f)
                with patch.object(rainyun.time, "sleep"):
                    self.assertTrue(rainyun.load_cookies(page, user))
                self.assertEqual(page.goto_log[0], rainyun.HOME_URL)
                self.assertEqual(len(page.context.added), 1)
                self.assertEqual(page.context.added[0]["expires"], 1800000000.0)
            finally:
                os.chdir(cwd)


class NumericLowerBoundTests(unittest.TestCase):
    """缺陷：原实现只防非数字，0 与负数会导致 ThreadPoolExecutor 抛错、
    time.sleep 抛错、负数重试直接跳过所有账号。"""

    def test_nonpositive_workers_falls_back(self):
        self.assertEqual(rainyun._safe_int_value("0", 3, "MAX_WORKERS", min_value=1), 3)
        self.assertEqual(rainyun._safe_int_value("-2", 3, "MAX_WORKERS", min_value=1), 3)

    def test_negative_retries_falls_back(self):
        self.assertEqual(rainyun._safe_int_value("-1", 2, "MAX_RETRIES", min_value=0), 2)

    def test_valid_value_within_bound_kept(self):
        self.assertEqual(rainyun._safe_int_value("2", 3, "MAX_WORKERS", min_value=1), 2)

    def test_zero_allowed_when_min_is_zero(self):
        self.assertEqual(rainyun._safe_int_value("0", 60, "CHECKIN_RETRY_WAIT", min_value=0), 0)

    def test_env_helper_respects_bound(self):
        os.environ["_TEST_BOUND"] = "0"
        try:
            self.assertEqual(rainyun._safe_int_env("_TEST_BOUND", 5, min_value=1), 5)
        finally:
            os.environ.pop("_TEST_BOUND", None)


class CookieAtomicWriteTests(unittest.TestCase):
    """缺陷：save_cookies 用 'w' 直接写目标文件，重复账号并发时可能互相截断 JSON。"""

    def test_no_temp_file_left_and_content_valid(self):
        page = FakePage()
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                rainyun.save_cookies(page, "user@example.com")
                cookie_dir = os.path.join("temp", "cookies")
                files = os.listdir(cookie_dir)
                # 不应残留 .tmp 临时文件
                self.assertFalse([f for f in files if f.endswith(".tmp")], f"残留临时文件: {files}")
                target = [f for f in files if f.endswith(".json")][0]
                with open(os.path.join(cookie_dir, target), encoding="utf-8") as f:
                    data = json.load(f)   # 必须是完整可解析的 JSON
                self.assertEqual(data[0]["name"], "session")
            finally:
                os.chdir(cwd)


class PageHintsRedactionTests(unittest.TestCase):
    """缺陷：dump_page_hints 记录原始 HTML 片段，可能把已登录页面的账号数据写进日志。"""

    def test_raw_text_not_logged(self):
        html = '<html><body><div id="app" class="main">张三的账号 zhangsan@example.com 积分 12345</div></body></html>'
        page = FakePage(html=html)

        # 本模块顶部全局禁用了日志，assertLogs 需要临时放开
        logging.disable(logging.NOTSET)
        try:
            with self.assertLogs("rainyun", level="WARNING") as cm:
                rainyun.dump_page_hints(page)
            joined = "\n".join(cm.output)
        finally:
            logging.disable(logging.CRITICAL)
        # 结构性信息应保留
        self.assertIn("app", joined)
        # 敏感文本不得出现
        self.assertNotIn("张三", joined)
        self.assertNotIn("zhangsan@example.com", joined)
        self.assertNotIn("12345", joined)


class ChannelErrorLogRedactionTests(unittest.TestCase):
    """缺陷：_run_channel 打印完整异常消息，requests 异常常含 URL，
    而 serverJ 的 URL 内嵌 PUSH_KEY，会把凭据写进日志。"""

    def test_exception_message_not_printed(self):
        import notify

        def failing_channel(title, content):
            raise RuntimeError(
                "HTTPSConnectionPool: url: /SCT_SECRET_TOKEN_HERE.send failed"
            )

        saved = notify.push_config
        try:
            notify.push_config = {"CONSOLE": "1"}
            with patch.object(notify, "add_notify_function", return_value=[failing_channel]):
                # notify 模块自定义了 print（线程安全版），必须 patch 模块属性而非 builtins
                with patch.object(notify, "print") as mock_print:
                    result = notify.send("t", "c")
            self.assertEqual(result, "failed", "渠道失败时 send 应返回 failed")
            printed = " ".join(str(a) for call in mock_print.call_args_list for a in call.args)
            self.assertNotIn("SCT_SECRET_TOKEN_HERE", printed,
                             "异常消息中的凭据不得出现在日志")
            self.assertIn("failing_channel", printed, "应保留渠道名以便定位")
            self.assertIn("RuntimeError", printed, "应保留异常类型以便定位")
        finally:
            notify.push_config = saved


class SendSkipSemanticsTests(unittest.TestCase):
    """缺陷：SKIP_PUSH_TITLE 命中时 send() 返回 False，被调用方当成投递失败，
    从而触发工作流兜底通知——本该跳过的通知反而被发出，运行还被标记失败。"""

    def test_skipped_is_distinguishable_from_failed(self):
        import notify

        saved = notify.push_config
        os.environ["SKIP_PUSH_TITLE"] = "雨云签到"
        try:
            notify.push_config = {"CONSOLE": "1"}
            result = notify.send("雨云签到", "内容")
            self.assertEqual(result, "skipped", "故意跳过应返回独立状态而非 False")
        finally:
            notify.push_config = saved
            os.environ.pop("SKIP_PUSH_TITLE", None)

    def test_no_channel_is_failure(self):
        import notify

        saved = notify.push_config
        try:
            notify.push_config = {}
            self.assertEqual(notify.send("t", "c"), "failed")
        finally:
            notify.push_config = saved

    def test_success_returns_ok(self):
        import notify

        saved = notify.push_config
        try:
            notify.push_config = {"CONSOLE": "1"}
            self.assertEqual(notify.send("t", "内容"), "ok")
        finally:
            notify.push_config = saved


class LoginButtonSelectorTests(unittest.TestCase):
    """缺陷：登录按钮只用一个绝对路径 XPath，与签到按钮同类脆弱，改版即登录失败。"""

    def test_form_submit_button_preferred(self):
        page = FakePage()
        page.register_text("submit", FakeElement("登录"))
        element = rainyun.find_login_button(page)
        self.assertIsNotNone(element)
        self.assertIn("submit", page.locator_log[0])

    def test_falls_back_to_text_match(self):
        page = FakePage()
        page.register_text("登录", FakeElement("登录"))
        self.assertIsNotNone(rainyun.find_login_button(page))

    def test_returns_none_when_nothing_matches(self):
        self.assertIsNone(rainyun.find_login_button(FakePage()))


class AntiDetectionConfigTests(unittest.TestCase):
    """回归：Playwright 的主线程模拟会被 Cap 的 Worker/几何检查识破。

    - locale 模拟只改写主线程 navigator.languages，Worker 仍为原生值
      → 服务端 worker_mismatch → instr_automated_browser；
    - viewport 模拟让 inner==screen 且 outerHeight 超出屏幕
      → window_exceeds_screen / viewport_override；
    - add_init_script / stealth 猴补会被原生函数检查与 stack 检查命中。
    这些能力刻意不再使用，任何一项回归都会让签到重新失败。
    """

    def test_no_main_world_only_emulation_or_injection(self):
        src = open(rainyun.__file__, encoding="utf-8").read()
        for forbidden in ('"locale"', '"timezone_id"', '"viewport"', '"user_agent"',
                          "add_init_script", "execute_cdp_cmd"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)

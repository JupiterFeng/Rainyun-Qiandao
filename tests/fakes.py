# -*- coding: utf-8 -*-
"""单元测试用的 Patchright 页面/定位器假对象。

只实现被测代码实际调用到的 API，不访问网络、不启动浏览器。
鼠标点击通过几何命中落点触发元素点击回调，用于验证「人类化轨迹」确实点到了目标。
"""

from patchright.sync_api import TimeoutError as PlaywrightTimeoutError


class FakeElement:
    def __init__(self, text="", box=(10, 10, 100, 40), visible=True, enabled=True,
                 attrs=None, on_click=None):
        self.text = text
        self._box = box
        self._visible = visible
        self._enabled = enabled
        self.attrs = dict(attrs or {})
        self.on_click = on_click
        self.clicks = 0

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        return self._enabled

    def inner_text(self, timeout=None):
        if not self._visible:
            raise PlaywrightTimeoutError("element hidden")
        return self.text

    def text_content(self, timeout=None):
        if not self._visible:
            raise PlaywrightTimeoutError("element hidden")
        return self.text

    def get_attribute(self, name):
        if not self._visible:
            raise PlaywrightTimeoutError("element hidden")
        return self.attrs.get(name)

    def bounding_box(self):
        if not self._visible:
            return None
        x, y, width, height = self._box
        return {"x": x, "y": y, "width": width, "height": height}

    def click(self, timeout=None, **kwargs):
        if not self._visible:
            raise PlaywrightTimeoutError("element hidden")
        self.clicks += 1
        if self.on_click:
            self.on_click()

    def scroll_into_view_if_needed(self, timeout=None):
        return None

    def press_sequentially(self, text, delay=None):
        self.attrs["typed"] = text

    def fill(self, value, timeout=None):
        self.attrs["filled"] = value

    def wait_for(self, state=None, timeout=None):
        if not self._visible:
            raise PlaywrightTimeoutError(f"wait_for {state} timeout")


class FakeLocator:
    def __init__(self, elements):
        self._elements = list(elements)

    def all(self):
        return list(self._elements)

    def count(self):
        return len(self._elements)

    @property
    def first(self):
        return FakeLocator(self._elements[:1])

    def _one(self):
        if not self._elements:
            raise PlaywrightTimeoutError("no element")
        return self._elements[0]

    def is_visible(self):
        return bool(self._elements) and self._elements[0].is_visible()

    def is_enabled(self):
        return bool(self._elements) and self._elements[0].is_enabled()

    def inner_text(self, timeout=None):
        return self._one().inner_text(timeout)

    def text_content(self, timeout=None):
        return self._one().text_content(timeout)

    def get_attribute(self, name):
        return self._one().get_attribute(name)

    def bounding_box(self):
        return self._one().bounding_box()

    def click(self, timeout=None, **kwargs):
        self._one().click(timeout)

    def scroll_into_view_if_needed(self, timeout=None):
        return None

    def press_sequentially(self, text, delay=None):
        self._one().press_sequentially(text, delay)

    def fill(self, value, timeout=None):
        self._one().fill(value)

    def wait_for(self, state=None, timeout=None):
        if not self._elements or not self._elements[0].is_visible():
            raise PlaywrightTimeoutError(f"wait_for {state} timeout")


class FakeMouse:
    def __init__(self, page):
        self.page = page
        self.position = (0.0, 0.0)
        self.pressed = False

    def move(self, x, y):
        self.position = (x, y)

    def down(self):
        self.pressed = True

    def up(self):
        self.pressed = False
        x, y = self.position
        # 后注册的元素视为更上层，优先命中（模拟真实叠放顺序）
        for element in reversed(list(self.page._clickables)):
            box = element.bounding_box()
            if not box:
                continue
            if (box["x"] <= x <= box["x"] + box["width"]
                    and box["y"] <= y <= box["y"] + box["height"]):
                element.click()
                return


class FakeContext:
    def __init__(self, cookies=None):
        self._cookies = list(cookies or [{
            "name": "session", "value": "abc", "domain": ".rainyun.com",
            "path": "/", "expires": -1, "httpOnly": True, "secure": True,
            "sameSite": "Lax",
        }])
        self.added = []
        self.closed = False

    def cookies(self):
        return list(self._cookies)

    def add_cookies(self, cookies):
        self.added.extend(cookies)

    def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakePlaywright:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakePage:
    """最小页面假对象：按选择器注册元素，支持文本关键字匹配（供 XPath 候选命中）。"""

    def __init__(self, url="https://app.rainyun.com/account/reward/earn", html="<html></html>"):
        self.url = url
        self._html = html
        self.frames = []
        self.main_frame = object()
        self.mouse = FakeMouse(self)
        self.context = FakeContext()
        self._routes = {}
        self._text_routes = []
        self._clickables = []
        self.handlers = {}
        self.goto_log = []
        self.locator_log = []
        self.raise_on = None

    def register(self, selector, elements):
        self._routes[selector] = list(elements)
        for element in elements:
            if element not in self._clickables:
                self._clickables.append(element)
        return elements

    def register_text(self, keyword, element):
        self._text_routes.append((keyword, element))
        if element not in self._clickables:
            self._clickables.append(element)

    def locator(self, selector):
        self.locator_log.append(selector)
        if self.raise_on and self.raise_on in selector:
            raise RuntimeError("模拟非法选择器")
        if selector in self._routes:
            return FakeLocator(self._routes[selector])
        for keyword, element in self._text_routes:
            if keyword in selector:
                return FakeLocator([element])
        return FakeLocator([])

    def goto(self, url, **kwargs):
        self.goto_log.append(url)
        self.url = url

    def wait_for_url(self, url_or_predicate, timeout=None):
        if callable(url_or_predicate):
            if not url_or_predicate(self.url):
                raise PlaywrightTimeoutError("wait_for_url timeout")
        elif url_or_predicate not in self.url:
            raise PlaywrightTimeoutError("wait_for_url timeout")

    def content(self):
        return self._html

    def evaluate(self, script, *args, **kwargs):
        return "Mozilla/5.0 FakeUA"

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def set_default_timeout(self, milliseconds):
        self.default_timeout = milliseconds

    def set_default_navigation_timeout(self, milliseconds):
        self.navigation_timeout = milliseconds

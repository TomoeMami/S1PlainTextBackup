# -*- coding: UTF-8 -*-
"""S1 公共请求工具。

Stage1st 站点会返回阿里云 ESA 的 JS 挑战页（HTTP 200，内容形如
``<html><script>var arg1='...'``）。浏览器会执行 JS 算出 ``acw_sc__v2``
Cookie 后重新加载，而 requests / aiohttp 不会执行 JS，因此需要在这里
解析 arg1 并计算出 Cookie 再重试请求。
"""

import re
from typing import Optional

S1_BASE = "https://stage1st.com/"
S1_DOMAIN = ".stage1st.com"

# arg1 字符的重排顺序（下标从 1 开始）
ARRANGE_POSITIONS = [
    15, 35, 29, 24, 33, 16, 1, 38, 10, 9,
    19, 31, 40, 27, 22, 23, 25, 13, 6, 11,
    39, 18, 20, 8, 14, 21, 32, 26, 2, 30,
    7, 4, 17, 5, 3, 28, 34, 37, 12, 36,
]
XOR_KEY = "3000176000856006061501533003690027800375"

_ARG1_RE = re.compile(r"var\s+arg1\s*=\s*'([0-9A-Fa-f]+)'")


class S1ChallengeError(RuntimeError):
    """多次重试后仍只拿到 JS 挑战页。"""


def extract_arg1(text: str) -> Optional[str]:
    """从响应文本中提取挑战参数 arg1，非挑战页返回 None。"""
    if not text:
        return None
    match = _ARG1_RE.search(text[:1024])
    return match.group(1) if match else None


def solve_arg1(arg1: str) -> str:
    """根据 arg1 计算 acw_sc__v2 的值。"""
    arranged = "".join(arg1[index - 1] for index in ARRANGE_POSITIONS)
    return "".join(
        f"{int(arranged[i:i + 2], 16) ^ int(XOR_KEY[i:i + 2], 16):02x}"
        for i in range(0, len(XOR_KEY), 2)
    )


def _sync_set_cookie(session, token: str) -> None:
    # 先移除旧的挑战 Cookie，避免同名 Cookie 重复。
    for cookie in list(session.cookies):
        if cookie.name == "acw_sc__v2":
            session.cookies.clear(cookie.domain, cookie.path, cookie.name)
    session.cookies.set("acw_sc__v2", token, domain=S1_DOMAIN, path="/")


async def _async_set_cookie(session, token: str) -> None:
    # 延迟导入：同步路径（requests）不应强制依赖 aiohttp 的 yarl
    from yarl import URL
    session.cookie_jar.update_cookies({"acw_sc__v2": token}, URL(S1_BASE))


def _sync_request(session, method: str, url: str, headers=None, *, timeout=None, **kwargs):
    """使用 requests.Session 发起请求，遇到挑战页时自动解算 Cookie 并重试。"""
    response = None
    for _ in range(kwargs.pop("max_attempts", 3)):
        response = session.request(method, url, headers=headers, timeout=timeout, **kwargs)
        arg1 = extract_arg1(response.text)
        if arg1 is None:
            return response
        _sync_set_cookie(session, solve_arg1(arg1))
    raise S1ChallengeError(f"请求 {url} 时多次重试仍停在 JS 挑战页")


def sync_get(session, url: str, headers=None, *, timeout=None, max_attempts: int = 3):
    """使用 requests.Session 发起 GET，遇到挑战页时自动解算 Cookie 并重试。

    返回值与 ``session.get`` 的响应对象一致。
    """
    return _sync_request(session, "GET", url, headers, timeout=timeout, max_attempts=max_attempts)


def sync_post(session, url: str, *, data=None, headers=None, timeout=None, max_attempts: int = 3):
    """使用 requests.Session 发起 POST，遇到挑战页时自动解算 Cookie 并重试。

    返回值与 ``session.post`` 的响应对象一致。
    """
    return _sync_request(session, "POST", url, headers, timeout=timeout, data=data, max_attempts=max_attempts)


async def async_get(session, url: str, headers=None, *, lock=None, max_attempts: int = 3) -> str:
    """使用 aiohttp.ClientSession 发起 GET，遇到挑战页时自动解算 Cookie 并重试。

    lock 用于串行化并发请求下的挑战 Cookie 写入，避免互相覆盖。
    返回解码后的响应文本。
    """
    last_text = ""
    for _ in range(max_attempts):
        async with session.get(url, headers=headers) as response:
            text = await response.text(encoding="utf-8", errors="replace")
        arg1 = extract_arg1(text)
        if arg1 is None:
            return text
        last_text = text
        token = solve_arg1(arg1)
        if lock is not None:
            async with lock:
                await _async_set_cookie(session, token)
        else:
            await _async_set_cookie(session, token)
    raise S1ChallengeError(f"请求 {url} 时多次重试仍停在 JS 挑战页")
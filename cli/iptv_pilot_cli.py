"""Standalone client for the restricted IPTVPilot CLI API."""

import argparse
import ctypes
import getpass
import http.client
import json
import os
import re
import sys
import tempfile
import uuid
import warnings
from pathlib import Path
from urllib.parse import urlencode, urlsplit

PROFILE = Path.home() / ".iptv-pilot" / "profile"
PREFIX = "/api/cli/v1"
COMMANDS = {
    "doctor": ("Check API access", "检查接口访问权限"),
    "capabilities": ("Show commands and scopes", "显示命令和权限"),
    "profile pair": ("Save a restricted token locally", "在本机保存受限令牌"),
    "epg search": ("Search the guide", "搜索节目单"),
    "subscriptions preview": ("Preview without push", "预览订阅，关闭推送"),
    "subscriptions apply": ("Apply an approved plan", "执行已批准的计划"),
    "recordings list": ("List recordings", "列出录像"),
    "summaries show": ("Read a summary", "查看摘要"),
    "transcripts show": ("Read transcript segments", "查看原文分段"),
}
MESSAGES = {
    2: ("Check arguments or local profile", "请检查参数或本地配置"),
    3: ("Check restricted token and scopes", "请检查受限令牌和权限"),
    4: ("Check CLI API enablement, version and capabilities", "请检查 CLI 服务开关、版本和能力"),
    5: ("Connection failed or timed out", "连接失败或超时"),
    6: ("API request failed", "接口请求失败"),
}


class Failure(Exception):
    def __init__(self, status, code, retry=False):
        self.status, self.code, self.retry = status, code, retry


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure(2, "invalid_arguments")


def parse(argv, zh):
    def tr(en, cn):
        return cn if zh else en

    common = Parser(add_help=False, allow_abbrev=False)
    common.add_argument("--json", action="store_true", help=tr("JSON output", "输出 JSON"))
    common.add_argument("--timeout", type=float, default=10, help=tr("Seconds", "超时秒数"))
    common.add_argument("--lang", choices=["en", "zh"], default="en")

    class LocalParser(Parser):
        def format_help(self):
            output = super().format_help()
            if zh:
                for original, translation in (
                    ("usage:", "用法："),
                    ("positional arguments:", "位置参数："),
                    ("options:", "选项："),
                    ("show this help message and exit", "显示帮助并退出"),
                ):
                    output = output.replace(original, translation)
            return output

    options, rest = common.parse_known_args(argv)
    if not 0 < options.timeout <= 300:
        raise Failure(2, "invalid_timeout")
    root = LocalParser(
        prog="iptv-pilot",
        parents=[common],
        allow_abbrev=False,
        description=tr(
            "Set IPTV_PILOT_URL and IPTV_PILOT_TOKEN (restricted only)",
            "设置 IPTV_PILOT_URL 和 IPTV_PILOT_TOKEN（仅限受限令牌）",
        ),
        epilog=tr("Exit 0 success, ", "退出码 0 成功，")
        + ", ".join(f"{k} {v[zh]}" for k, v in MESSAGES.items()),
    )
    groups = {"": root.add_subparsers(required=True)}
    for command, labels in COMMANDS.items():
        group, _, action = command.rpartition(" ")
        if group not in groups:
            groups[group] = (
                groups[""]
                .add_parser(
                    group,
                    help=labels[zh]
                    if group != "subscriptions"
                    else tr("Preview or apply a subscription", "预览或执行订阅"),
                )
                .add_subparsers(required=True)
            )
        p = groups[group].add_parser(
            action, help=labels[zh], description=labels[zh], allow_abbrev=False
        )
        p.set_defaults(command=command)
        if action in {"search", "list"} or group == "transcripts":
            p.add_argument("--limit", type=int, default=20, help=tr("Page size", "每页数量"))
            p.add_argument("--offset", type=int, default=0, help=tr("Start index", "起始位置"))
        if action == "list":
            p.add_argument("--status", help=tr("Filter by status", "按状态过滤"))
        elif action == "search":
            p.add_argument("keyword", help=tr("Search term", "关键词"))
        elif action == "preview":
            p.add_argument("--keyword", required=True, help=tr("Subscription term", "订阅关键词"))
            p.add_argument(
                "--no-push",
                action="store_true",
                help=tr("Disable push (default)", "关闭推送（默认）"),
            )
        elif action == "apply":
            p.add_argument("--plan", required=True, dest="id", help=tr("Plan ID", "计划 ID"))
        elif action == "show":
            label = (
                tr("Summary ID", "摘要 ID")
                if group == "summaries"
                else tr("Recording ID", "录像 ID")
            )
            p.add_argument("id", help=label)
    args = root.parse_args(rest, namespace=options)
    if (
        getattr(args, "limit", 1) < 1
        or getattr(args, "offset", 0) < 0
        or not getattr(args, "keyword", "x").strip()
    ):
        raise Failure(2, "invalid_arguments")
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", getattr(args, "id", "x")):
        raise Failure(2, "invalid_id")
    return args


def dpapi(data, save):
    """Bind the whole profile to the Windows user, including the destination."""

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    out = Blob()
    lib = ctypes.windll.crypt32
    transform = lib.CryptProtectData if save else lib.CryptUnprotectData
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError
    try:
        return ctypes.string_at(out.ptr, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.ptr))


def private(path):
    info = path.lstat()
    if path.is_symlink() or (
        os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077)
    ):
        raise Failure(2, "unsafe_profile")


def credentials(pair, zh):
    if pair:
        if not sys.stdin.isatty():
            raise Failure(2, "terminal_required")
        print("实例根地址" if zh else "Instance root URL", file=sys.stderr)
        url = input().strip()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("受限令牌 " if zh else "Restricted token ")
    elif "IPTV_PILOT_URL" in os.environ or "IPTV_PILOT_TOKEN" in os.environ:
        url = os.environ.get("IPTV_PILOT_URL", "")
        token = os.environ.get("IPTV_PILOT_TOKEN", "")
    else:
        private(PROFILE.parent)
        private(PROFILE)
        raw = PROFILE.read_bytes()
        cfg = json.loads(dpapi(raw, False) if os.name == "nt" else raw)
        url, token = cfg["url"], cfg["token"]
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise Failure(2, "invalid_token")
    if not isinstance(url, str) or re.search(r"[\x00-\x20\\?#@]", url):
        raise Failure(2, "invalid_url")
    u = urlsplit(url)
    if (
        not u.hostname
        or u.path not in ("", "/")
        or u.port == 0
        or (
            u.scheme != "https"
            and not (u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise Failure(2, "invalid_url")
    return u, token


def save_profile(url, token):
    PROFILE.parent.mkdir(mode=0o700, exist_ok=True)
    private(PROFILE.parent)
    data = json.dumps(dict(url=url, token=token)).encode()
    with tempfile.NamedTemporaryFile(dir=PROFILE.parent, delete_on_close=False) as f:
        f.write(dpapi(data, True) if os.name == "nt" else data)
        f.close()
        os.replace(f.name, PROFILE)


def identifier(value, default, token):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value)
        and token not in value
    ):
        return value
    return default


class Client:
    def __init__(self, u, token, timeout):
        self.url = u
        self.token = token
        self.timeout = timeout
        self.request_id = uuid.uuid4().hex

    def request(self, path, body=None):
        self.request_id = uuid.uuid4().hex
        safe = body is None or path == "/subscriptions/apply"
        conn_type = (
            http.client.HTTPSConnection
            if self.url.scheme == "https"
            else http.client.HTTPConnection
        )
        headers = {
            "Authorization": "Bearer " + self.token,
            "X-Request-ID": self.request_id,
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(2):
            conn = conn_type(self.url.hostname, self.url.port, timeout=self.timeout)
            try:
                conn.request(
                    "GET" if body is None else "POST",
                    PREFIX + path,
                    None if body is None else json.dumps(body),
                    headers,
                )
                response = conn.getresponse()
                status = response.status
                self.request_id = identifier(
                    response.getheader("X-Request-ID"), self.request_id, self.token
                )
                if 300 <= status < 400:
                    raise Failure(4, "redirect_blocked")
                raw = response.read(8 * 1024 * 1024 + 1)
                break
            except TimeoutError:
                if attempt or body is not None:
                    raise Failure(5, "timeout", safe) from None
            except (OSError, http.client.HTTPException):
                raise Failure(5, "connection_failed", safe) from None
            finally:
                conn.close()
        try:
            obj = json.loads(raw) if len(raw) <= 8 * 1024 * 1024 else None
        except (ValueError, RecursionError):
            obj = None
        if not isinstance(obj, dict):
            obj = {}
        error = obj.get("error")
        if not isinstance(error, dict):
            error = {}
        self.request_id = identifier(
            obj.get("request_id") or error.get("request_id"), self.request_id, self.token
        )
        if status >= 400 or obj.get("ok") is False:
            exit_code = (
                3 if status in (401, 403) else 4 if status == 404 and path == "/capabilities" else 6
            )
            code = identifier(
                error.get("code"),
                "unsupported_api" if exit_code == 4 else f"http_{status}",
                self.token,
            )
            retry = error.get("retryable", status in (408, 429, 502, 503, 504)) is True
            raise Failure(exit_code, code, safe and retry)
        data = obj.get("data")
        if obj.get("ok") is not True or not isinstance(data, dict):
            raise Failure(4, "unsupported_api")
        return data

    def execute(self, a):
        caps = self.request("/capabilities")
        commands, scopes = caps.get("commands"), caps.get("scopes")
        if (
            not isinstance(commands, list)
            or not isinstance(scopes, list)
            or not caps.get("version")
        ):
            raise Failure(4, "unsupported_api")
        if any(scope not in ("read", "content", "subscribe") for scope in scopes):
            raise Failure(3, "restricted_token_required")
        cmd = a.command
        if cmd == "profile pair":
            save_profile(self.url.geturl(), self.token)
            return {"paired": True}
        if cmd in ("doctor", "capabilities"):
            return caps
        if cmd not in commands:
            raise Failure(4, "missing_capability")
        scope = {
            "subscriptions": "subscribe",
            "summaries": "content",
            "transcripts": "content",
        }.get(cmd.split()[0], "read")
        if scope not in scopes:
            raise Failure(3, "missing_scope")
        if cmd == "subscriptions preview":
            return self.request(
                "/subscriptions/preview", {"keyword": a.keyword, "push_enabled": False}
            )
        if cmd == "subscriptions apply":
            return self.request("/subscriptions/apply", {"plan_id": a.id})
        if cmd == "summaries show":
            return self.request("/summaries/" + a.id)
        params = {"limit": a.limit, "offset": a.offset}
        if cmd == "epg search":
            path = "/epg/search"
            params["q"] = a.keyword
        elif cmd == "recordings list":
            path = "/recordings"
            if a.status:
                params["status"] = a.status
        else:
            path = f"/recordings/{a.id}/transcript"
        return self.request(path + "?" + urlencode(params))


def sanitize(value, token):
    if isinstance(value, dict):
        return {
            sanitize(k, token): sanitize(v, token)
            for k, v in value.items()
            if not re.search("token|authorization|password|secret|cookie", k, re.I)
        }
    if isinstance(value, list):
        return [sanitize(v, token) for v in value]
    if isinstance(value, str):
        return value.replace(token, "[redacted]")
    return value


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    argv = sys.argv[1:] if argv is None else argv
    zh = "--lang=zh" in argv or any(x == "--lang" and y == "zh" for x, y in zip(argv, argv[1:]))
    machine = "--json" in argv
    client = None
    try:
        a = parse(argv, zh)
        client = Client(*credentials(a.command == "profile pair", zh), a.timeout)
        data = sanitize(client.execute(a), client.token)
        output = {"ok": True, "data": data, "request_id": client.request_id}
        status = 0
    except (
        Failure,
        ValueError,
        OSError,
        KeyError,
        TypeError,
        EOFError,
        getpass.GetPassWarning,
        RecursionError,
    ) as exc:
        err = exc if isinstance(exc, Failure) else Failure(2, "invalid_configuration")
        status = err.status
        output = {
            "ok": False,
            "request_id": client.request_id if client else uuid.uuid4().hex,
            "error": {"code": err.code, "message": MESSAGES[status][zh], "retryable": err.retry},
        }
    stream = sys.stdout if machine or not status else sys.stderr
    print(
        json.dumps(
            output if machine or status else data, ensure_ascii=False, indent=None if machine else 2
        ),
        file=stream,
    )
    return status


if __name__ == "__main__":
    sys.exit(main())

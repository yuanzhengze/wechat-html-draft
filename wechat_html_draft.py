#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已排版的公众号 HTML 推进微信草稿箱：上传正文图、替换原位链接、创建草稿。"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import sys
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_BASE = "https://api.weixin.qq.com"
CONTENT_CHAR_LIMIT = 20000
CONTENT_BYTE_LIMIT = 1024 * 1024
BODY_IMAGE_LIMIT = 1024 * 1024
COVER_IMAGE_LIMIT = 10 * 1024 * 1024
TITLE_LIMIT = 32
DIGEST_LIMIT = 120
AUTHOR_LIMIT = 16
TOKEN_SKEW_SECONDS = 300
WECHAT_IMG_HOSTS = ("mmbiz.qpic.cn", "mmbiz.qlogo.cn")
OFFICIAL_LINKS = {
    "platform": "https://developers.weixin.qq.com/platform/",
    "mp": "https://mp.weixin.qq.com/",
    "secret_doc": "https://developers.weixin.qq.com/doc/oplatform/developers/product/subscription_service/appid.html",
    "whitelist_doc": "https://developers.weixin.qq.com/doc/oplatform/developers/basic_func/ip_whitelist.html",
    "migration_doc": "https://developers.weixin.qq.com/doc/subscription/guide/dev/migration.html",
}

IMG_SRC_RE = re.compile(
    r"""(<img\b[^>]*?\b(?:src|data-src)\s*=\s*)(['"])(.*?)\2""",
    re.IGNORECASE | re.DOTALL,
)
TITLE_RE = re.compile(
    r"""<h1\b[^>]*class\s*=\s*['"][^'"]*article-title-preview[^'"]*['"][^>]*>(.*?)</h1>""",
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]+>")


class DraftError(Exception):
    """可展示给使用者的失败原因。"""


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def app_home() -> Path:
    override = os.environ.get("WECHAT_HTML_DRAFT_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".wechat-html-draft"


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        os.environ.setdefault(key, value)


def load_config_files(extra: Optional[Path] = None) -> None:
    candidates = [
        Path.cwd() / ".env",
        app_home() / ".env",
        Path.home() / ".config" / "wechat-html-draft" / ".env",
    ]
    if extra:
        candidates.insert(0, extra)
    for path in candidates:
        load_dotenv(path)


def read_credentials() -> Tuple[str, str]:
    app_id = os.environ.get("WECHAT_APP_ID", "").strip()
    secret = os.environ.get("WECHAT_APP_SECRET", "").strip()
    return app_id, secret


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def strip_tags(html: str) -> str:
    text = TAG_RE.sub("", html)
    return re.sub(r"\s+", " ", text).strip()


def minify_html(html: str) -> str:
    return re.sub(r">\s+<", "><", html).strip()


class _WechatContentExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._capturing = False
        self._depth = 0
        self.parts: List[str] = []
        self.found = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr = dict(attrs)
        if not self._capturing and attr.get("id") == "wechat-content":
            self._capturing = True
            self.found = True
            self._depth = 1
            self.parts.append(self._rebuild_start(tag, attrs, self_closing=False))
            return
        if self._capturing:
            if tag.lower() == "section":
                self._depth += 1
            self.parts.append(self._rebuild_start(tag, attrs, self_closing=False))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if self._capturing:
            self.parts.append(self._rebuild_start(tag, attrs, self_closing=True))

    def handle_endtag(self, tag: str) -> None:
        if not self._capturing:
            return
        self.parts.append(f"</{tag}>")
        if tag.lower() == "section":
            self._depth -= 1
            if self._depth <= 0:
                self._capturing = False

    def handle_data(self, data: str) -> None:
        if self._capturing:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._capturing:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._capturing:
            self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        return

    @staticmethod
    def _rebuild_start(
        tag: str, attrs: List[Tuple[str, Optional[str]]], self_closing: bool
    ) -> str:
        bits = [f"<{tag}"]
        for key, value in attrs:
            if value is None:
                bits.append(f" {key}")
            else:
                escaped = (
                    value.replace("&", "&amp;")
                    .replace('"', "&quot;")
                )
                bits.append(f' {key}="{escaped}"')
        bits.append(" />" if self_closing else ">")
        return "".join(bits)


def extract_wechat_content(html: str) -> str:
    parser = _WechatContentExtractor()
    parser.feed(html)
    if parser.found and parser.parts:
        return "".join(parser.parts)
    body = re.search(r"<body\b[^>]*>(.*)</body>", html, re.IGNORECASE | re.DOTALL)
    if body:
        return body.group(1).strip()
    return html.strip()


def extract_title(html: str) -> str:
    match = TITLE_RE.search(html)
    if match:
        return strip_tags(match.group(1))
    heading = re.search(r"<title\b[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if heading:
        title = strip_tags(heading.group(1))
        return re.sub(r"\s·\s公众号排版预览$", "", title).strip()
    return ""


def extract_image_srcs(html: str) -> List[str]:
    found: List[str] = []
    seen = set()
    for match in IMG_SRC_RE.finditer(html):
        src = match.group(3).strip()
        if src and src not in seen:
            seen.add(src)
            found.append(src)
    return found


def is_wechat_image_url(src: str) -> bool:
    lowered = src.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        return False
    return any(host in lowered for host in WECHAT_IMG_HOSTS)


def is_remote_url(src: str) -> bool:
    lowered = src.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def resolve_local_image(src: str, html_path: Path, images_dir: Optional[Path]) -> Path:
    raw = src.split("?", 1)[0].split("#", 1)[0]
    if raw.startswith("file://"):
        raw = raw[7:]
    candidate = Path(raw)
    search: List[Path] = []
    if candidate.is_absolute():
        search.append(candidate)
    else:
        search.append((html_path.parent / candidate).resolve())
        if images_dir:
            search.append((images_dir / candidate.name).resolve())
        search.append((html_path.parent / "images" / candidate.name).resolve())
    for path in search:
        if path.is_file():
            return path
    raise DraftError(f"找不到正文图片：{src}")


def _article_cover_keys(html_path: Path) -> List[str]:
    stem = html_path.stem
    keys: List[str] = []
    mapping = (
        ("第一篇", "01", "上篇"),
        ("第二篇", "02", "中篇"),
        ("第三篇", "03", "下篇"),
    )
    for aliases in mapping:
        if any(alias in stem for alias in aliases):
            keys.extend(aliases)
    prefix = stem.split("_", 1)[0]
    if prefix.isdigit():
        keys.append(prefix)
    # preserve order, drop duplicates
    seen = set()
    ordered: List[str] = []
    for key in keys:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def _cover_candidates(html_path: Path) -> List[Path]:
    found: List[Path] = []
    for folder in (html_path.parent / "images", html_path.parent / "imgs"):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file():
                continue
            if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
                continue
            name = path.name
            lowered = name.lower()
            if ".bak" in lowered or "overlay" in lowered or "方图" in name:
                continue
            if "cover" in lowered or "900x383" in lowered:
                found.append(path.resolve())
    return found


def find_cover(html_path: Path, explicit: Optional[Path]) -> Path:
    if explicit:
        cover = explicit.expanduser().resolve()
        if not cover.is_file():
            raise DraftError(f"找不到封面图：{cover}")
        return cover
    candidates = _cover_candidates(html_path)
    keys = _article_cover_keys(html_path)
    matched = [
        path
        for path in candidates
        if any(key in path.name for key in keys)
    ]
    pool = matched or []
    if not keys:
        # 单篇稿件没有系列编号时，沿用通用命名的封面。
        pool = [path for path in candidates if not _article_cover_keys(path)]
    preferred = [path for path in pool if "900x383" in path.name]
    if preferred:
        return preferred[0]
    if pool:
        return pool[0]
    names = "、".join(path.name for path in candidates) or "无"
    raise DraftError(
        "没有找到与本篇匹配的封面图。请指定一张 2.35:1 首图。"
        f" 当前看到的候选：{names}"
    )


def sniff_format(path: Path) -> str:
    with path.open("rb") as fh:
        header = fh.read(16)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"\xff\xd8"):
        return "jpeg"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webp"
    suffix = path.suffix.lower().lstrip(".")
    if suffix == "jpg":
        return "jpeg"
    return suffix or "unknown"


def prepare_body_image(src_path: Path, work_dir: Path) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    fmt = sniff_format(src_path)
    size = src_path.stat().st_size
    if fmt in {"jpeg", "png"} and size < BODY_IMAGE_LIMIT:
        return src_path

    try:
        from PIL import Image
    except ImportError as exc:
        raise DraftError(
            f"{src_path.name} 需要压缩或转成 jpg/png，但当前环境没有 Pillow。"
            "请先执行：python3 -m pip install -r requirements.txt"
        ) from exc

    image = Image.open(src_path)
    image.load()
    if image.mode in {"P", "LA"}:
        image = image.convert("RGBA")
    has_alpha = image.mode == "RGBA" and any(
        pixel[3] < 255 for pixel in image.getdata()
    )

    stem = sha256_file(src_path)[:16]
    if has_alpha:
        out = work_dir / f"{stem}.png"
        image.save(out, format="PNG", optimize=True)
        if out.stat().st_size < BODY_IMAGE_LIMIT:
            return out
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.split()[-1])
        image = background
    else:
        image = image.convert("RGB")

    out = work_dir / f"{stem}.jpg"
    quality = 88
    while quality >= 55:
        image.save(out, format="JPEG", quality=quality, optimize=True)
        if out.stat().st_size < BODY_IMAGE_LIMIT:
            return out
        quality -= 8

    width, height = image.size
    scale = 0.9
    while scale >= 0.5:
        resized = image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.LANCZOS,
        )
        resized.save(out, format="JPEG", quality=70, optimize=True)
        if out.stat().st_size < BODY_IMAGE_LIMIT:
            return out
        scale -= 0.1
    raise DraftError(f"{src_path.name} 压缩后仍超过 1MB，无法作为正文图上传。")


def prepare_cover_image(src_path: Path, work_dir: Path) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    fmt = sniff_format(src_path)
    size = src_path.stat().st_size
    if fmt in {"jpeg", "png", "gif", "bmp"} and size < COVER_IMAGE_LIMIT:
        if fmt in {"jpeg", "png"}:
            return src_path
    try:
        from PIL import Image
    except ImportError as exc:
        raise DraftError(
            "封面需要转成 jpg/png，但当前环境没有 Pillow。"
            "请先执行：python3 -m pip install -r requirements.txt"
        ) from exc
    image = Image.open(src_path).convert("RGB")
    out = work_dir / f"cover-{sha256_file(src_path)[:16]}.jpg"
    image.save(out, format="JPEG", quality=90, optimize=True)
    if out.stat().st_size >= COVER_IMAGE_LIMIT:
        raise DraftError(f"封面 {src_path.name} 超过 10MB。")
    return out


def replace_image_srcs(html: str, mapping: Dict[str, str]) -> str:
    def _sub(match: re.Match) -> str:
        prefix, quote, src = match.group(1), match.group(2), match.group(3)
        new_src = mapping.get(src, src)
        return f"{prefix}{quote}{new_src}{quote}"

    return IMG_SRC_RE.sub(_sub, html)


class WeChatClient:
    def __init__(self, app_id: str, secret: str) -> None:
        self.app_id = app_id
        self.secret = secret
        self._token = ""
        self._token_expire_at = 0.0

    def token(self, force_refresh: bool = False) -> str:
        now = time.time()
        if not force_refresh and self._token and now < self._token_expire_at:
            return self._token
        cached = self._read_cached_token()
        if not force_refresh and cached:
            self._token, self._token_expire_at = cached
            return self._token
        payload = {
            "grant_type": "client_credential",
            "appid": self.app_id,
            "secret": self.secret,
            "force_refresh": force_refresh,
        }
        data = self._json_request("POST", f"{API_BASE}/cgi-bin/stable_token", payload)
        token = data.get("access_token")
        if not token:
            raise DraftError(self._explain(data, "获取 access_token 失败"))
        expires = int(data.get("expires_in") or 7200)
        self._token = token
        self._token_expire_at = now + max(60, expires - TOKEN_SKEW_SECONDS)
        self._write_cached_token(self._token, self._token_expire_at)
        return self._token

    def draft_count(self) -> int:
        data = self._api("GET", "/cgi-bin/draft/count")
        return int(data.get("total_count") or 0)

    def upload_body_image(self, path: Path) -> str:
        data = self._upload("/cgi-bin/media/uploadimg", path)
        url = data.get("url")
        if not url:
            raise DraftError(self._explain(data, f"上传正文图失败：{path.name}"))
        return url.replace("http://", "https://")

    def upload_cover(self, path: Path) -> str:
        data = self._upload("/cgi-bin/material/add_material", path, extra_query={"type": "image"})
        media_id = data.get("media_id")
        if not media_id:
            raise DraftError(self._explain(data, f"上传封面失败：{path.name}"))
        return media_id

    def add_draft(self, article: Dict[str, object]) -> str:
        data = self._api("POST", "/cgi-bin/draft/add", {"articles": [article]})
        media_id = data.get("media_id")
        if not media_id:
            raise DraftError(self._explain(data, "创建草稿失败"))
        return str(media_id)

    def get_draft(self, media_id: str) -> Dict[str, object]:
        return self._api("POST", "/cgi-bin/draft/get", {"media_id": media_id})

    def _api(
        self, method: str, path: str, payload: Optional[Dict[str, object]] = None
    ) -> Dict[str, object]:
        token = self.token()
        url = f"{API_BASE}{path}?access_token={token}"
        data = self._json_request(method, url, payload)
        if data.get("errcode") in {40001, 42001}:
            token = self.token(force_refresh=True)
            url = f"{API_BASE}{path}?access_token={token}"
            data = self._json_request(method, url, payload)
        if data.get("errcode") not in (None, 0):
            raise DraftError(self._explain(data, f"调用 {path} 失败"))
        return data

    def _upload(
        self, path: str, file_path: Path, extra_query: Optional[Dict[str, str]] = None
    ) -> Dict[str, object]:
        token = self.token()
        query = {"access_token": token}
        if extra_query:
            query.update(extra_query)
        url = f"{API_BASE}{path}?{urlencode(query)}"
        data = self._multipart(url, file_path)
        if data.get("errcode") in {40001, 42001}:
            token = self.token(force_refresh=True)
            query["access_token"] = token
            url = f"{API_BASE}{path}?{urlencode(query)}"
            data = self._multipart(url, file_path)
        if data.get("errcode") not in (None, 0):
            raise DraftError(self._explain(data, f"上传 {file_path.name} 失败"))
        return data

    def _json_request(
        self, method: str, url: str, payload: Optional[Dict[str, object]] = None
    ) -> Dict[str, object]:
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(url, data=body, headers=headers, method=method)
        return self._read_json(request)

    def _multipart(self, url: str, file_path: Path) -> Dict[str, object]:
        boundary = f"----WechatHtmlDraft{uuid.uuid4().hex}"
        filename = file_path.name
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        file_bytes = file_path.read_bytes()
        parts = [
            f"--{boundary}\r\n".encode("utf-8"),
            (
                f'Content-Disposition: form-data; name="media"; filename="{filename}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8"),
            file_bytes,
            f"\r\n--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)
        headers = {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        }
        request = Request(url, data=body, headers=headers, method="POST")
        return self._read_json(request)

    def _read_json(self, request: Request) -> Dict[str, object]:
        try:
            with urlopen(request, timeout=60) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            raise DraftError(f"HTTP {exc.code}: {raw[:300]}") from exc
        except URLError as exc:
            raise DraftError(f"网络请求失败：{exc.reason}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DraftError(f"微信返回了无法解析的内容：{raw[:300]}") from exc
        if not isinstance(data, dict):
            raise DraftError(f"微信返回了非对象 JSON：{raw[:300]}")
        return data

    def _cache_path(self) -> Path:
        folder = app_home() / "cache"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"token-{self.app_id}.json"

    def _read_cached_token(self) -> Optional[Tuple[str, float]]:
        path = self._cache_path()
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        token = data.get("access_token")
        expire_at = float(data.get("expire_at") or 0)
        if token and time.time() < expire_at:
            return str(token), expire_at
        return None

    def _write_cached_token(self, token: str, expire_at: float) -> None:
        path = self._cache_path()
        path.write_text(
            json.dumps({"access_token": token, "expire_at": expire_at}),
            encoding="utf-8",
        )
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _explain(data: Dict[str, object], fallback: str) -> str:
        code = data.get("errcode")
        msg = str(data.get("errmsg") or "")
        hints = {
            40001: "access_token 无效，请检查 AppSecret 是否被重置。",
            40013: "AppID 不合法。",
            40125: "AppSecret 无效。",
            40164: "当前公网 IP 不在白名单。打开微信开发者平台 → 我的业务 → 公众号 → 基础信息 → 开发密钥，把报错里的 IP 加进去后再试。",
            40243: "AppSecret 已被冻结。到微信开发者平台解冻后再试。",
            41001: "缺少 access_token。",
            45009: "接口当日调用次数用完了。",
            48001: "这个公众号没有该接口权限。草稿接口一般可用，群发接口对未认证号会返回这个错误。",
            40005: "图片格式不被接受。正文图只支持 jpg/png。",
            40009: "图片尺寸或大小超限。正文图需小于 1MB。",
            53401: "正文超出限制，或封面素材无效。",
        }
        hint = hints.get(int(code), "") if isinstance(code, int) or str(code).isdigit() else ""
        ip_match = re.search(r"invalid ip ([0-9a-fA-F\.:]+)", msg)
        extra = f" 当前 IP：{ip_match.group(1)}。" if ip_match else ""
        detail = f"{fallback}（errcode={code}, errmsg={msg}）"
        if hint:
            return f"{detail} {hint}{extra}"
        return detail + extra


def public_ip() -> str:
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            request = Request(url, headers={"User-Agent": "wechat-html-draft"})
            with urlopen(request, timeout=8) as response:
                ip = response.read().decode("utf-8").strip()
            if ip:
                return ip
        except (HTTPError, URLError, TimeoutError, OSError):
            continue
    return ""


def collect_local_images(
    html: str, html_path: Path, images_dir: Optional[Path]
) -> List[Tuple[str, Path]]:
    items: List[Tuple[str, Path]] = []
    for src in extract_image_srcs(html):
        if is_wechat_image_url(src):
            continue
        if is_remote_url(src):
            raise DraftError(
                f"正文里还有外部图片链接，微信会过滤：{src}。请先下载到本地再引用。"
            )
        items.append((src, resolve_local_image(src, html_path, images_dir)))
    return items


def inspect_article(
    html_path: Path,
    images_dir: Optional[Path] = None,
    cover: Optional[Path] = None,
    title: Optional[str] = None,
    digest: Optional[str] = None,
) -> Dict[str, object]:
    html_path = html_path.expanduser().resolve()
    if not html_path.is_file():
        raise DraftError(f"找不到 HTML：{html_path}")
    raw = html_path.read_text(encoding="utf-8")
    content = minify_html(extract_wechat_content(raw))
    resolved_title = (title or extract_title(raw)).strip()
    resolved_digest = (digest or "").strip()
    digest_auto = False
    if not resolved_digest:
        resolved_digest = strip_tags(content)[:DIGEST_LIMIT]
        digest_auto = True
    cover_path: Optional[Path]
    cover_error = ""
    try:
        cover_path = find_cover(html_path, cover)
    except DraftError as exc:
        if cover is not None:
            raise
        cover_path = None
        cover_error = str(exc)
    images = collect_local_images(content, html_path, images_dir)
    warnings: List[str] = []
    if cover_error:
        warnings.append(cover_error)
    if not resolved_title:
        warnings.append("没有解析到标题，推送前需要填写标题。")
    elif len(resolved_title) > TITLE_LIMIT:
        warnings.append(
            f"标题 {len(resolved_title)} 字，官方文档上限 {TITLE_LIMIT} 字。超限时请换短标题。"
        )
    if digest_auto:
        warnings.append("未填写摘要，已用正文前 120 字。")
    if len(resolved_digest) > DIGEST_LIMIT:
        warnings.append(f"摘要超过 {DIGEST_LIMIT} 字，提交前会被截断。")
        resolved_digest = resolved_digest[:DIGEST_LIMIT]
    if len(content) > CONTENT_CHAR_LIMIT:
        warnings.append(
            f"正文 HTML {len(content)} 字符，官方文档写少于 {CONTENT_CHAR_LIMIT}。"
            "近年有账号实测更长正文也能进草稿，脚本会照常提交，并以微信返回为准。"
        )
    if len(content.encode("utf-8")) > CONTENT_BYTE_LIMIT:
        warnings.append("正文超过 1MB，微信会拒收。")
    oversized = [
        path.name
        for _, path in images
        if path.stat().st_size >= BODY_IMAGE_LIMIT or sniff_format(path) not in {"jpeg", "png"}
    ]
    return {
        "html_path": html_path,
        "title": resolved_title,
        "digest": resolved_digest,
        "content": content,
        "cover": cover_path,
        "images": images,
        "warnings": warnings,
        "oversized": oversized,
        "content_chars": len(content),
        "content_bytes": len(content.encode("utf-8")),
    }


def print_inspect(info: Dict[str, object]) -> None:
    print(f"HTML     {info['html_path']}")
    print(f"标题     {info['title'] or '（空）'}")
    print(f"摘要     {info['digest']}")
    print(f"封面     {info['cover'] or '（未找到，推送前需要指定）'}")
    print(f"正文     {info['content_chars']} 字符 / {info['content_bytes']} 字节")
    images: List[Tuple[str, Path]] = info["images"]  # type: ignore[assignment]
    print(f"正文图   {len(images)} 张")
    for src, path in images:
        size_kb = path.stat().st_size / 1024
        flag = ""
        if path.stat().st_size >= BODY_IMAGE_LIMIT or sniff_format(path) not in {"jpeg", "png"}:
            flag = "  → 上传前会压缩或转格式"
        print(f"  - {src}  ({size_kb:.1f} KB){flag}")
    for warning in info["warnings"]:  # type: ignore[union-attr]
        print(f"注意     {warning}")


def pillow_ready() -> bool:
    try:
        import PIL  # noqa: F401

        return True
    except ImportError:
        return False


def display_article_name(path: Path) -> str:
    stem = path.stem.replace("_公众号排版", "").replace("公众号排版", "").strip("_")
    parts = [part for part in stem.split("_") if part]
    if parts and parts[0].isdigit():
        parts = parts[1:]
    return " · ".join(parts) if parts else path.name


def save_credentials(app_id: str, secret: str, path: Optional[Path] = None) -> Path:
    app_id = app_id.strip()
    secret = secret.strip()
    if not secret:
        _, existing = read_credentials()
        secret = existing
    if not app_id or not secret:
        raise DraftError("AppID 和 AppSecret 都要填写。")
    target = path or (Path(__file__).resolve().parent / ".env")
    target.write_text(
        f"WECHAT_APP_ID={app_id}\nWECHAT_APP_SECRET={secret}\n",
        encoding="utf-8",
    )
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    os.environ["WECHAT_APP_ID"] = app_id
    os.environ["WECHAT_APP_SECRET"] = secret
    return target


def default_article_dirs() -> List[Path]:
    tool_root = Path(__file__).resolve().parent
    dirs = [
        Path.cwd(),
        tool_root,
        tool_root.parent / "公众号推文",
        tool_root.parent,
    ]
    seen = set()
    ordered: List[Path] = []
    for folder in dirs:
        resolved = folder.expanduser().resolve()
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        ordered.append(resolved)
    return ordered


def scan_articles(roots: Optional[List[Path]] = None) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    seen = set()
    for root in roots or default_article_dirs():
        patterns = ("*_公众号排版.html", "*排版.html")
        for pattern in patterns:
            for path in sorted(root.glob(pattern)):
                resolved = str(path.resolve())
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append(
                    {
                        "path": resolved,
                        "name": path.name,
                        "display_name": display_article_name(path),
                        "folder": str(path.parent),
                    }
                )
    return found


def serialize_inspect(info: Dict[str, object]) -> Dict[str, object]:
    images = []
    for src, path in info["images"]:  # type: ignore[misc]
        images.append(
            {
                "src": src,
                "path": str(path),
                "name": path.name,
                "bytes": path.stat().st_size,
                "needs_prepare": path.stat().st_size >= BODY_IMAGE_LIMIT
                or sniff_format(path) not in {"jpeg", "png"},
            }
        )
    cover = info.get("cover")
    return {
        "html_path": str(info["html_path"]),
        "title": info["title"],
        "digest": info["digest"],
        "cover": str(cover) if cover else "",
        "content_chars": info["content_chars"],
        "content_bytes": info["content_bytes"],
        "images": images,
        "warnings": list(info["warnings"]),  # type: ignore[arg-type]
        "title_limit": TITLE_LIMIT,
        "digest_limit": DIGEST_LIMIT,
    }


def run_doctor(html_path: Optional[Path] = None) -> Dict[str, object]:
    load_config_files()
    result: Dict[str, object] = {
        "ok": False,
        "pillow": pillow_ready(),
        "public_ip": public_ip(),
        "app_id": "",
        "has_secret": False,
        "draft_count": None,
        "message": "",
        "article": None,
        "help": [],
        "links": dict(OFFICIAL_LINKS),
    }
    app_id, secret = read_credentials()
    result["app_id"] = app_id
    result["has_secret"] = bool(secret)
    if not app_id or not secret:
        result["message"] = "还没有配置 AppID / AppSecret。先到微信开发者平台复制凭证。"
        result["help"] = ["credentials"]
        return result
    client = WeChatClient(app_id, secret)
    try:
        client.token()
        result["draft_count"] = client.draft_count()
        result["ok"] = True
        result["message"] = f"草稿接口可用，当前草稿箱 {result['draft_count']} 篇。"
    except DraftError as exc:
        result["message"] = str(exc)
        text = str(exc)
        if "40164" in text or "白名单" in text:
            result["help"] = ["whitelist"]
        elif "40125" in text or "40013" in text or "AppSecret" in text or "AppID" in text:
            result["help"] = ["credentials"]
        elif "40243" in text:
            result["help"] = ["credentials"]
        return result
    if html_path:
        result["article"] = serialize_inspect(inspect_article(html_path))
    return result


def run_draft(
    html_path: Path,
    title: Optional[str] = None,
    digest: Optional[str] = None,
    author: Optional[str] = None,
    cover: Optional[Path] = None,
    images_dir: Optional[Path] = None,
    dry_run: bool = False,
    open_comment: bool = False,
    out: Optional[Path] = None,
    log=None,
) -> Dict[str, object]:
    emit = log or (lambda _msg: None)
    load_config_files()
    info = inspect_article(
        html_path,
        images_dir=images_dir,
        cover=cover,
        title=title,
        digest=digest,
    )
    if not info["title"]:
        raise DraftError("缺少标题。请填写标题后再推送。")
    if not dry_run and len(str(info["title"])) > TITLE_LIMIT:
        raise DraftError(
            f"标题 {len(str(info['title']))} 字，超过官方上限 {TITLE_LIMIT} 字。请改短后再推送。"
        )
    if not info.get("cover"):
        raise DraftError("缺少封面图。请指定一张 2.35:1 首图。")

    work_dir = Path(str(info["html_path"])).parent / ".wechat-html-draft"
    prepared: List[Tuple[str, Path, Path]] = []
    compressed: List[Dict[str, object]] = []
    for src, path in info["images"]:  # type: ignore[union-attr]
        ready = prepare_body_image(path, work_dir / "body")
        prepared.append((src, path, ready))
        if ready != path:
            item = {
                "name": path.name,
                "from_kb": round(path.stat().st_size / 1024, 1),
                "to_kb": round(ready.stat().st_size / 1024, 1),
            }
            compressed.append(item)
            emit(f"压图 {path.name}  {item['from_kb']} KB → {item['to_kb']} KB")
    cover_ready = prepare_cover_image(Path(str(info["cover"])), work_dir / "cover")

    if dry_run:
        mapping = {src: str(ready) for src, _, ready in prepared}
        preview = replace_image_srcs(str(info["content"]), mapping)
        target = out or work_dir / f"{Path(str(info['html_path'])).stem}.dry-run.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(preview, encoding="utf-8")
        emit(f"dry-run 已写出 {target}")
        return {
            "ok": True,
            "dry_run": True,
            "preview_path": str(target),
            "compressed": compressed,
            "article": serialize_inspect(info),
        }

    app_id, secret = read_credentials()
    if not app_id or not secret:
        raise DraftError("缺少 WECHAT_APP_ID / WECHAT_APP_SECRET。请先在界面里保存凭证。")

    client = WeChatClient(app_id, secret)
    mapping = {}
    uploaded: Dict[str, str] = {}
    for src, original, ready in prepared:
        key = sha256_file(ready)
        if key not in uploaded:
            emit(f"上传 {original.name}")
            uploaded[key] = client.upload_body_image(ready)
        mapping[src] = uploaded[key]
    content = replace_image_srcs(str(info["content"]), mapping)
    leftover = [src for src in extract_image_srcs(content) if not is_wechat_image_url(src)]
    if leftover:
        raise DraftError("仍有图片未替换成微信地址：\n  " + "\n  ".join(leftover))

    emit(f"上传封面 {Path(str(info['cover'])).name}")
    thumb_media_id = client.upload_cover(cover_ready)
    article: Dict[str, object] = {
        "article_type": "news",
        "title": str(info["title"]),
        "digest": str(info["digest"])[:DIGEST_LIMIT],
        "content": content,
        "thumb_media_id": thumb_media_id,
        "need_open_comment": 1 if open_comment else 0,
        "only_fans_can_comment": 0,
    }
    if author:
        if len(author) > AUTHOR_LIMIT:
            raise DraftError(f"作者名超过 {AUTHOR_LIMIT} 字。")
        article["author"] = author

    media_id = client.add_draft(article)
    emit(f"草稿已创建 media_id={media_id}")
    draft = client.get_draft(media_id)
    news_item = (draft.get("news_item") or [{}])[0]
    remote_content = str(news_item.get("content") or "")
    remote_imgs = len(re.findall(r"<img\b", remote_content, flags=re.IGNORECASE))
    local_imgs = len(extract_image_srcs(content))
    preview_url = str(news_item.get("url") or "")
    emit(f"回读 标题={news_item.get('title')}  正文图={remote_imgs}/{local_imgs}")
    return {
        "ok": True,
        "dry_run": False,
        "media_id": media_id,
        "preview_url": preview_url,
        "remote_images": remote_imgs,
        "local_images": local_imgs,
        "compressed": compressed,
        "article": serialize_inspect(info),
        "mp_url": "https://mp.weixin.qq.com/",
    }


def cmd_doctor(args: argparse.Namespace) -> int:
    load_config_files(Path(args.env) if args.env else None)
    print("wechat-html-draft doctor")
    print("Pillow   已安装" if pillow_ready() else "Pillow   未安装。超限图片压缩会失败：python3 -m pip install -r requirements.txt")
    status = run_doctor(Path(args.html) if args.html else None)
    print(f"公网 IP  {status['public_ip'] or '未能探测，请自行确认白名单'}")
    print(f"开发者平台  {OFFICIAL_LINKS['platform']}")
    print(f"公众号后台  {OFFICIAL_LINKS['mp']}")
    if not status["has_secret"] or not status["app_id"]:
        print("凭证     未找到 WECHAT_APP_ID / WECHAT_APP_SECRET")
        print("         可写在当前目录 .env，或 ~/.wechat-html-draft/.env")
        return 1
    print(f"AppID    {status['app_id']}")
    if not status["ok"]:
        print(f"接口     {status['message']}")
        return 1
    print(f"token    获取成功")
    print(f"草稿箱   当前 {status['draft_count']} 篇，draft 接口可用")
    if args.html:
        info = inspect_article(
            Path(args.html),
            images_dir=Path(args.images_dir) if args.images_dir else None,
            cover=Path(args.cover) if args.cover else None,
            title=args.title,
            digest=args.digest,
        )
        print("")
        print_inspect(info)
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    load_config_files(Path(args.env) if args.env else None)
    html_path = Path(args.html)
    info = inspect_article(
        html_path,
        images_dir=Path(args.images_dir) if args.images_dir else None,
        cover=Path(args.cover) if args.cover else None,
        title=args.title,
        digest=args.digest,
    )
    print_inspect(info)
    result = run_draft(
        html_path,
        title=args.title,
        digest=args.digest,
        author=args.author,
        cover=Path(args.cover) if args.cover else None,
        images_dir=Path(args.images_dir) if args.images_dir else None,
        dry_run=args.dry_run,
        open_comment=args.open_comment,
        out=Path(args.out) if args.out else None,
        log=lambda msg: print(msg),
    )
    if result.get("dry_run"):
        print("         未调用微信接口。确认无误后去掉 --dry-run 再推草稿。")
        return 0
    if int(result.get("remote_images") or 0) < int(result.get("local_images") or 0):
        print("注意     回读图片少于提交数量，请打开草稿箱核对。")
    if result.get("preview_url"):
        print(f"预览     {result['preview_url']}")
    print("下一步   打开 https://mp.weixin.qq.com → 内容管理 → 草稿箱，核对后手动发布。")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from gui_server import serve

    return serve(host=args.host, port=args.port, open_browser=not args.no_browser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="把已排版的公众号 HTML 推进微信草稿箱。"
    )
    parser.add_argument("--env", help="额外的 .env 路径")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="检查凭证、白名单、草稿接口和稿件")
    doctor.add_argument("html", nargs="?", help="可选，顺便检查一篇 HTML")
    doctor.add_argument("--images-dir")
    doctor.add_argument("--cover")
    doctor.add_argument("--title")
    doctor.add_argument("--digest")
    doctor.set_defaults(func=cmd_doctor)

    draft = sub.add_parser("draft", help="上传图片并创建草稿")
    draft.add_argument("html", help="*_公众号排版.html 或其它含正文图的 HTML")
    draft.add_argument("--title", help="默认读取预览页 h1")
    draft.add_argument("--digest", help="默认截取正文前 120 字")
    draft.add_argument("--author")
    draft.add_argument("--cover", help="封面图路径")
    draft.add_argument("--images-dir", help="本地图片目录，默认 HTML 旁的 images/")
    draft.add_argument("--out", help="dry-run 输出路径")
    draft.add_argument("--dry-run", action="store_true", help="只检查、压图、替换本地预览，不调用微信")
    draft.add_argument("--open-comment", action="store_true", help="打开评论")
    draft.set_defaults(func=cmd_draft)

    gui = sub.add_parser("gui", help="打开本地界面，并自动拉起浏览器")
    gui.add_argument("--host", default="127.0.0.1")
    gui.add_argument("--port", type=int, default=8777)
    gui.add_argument("--no-browser", action="store_true", help="只启动服务，不自动打开浏览器")
    gui.set_defaults(func=cmd_gui)
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args) or 0)
    except DraftError as exc:
        eprint(f"失败：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

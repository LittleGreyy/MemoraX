"""MemoraX 客户端：把 API 封装成几个好用的函数。

1 号负责。2 号、3 号不用直接碰 HTTP，调 MemoryStore 就行。

API 关键点（踩过坑）：
- 鉴权头是 Authorization: Token {key}，不是 Bearer。
- 写入是异步的：add 返回 task_id，必须轮询到 status=success 才能搜到。
- 时间戳用毫秒级整数（time.time()*1000）。
- Add 请求里没有 mem_type 参数：记忆分类是 MemoraX 自己抽取的 categories，
  不是调用方写的。要在协议层分域，用 user_id 隔离 + metadata 打标。
- 检索过滤只能放在 filters 里（agent_id / app_id / session_id / mem_type / created_at），
  MemoraX 不支持按任意 metadata 键过滤。
"""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "https://platform.memoraxai.com"


def load_dotenv(path=None):
    """零依赖读取 .env（KEY=VALUE），已存在的环境变量不覆盖。"""
    if path is not None:
        candidates = [Path(path)]
    else:
        here = Path(__file__).resolve()
        # 先看当前目录，再看项目根目录（src/ 的上一级）
        candidates = [Path.cwd() / ".env", here.parent.parent / ".env"]
    env_file = next((p for p in candidates if p.is_file()), None)
    if env_file is None:
        return
    for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


class MemoraxClient:
    def __init__(self, api_key=None, base_url=None):
        load_dotenv()
        self.key = api_key or os.environ.get("MEMORAX_API_KEY", "")
        self.base = (base_url or os.environ.get(
            "MEMORAX_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        if not self.key:
            raise ValueError("请先设置环境变量 MEMORAX_API_KEY（或建 .env 填 Key，参考 .env.example）")
        self.headers = {
            "Authorization": f"Token {self.key}",
            "Content-Type": "application/json",
        }

    def _call(self, method, path, body=None, retries=3):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        last_error = None
        for attempt in range(retries):
            req = urllib.request.Request(self.base + path, data=data, headers=self.headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                    # 文档：错误响应也可能带 success=false + error（HTTP 状态未必非 200）
                    if isinstance(result, dict) and result.get("success") is False:
                        raise RuntimeError(f"接口返回失败: {result.get('error') or result}")
                    return result
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                # 429 限流：所有请求都可以退避重试；
                # 5xx 只对幂等的 GET（查任务状态）重试，POST 写入重试可能重复写一条记忆
                retryable = exc.code == 429 or (method == "GET" and exc.code in (500, 502, 503, 504))
                if retryable and attempt < retries - 1:
                    last_error = exc
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                # 网络抖动：GET 可以安全重试；POST 直接报错，避免重复写入
                if method == "GET" and attempt < retries - 1:
                    last_error = exc
                    time.sleep(1.0 * (attempt + 1))
                    continue
                reason = getattr(exc, "reason", exc)
                raise RuntimeError(f"网络错误（{self.base} 连不上）: {reason}") from exc
        raise RuntimeError(f"重试 {retries} 次仍失败: {last_error}")

    def add(self, user_id, content, *, agent_id, session_id, app_id,
            timestamp_ms=None, metadata=None, mode="default", content_type="work"):
        """写入一条记忆，返回 task_id。注意此时还没真正写完，要再调 wait。"""
        body = {
            "user_id": user_id,
            "messages": [{
                "role": "user",
                "content": content,
                "timestamp": timestamp_ms if timestamp_ms is not None else int(time.time() * 1000),
            }],
            "async_mode": True,
            "mode": mode,
            "content_type": content_type,
            "agent_id": agent_id,
            "session_id": session_id,
            "app_id": app_id,
        }
        if metadata:
            body["metadata"] = metadata
        if timestamp_ms is not None:
            # 请求级事件时间（文档：写入 event_created_at 元数据）；不传就由服务端用当前时间
            body["timestamp"] = int(timestamp_ms)
        result = self._call("POST", "/v1/memories/add", body)
        data = result.get("data") if isinstance(result, dict) else None
        task_id = data.get("task_id") if isinstance(data, dict) else None
        if not task_id:
            raise RuntimeError(f"Add 响应里没有 data.task_id: {result}")
        return task_id

    def wait(self, task_id, *, timeout=60, interval=1.5):
        """轮询任务状态，成功返回 True，失败或超时抛错。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self._call("GET", f"/v1/memories/add/status/{task_id}")
            data = result.get("data") if isinstance(result.get("data"), dict) else result
            status = data.get("status")
            if status == "success":
                return True
            if status == "failed":
                raise RuntimeError(f"写入失败: {data.get('error') or data}")
            time.sleep(interval)
        raise TimeoutError(f"轮询超时（{timeout}s），task_id={task_id}")

    def add_and_wait(self, *args, **kwargs):
        """写入并等到成功，返回 task_id。日常用这个。"""
        task_id = self.add(*args, **kwargs)
        self.wait(task_id)
        return task_id

    def search(self, user_id, query, *, top_k=5, mode="fast", output_mode="summary", filters=None):
        """检索记忆，返回命中列表（list[dict]）。

        filters 例：{"and": [{"agent_id": {"eq": "researcher"}},
                             {"app_id": {"eq": "t7-agent-memory"}}]}
        注意：服务端 top_k 是每路召回数量，返回条数最多可能是 2*top_k，需要的话调用方自己截断。
        """
        body = {
            "user_id": user_id,
            "query": query,
            "mode": mode,
            "output_mode": output_mode,
            "top_k": top_k,
        }
        if filters:
            body["filters"] = filters
        result = self._call("POST", "/v1/memories/search", body)
        data = result.get("data") or {}
        return data.get("data") or []

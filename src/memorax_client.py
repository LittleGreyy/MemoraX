"""MemoraX 客户端：把 API 封装成几个好用的函数。

1 号负责。2 号、3 号不用直接碰 HTTP，调这个类就行。

API 关键点（踩过坑）：
- 鉴权头是 Authorization: Token {key}，不是 Bearer。
- 写入是异步的：add 返回 task_id，必须轮询到 status=success 才能搜到。
- 时间戳用毫秒级整数（time.time()*1000）。
"""

import json
import os
import time
import urllib.error
import urllib.request


class MemoraxClient:
    def __init__(self, api_key=None, base_url=None):
        self.key = api_key or os.environ.get("MEMORAX_API_KEY", "")
        self.base = (base_url or os.environ.get(
            "MEMORAX_BASE_URL", "https://platform.memoraxai.com")).rstrip("/")
        if not self.key:
            raise ValueError("请先设置环境变量 MEMORAX_API_KEY（或建 .env 填 Key）")
        self.headers = {
            "Authorization": f"Token {self.key}",
            "Content-Type": "application/json",
        }

    def _call(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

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
        result = self._call("POST", "/v1/memories/add", body)
        return result["data"]["task_id"]

    def wait(self, task_id, *, timeout=60, interval=2):
        """轮询任务状态，成功返回 True，失败或超时抛错。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self._call("GET", f"/v1/memories/add/status/{task_id}")
            data = result.get("data") if isinstance(result.get("data"), dict) else result
            status = data.get("status")
            if status == "success":
                return True
            if status == "failed":
                raise RuntimeError(f"写入失败: {data}")
            time.sleep(interval)
        raise TimeoutError(f"轮询超时（{timeout}s），task_id={task_id}")

    def add_and_wait(self, *args, **kwargs):
        """写入并等到成功，返回 task_id。日常用这个。"""
        task_id = self.add(*args, **kwargs)
        self.wait(task_id)
        return task_id

    def search(self, user_id, query, *, top_k=5, mode="fast", output_mode="summary"):
        """检索记忆，返回命中列表（list[dict]）。"""
        body = {
            "user_id": user_id,
            "query": query,
            "mode": mode,
            "output_mode": output_mode,
            "top_k": top_k,
        }
        result = self._call("POST", "/v1/memories/search", body)
        data = result.get("data") or {}
        return data.get("data") or []

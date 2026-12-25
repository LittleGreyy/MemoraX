"""2 号交付的演示入口：跑一遍「调研 → 产品 → 写作」记忆接力，产出 trace.json 给 3 号界面。

用法：
    python scripts/demo_chain.py --dry-run        # 离线假服务：不烧配额，可反复跑（写 web/trace.dryrun.json，不覆盖 live）
    python scripts/demo_chain.py --serve          # 起本地静态服务看 web/index.html（默认端口 8765）
    python scripts/demo_chain.py                  # 真 MemoraX：先跑 scripts/seed_history.py 再跑本脚本
可选：
    --out PATH        trace 输出路径（live 默认 web/trace.json；dry-run 默认 web/trace.dryrun.json）
    --session ID      现场会话 id（默认 live-<时间>；dry-run 默认 dryrun-<时间>）
    --port N          --serve 端口（默认 8765）
    --seed            真服务模式下先幂等灌预置历史（等价于先跑 seed_history.py）

说明：
- 真服务模式用独立 app_id=t7-agent-memory-live-<时间戳> 的账本吗？不：现场数据要写进演示账本
  conflict_ledger.json（预置历史也在这个账本里），每次跑前请先确认演示账本状态；
  反复彩排请用 --ledger 指定彩排账本 + --app-id 独立 app_id，免得把预置历史搅乱。
- trace 的 meta.mode 会如实写 dry-run / live，界面顶部要显示，答辩不许把 dry-run 说成真服务。
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import run_chain  # noqa: E402
from src.memory_store import MemoryStore  # noqa: E402

DEFAULT_OUT = ROOT / "web" / "trace.json"
# dry-run 默认产物：单独放 trace.dryrun.json / .js，绝不覆盖 live 的 web/trace.json / trace.js
DRYRUN_OUT = ROOT / "web" / "trace.dryrun.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="T7 记忆接力演示链路（产出 web/trace.json）")
    parser.add_argument("--dry-run", action="store_true", help="离线假服务，不连真 MemoraX")
    parser.add_argument("--out", default=None,
                        help="trace 输出路径（live 默认 web/trace.json；dry-run 默认 web/trace.dryrun.json）")
    parser.add_argument("--session", default=None)
    parser.add_argument("--ledger", default=None, help="账本路径（彩排建议单独一份）")
    parser.add_argument("--app-id", default=None, help="app_id（彩排建议独立）")
    parser.add_argument("--seed", action="store_true", help="真服务模式下先幂等灌入预置历史")
    parser.add_argument("--serve", action="store_true", help="起本地静态服务预览 web/index.html")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    # 没显式给 --out 时按模式取默认：dry-run 写 trace.dryrun.json，不碰 live 产物
    if args.out is None:
        args.out = str(DRYRUN_OUT if args.dry_run else DEFAULT_OUT)

    session = args.session or f"{'dryrun' if args.dry_run else 'live'}-{time.strftime('%Y%m%d-%H%M%S')}"

    if args.dry_run:
        import tempfile

        from src.fake_memorax import FakeMemorax
        from scripts.seed_history import seed

        tmp = tempfile.mkdtemp()
        store = MemoryStore(client=FakeMemorax(),
                            ledger_path=args.ledger or os.path.join(tmp, "conflict_ledger.json"),
                            app_id=args.app_id or "t7-agent-memory")
        mode = "dry-run"
        print(f"[dry-run] 假服务 + 临时账本（{tmp}），不调真实接口")
        if args.seed or True:  # dry-run 默认灌预置历史，才能演示「继承调研结论」
            stats = seed(store, log=lambda *a: None)
            print(f"[dry-run] 预置历史写入: {stats}")
    else:
        if not os.environ.get("MEMORAX_API_KEY") and not (ROOT / ".env").is_file():
            print("没找到 MEMORAX_API_KEY（.env 或环境变量），先跑 --dry-run。")
            return 2
        store = MemoryStore(ledger_path=args.ledger, app_id=args.app_id)
        mode = "live"
        if args.seed:
            from scripts.seed_history import seed
            stats = seed(store)
            print(f"[live] 预置历史写入: {stats}")
        print(f"[live] app_id={store.app_id}，账本={store.ledger_path}")

    trace = run_chain(store, session_id=session, mode=mode)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    # 同时写一份同名 .js：直接双击 web/index.html（file:// 下 fetch 被浏览器拦）也能看。
    # 用 out.with_suffix(".js") 而不是固定写 trace.js：--out 指向别的文件（彩排/离线快照）时
    # 不会把 web/trace.js（live 产物）覆盖掉。
    (out.with_suffix(".js")).write_text(
        "window.__TRACE__ = " + json.dumps(trace, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"trace 已写到 {out}（同名 .js 供 file:// 直接打开 index.html）")
    print(f"步骤数={len(trace['steps'])}，统计={trace['snapshot']['summary']}")

    if args.serve:
        import http.server
        import functools

        handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                    directory=str(out.parent))
        os.chdir(str(out.parent))
        with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as httpd:
            print(f"预览：http://127.0.0.1:{args.port}/index.html （Ctrl+C 结束）")
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

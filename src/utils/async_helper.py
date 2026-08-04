"""
异步工具调用的统一中间层。

核心 API:
    - set_main_loop(loop)        注入主事件循环（应在子线程中 run_forever）
    - safe_call(func, *a, **kw)  万能调用：无论同步/异步函数，最终同步返回结果

设计原理:
    SandboxEngine 等异步类在 initialize 时会把资源（HTTP 连接、Sandbox 对象、
    CodeInterpreter 等）绑定到当时的事件循环。若在另一个循环里 await 这些
    资源会触发 "attached to a different loop" 错误。

    因此本模块约定:
        程序启动时在子线程跑一个长生命周期的事件循环，并通过 set_main_loop 注入。
        所有同步代码中的异步工具调用都通过 safe_call 走 run_coroutine_threadsafe，
        把协程调度回这个 loop 执行，既保留资源绑定，又能把异步结果同步返回。
"""
import asyncio
import inspect
import concurrent.futures

# 由外部注入的、跑在子线程中的主事件循环
_main_loop = None


def set_main_loop(loop):
    """注入主事件循环引用。loop 应已在另一个线程中 run_forever。"""
    global _main_loop
    _main_loop = loop


def get_main_loop():
    """获取当前注入的主事件循环（可能为 None）。"""
    return _main_loop


def safe_call(func, *args, **kwargs):
    """
    万能工具调用中间函数：不论同步还是异步函数，最终都以同步输出。

    调用示例:
        result = safe_call(function_to_call, **function_args)

    分支策略（按优先级）:
        ① 同步函数 (def func): 直接调用并返回结果
        ② 异步函数 (async def func) + 已注入主 loop:
            通过 run_coroutine_threadsafe 提交到主 loop，阻塞等待结果
        ③ 异步函数 + 当前线程没有运行 loop: 用 asyncio.run 兜底
        ④ 异步函数 + 当前线程已经在 loop 中（如 async 框架内）:
            用线程池跑独立 loop（仅适用于不依赖外部 loop-bound 资源的工具）
    """
    # ① 同步函数直接调用
    if not inspect.iscoroutinefunction(func):
        return func(*args, **kwargs)

    # 异步函数：构造协程
    coro = func(*args, **kwargs)

    # ② 优先策略：提交给外部注入的主 loop
    # 这是唯一能正确共享 SandboxEngine 等 loop-bound 资源的方式
    if _main_loop is not None and _main_loop.is_running():
        future = asyncio.run_coroutine_threadsafe(coro, _main_loop)
        return future.result()

    # ③ 兜底：当前线程没在跑 loop，直接 asyncio.run
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    # ④ 当前线程已在 loop 中（但我们在同步代码里没法 await）
    #    用线程池跑独立 loop；注意此分支无法访问主 loop 上的 loop-bound 资源
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()

"""A tool call never holds the server's event loop (0.9.5, reports/165).

Every tool is a plain function, and the SDK runs a plain tool function on the event
loop. While one search ran, the server answered nothing else, the host's health check
included; on the hosted endpoint a search over twenty seconds had its response cut
(run 47878165767). Each tool is now handed to a worker thread, one call at a time.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import threading
import time

import pytest
from mcp.shared.memory import create_connected_server_and_client_session as connect

from openhire import mcp_server
from openhire.mcp_server import _off_the_loop, mcp


def test_every_registered_tool_is_handed_to_a_worker_thread():
    tools = mcp._tool_manager.list_tools()
    assert tools
    for tool in tools:
        assert tool.is_async, f"{tool.name} would run on the event loop"
        assert inspect.iscoroutinefunction(tool.fn), tool.name
        # What the module exposes is still the plain function: tests and the CLI call it.
        plain = getattr(mcp_server, tool.name)
        assert not inspect.iscoroutinefunction(plain), tool.name
        assert tool.fn.__wrapped__ is plain, tool.name


async def test_the_loop_keeps_running_while_a_call_blocks():
    released = threading.Event()

    def long_search():
        # Returns only once the loop has done something. On the loop itself this
        # would wait out the five seconds and say False.
        return released.wait(timeout=5)

    call = asyncio.ensure_future(_off_the_loop(long_search)())
    await asyncio.sleep(0.05)
    assert not call.done()
    released.set()
    assert await call is True


async def test_the_server_answers_another_request_while_a_tool_runs(monkeypatch):
    started, released = threading.Event(), threading.Event()

    def slow_portals(sector):
        started.set()
        return {"released_by_the_loop": released.wait(timeout=5)}

    monkeypatch.setattr(mcp_server.service, "list_portals", slow_portals)
    async with connect(mcp) as client:
        call = asyncio.ensure_future(client.call_tool("list_portals", {}))
        deadline = time.monotonic() + 5
        while not started.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert started.is_set()
        # A second request is answered while the first tool call is still running.
        listed = await asyncio.wait_for(client.list_tools(), timeout=3)
        assert listed.tools
        assert not call.done()
        released.set()
        result = await call
    assert json.loads(result.content[0].text) == {"released_by_the_loop": True}


async def test_calls_run_one_at_a_time_and_not_on_the_loop_thread():
    guard = threading.Lock()
    inside = most = 0

    def tool():
        nonlocal inside, most
        with guard:
            inside += 1
            most = max(most, inside)
        time.sleep(0.02)
        with guard:
            inside -= 1
        return threading.get_ident()

    call = _off_the_loop(tool)
    threads = await asyncio.gather(*(call() for _ in range(8)))
    assert most == 1
    assert threading.get_ident() not in threads


async def test_arguments_and_errors_pass_through_and_the_turn_is_given_back():
    def tool(a, b=2):
        if a == "boom":
            raise ValueError("no")
        return {"a": a, "b": b}

    call = _off_the_loop(tool)
    assert await call(a=1, b=3) == {"a": 1, "b": 3}
    with pytest.raises(ValueError):
        await call(a="boom")
    # The failed call released its turn: the next one is not left waiting.
    assert await asyncio.wait_for(call(a=1), timeout=3) == {"a": 1, "b": 2}
    assert not mcp_server._TOOL_TURN.locked()


def test_the_turn_is_a_thread_lock_not_an_event_loop_one():
    # A module-level asyncio lock binds to the first loop that waits on it
    # (tests/test_per_loop_semaphore.py); a tool call waits for its turn in the worker.
    assert isinstance(mcp_server._TOOL_TURN, type(threading.Lock()))


def test_a_tool_is_not_wrapped_twice():
    assert mcp_server._move_tools_off_the_loop() == []

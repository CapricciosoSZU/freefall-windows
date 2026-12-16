"""Run real MCP client/server sessions against a desktop stub, with no display or network."""

import asyncio
import base64
import json
from unittest.mock import AsyncMock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.desktop.mcp import build


def test_desktop_tool_contract_and_shutdown():
    controller = AsyncMock()
    metadata = {"frame_id": "frame1", "width": 320, "height": 240, "label": "主屏"}
    image = b"\xff\xd8fixture\xff\xd9"
    controller.displays.return_value = [{"display_id": 9}]
    controller.observe.return_value = (metadata, image)
    controller.act.return_value = {"executed": 2}
    controller.stop.return_value = {"stopped": True}
    controller.status.return_value = {"active": False}
    lines = ["click 100 20", 'type "中文"']
    intent = "Enter text into the search field without submitting"

    async def run():
        async with create_connected_server_and_client_session(build(controller)) as client:
            schemas = {tool.name: tool.inputSchema for tool in (await client.list_tools()).tools}
            assert set(schemas) == {
                "freefall_displays",
                "freefall_observe",
                "freefall_act",
                "freefall_stop",
                "freefall_status",
            }
            observe = schemas["freefall_observe"]["properties"]
            assert set(observe) == {"display"}
            assert observe["display"]["default"] == 0
            act = schemas["freefall_act"]
            assert set(act["required"]) == {"frame_id", "lines", "intent"}
            assert act["properties"]["lines"]["maxItems"] == 8
            assert not controller.mock_calls

            status = await client.call_tool("freefall_status", {})
            assert status.structuredContent == {"active": False}
            controller.status.assert_awaited_once_with()

            displays = await client.call_tool("freefall_displays", {})
            assert displays.structuredContent == {"displays": [{"display_id": 9}]}
            controller.observe.assert_not_awaited()
            shot = await client.call_tool("freefall_observe", {})
            controller.observe.assert_awaited_once_with(0)
            text, jpeg = shot.content
            assert text.type == "text" and json.loads(text.text) == metadata
            assert jpeg.type == "image" and jpeg.mimeType == "image/jpeg"
            assert base64.b64decode(jpeg.data, validate=True) == image

            action = await client.call_tool("freefall_act", {"frame_id": "frame1", "lines": lines, "intent": intent})
            controller.act.assert_awaited_once_with("frame1", lines, intent)
            assert action.structuredContent == {"executed": 2}
            stopped = await client.call_tool("freefall_stop", {})
            assert stopped.structuredContent == {"stopped": True}
            controller.stop.assert_awaited_once_with()
        controller.close.assert_awaited_once_with()

    asyncio.run(run())


@pytest.mark.parametrize(
    "args",
    [
        {"frame_id": "frame1", "lines": ["move 1 2"]},
        {"frame_id": "frame1", "lines": ["move 1 2"], "intent": "  "},
        {"lines": ["move 1 2"], "intent": "move"},
        {"frame_id": "", "lines": ["move 1 2"], "intent": "move"},
        {"frame_id": "frame1", "lines": [], "intent": "move"},
        {"frame_id": "frame1", "lines": ["wait 10"] * 9, "intent": "wait"},
        {"frame_id": "frame1", "lines": ["wait 10\nclick 0 0"], "intent": "wait"},
    ],
)
def test_bad_arguments_never_reach_controller(args):
    controller = AsyncMock()

    async def run():
        async with create_connected_server_and_client_session(build(controller)) as client:
            result = await client.call_tool("freefall_act", args)
            assert result.isError
        controller.act.assert_not_awaited()

    asyncio.run(run())


def test_stale_frame_returns_an_error_without_retrying():
    controller = AsyncMock()
    controller.act.side_effect = ValueError("expired frame")

    async def run():
        async with create_connected_server_and_client_session(build(controller)) as client:
            error = await client.call_tool(
                "freefall_act", {"frame_id": "old", "lines": ["click 1 2"], "intent": "focus"}
            )
            assert error.isError and "expired frame" in error.content[0].text
        controller.act.assert_awaited_once_with("old", ["click 1 2"], "focus")
        controller.close.assert_awaited_once_with()

    asyncio.run(run())

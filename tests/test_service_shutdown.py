import asyncio

from iot_discovery import app as app_module


def test_background_shutdown_second_cancel_bounds_stubborn_cleanup(monkeypatch):
    monkeypatch.setattr(app_module, "BACKGROUND_TASK_SHUTDOWN_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "BACKGROUND_TASK_SECOND_CANCEL_TIMEOUT_SECONDS", 0.05)

    async def scenario():
        first_cancel = asyncio.Event()
        events = []

        async def publish(name, payload):
            events.append((name, payload))

        async def stubborn():
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                first_cancel.set()
                await asyncio.Future()

        task = asyncio.create_task(stubborn(), name="stubborn-provider")
        await asyncio.sleep(0)
        remaining = await asyncio.wait_for(
            app_module._cancel_background_tasks([task], publish), timeout=0.25
        )
        assert first_cancel.is_set()
        assert remaining == []
        assert task.cancelled()
        assert any(name == "service.background_shutdown_delayed" for name, _ in events)

    asyncio.run(scenario())


def test_background_shutdown_clean_task_needs_no_escalation(monkeypatch):
    monkeypatch.setattr(app_module, "BACKGROUND_TASK_SHUTDOWN_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(app_module, "BACKGROUND_TASK_SECOND_CANCEL_TIMEOUT_SECONDS", 0.05)

    async def scenario():
        events = []

        async def publish(name, payload):
            events.append((name, payload))

        async def normal():
            await asyncio.Future()

        task = asyncio.create_task(normal(), name="normal-provider")
        await asyncio.sleep(0)
        remaining = await app_module._cancel_background_tasks([task], publish)
        assert remaining == []
        assert task.cancelled()
        assert events == []

    asyncio.run(scenario())

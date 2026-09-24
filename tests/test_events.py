import asyncio

from iot_discovery.events import EventBroker


def test_event_broker_fans_out_and_retains_history():
    async def scenario():
        broker = EventBroker(history_size=3)
        queue = await broker.subscribe()
        event = await broker.publish("scan.completed", {"device_count": 4})
        received = await asyncio.wait_for(queue.get(), timeout=0.2)
        recent = await broker.recent()
        await broker.unsubscribe(queue)
        return event, received, recent

    event, received, recent = asyncio.run(scenario())
    assert event["sequence"] == 1
    assert received == event
    assert recent == [event]


def test_event_broker_history_is_bounded():
    async def scenario():
        broker = EventBroker(history_size=2)
        for index in range(4):
            await broker.publish("tick", {"index": index})
        return await broker.recent(10)

    recent = asyncio.run(scenario())
    assert [item["payload"]["index"] for item in recent] == [2, 3]

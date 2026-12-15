"""Drive the actual review UI and compare resulting document state."""

import asyncio
import json


async def check(page, driver):
    async def wait(predicate, label, timeout=12):
        deadline = asyncio.get_running_loop().time() + max(timeout, driver.pace * 160)
        while not await predicate():
            if asyncio.get_running_loop().time() >= deadline:
                raise AssertionError(f"{label}: {await page.locator('#status').inner_text()}")
            await asyncio.sleep(.015)

    async def ready():
        return await page.locator("#run").is_enabled()

    async def review():
        await page.locator("#review").click()
        await wait(ready, "review unavailable")

    async def verified():
        return driver.last_result is not None

    await page.locator("#request").fill('Set text to "Agenda", then move Done before Draft, then scroll down 100 pixels.')
    await review()
    initial = await page.locator("#pace").input_value()
    alternative = "65" if initial != "65" else "5"
    await page.locator("#pace").select_option(alternative)
    assert not await ready(), "pace edit retained approval"
    await review()
    assert driver.pace == int(alternative) / 1000
    assert f"{alternative} ms per input" in await page.locator("#status").inner_text()
    assert await page.locator("#editor").inner_text() == "Draft for review."
    await page.locator("#run").click()
    await wait(verified, "English plan did not verify")
    english = driver.last_result.copy()
    await page.locator("#pace").select_option(initial)
    assert english["text"] == "Agenda" and english["order"] == ["Done", "Draft", "Review"] and english["scroll"] == 100
    await page.locator("#request").fill('Set text to "partial", then email someone.')
    await page.locator("#review").click()
    async def refused():
        return "Use Set text" in await page.locator("#status").inner_text()
    await wait(refused, "unsupported English clause accepted")
    assert not await ready() and await page.locator("#editor").inner_text() == "Agenda"
    await page.locator("#mode").select_option("json")
    # Reset the synthetic fixture for its independent expert-JSON demonstration.
    await page.evaluate("""()=>{editor.textContent='Draft for review.';paper.scrollTop=0;
      for(const name of ['Draft','Review','Done'])cards.append([...cards.children].find(el=>el.textContent===name))}""")
    sample = await page.locator("#plan").input_value()
    await review()
    await page.locator("#plan").fill(sample + " ")
    assert not await ready(), "edited plan retained approval"
    await review()
    # A script-side edit does not produce a browser input event. The independent
    # snapshot recheck must also refuse an otherwise valid, already reviewed plan.
    await page.locator("#editor").evaluate("e=>e.textContent='Changed before dispatch.'")
    await page.locator("#run").click()
    async def stale():
        return "changed after review" in await page.locator("#status").inner_text()
    await wait(stale, "stale source accepted")
    assert driver.completed == [] and driver.last_result is None
    await page.locator("#editor").evaluate("e=>e.textContent='Draft for review.'")
    await review()
    await page.locator("#run").click()
    await wait(verified, "demo did not verify")
    first = driver.last_result
    completed = driver.completed.copy()
    assert len(completed) == 11
    assert not await ready(), "plan replay possible"
    assert first["text"] == "Ready for review. Ready for review."
    assert first["order"] == ["Done", "Draft", "Review"] and first["scroll"] >= 80

    # Interruption occurs via a trusted Escape while the producer is running.
    stop_plan = {"actions": [{"op": "click", "at": [140, 55]}, {"op": "select_all"},
                             {"op": "type", "text": "interruptible " * 14}],
                 "expect": {"text": "interruptible " * 14, "order": first["order"], "min_scroll": 0}}
    await page.locator("#plan").fill(json.dumps(stop_plan))
    await review()
    await page.locator("#run").click()
    async def typing():
        return (await page.locator("#editor").inner_text()).startswith("int")
    await wait(typing, "typing did not start")
    assert "Step 3 of 3" in await page.locator("#status").inner_text()
    await page.keyboard.press("Escape")
    stopped = await page.locator("#editor").inner_text()
    await asyncio.sleep(max(.15, driver.pace * 3))
    assert await page.locator("#editor").inner_text() == stopped and stopped != stop_plan["expect"]["text"]
    assert not await ready() and driver.last_result is None
    drag_plan = {"actions": [{"op": "drag", "from": [730, 160], "to": [501, 32]}],
                 "expect": {"text": stopped, "order": ["Review", "Done", "Draft"], "min_scroll": 0}}
    await page.locator("#plan").fill(json.dumps(drag_plan))
    await review()
    await page.locator("#run").click()
    async def dragging():
        return driver.held and await page.evaluate("dragged!==null")
    await wait(dragging, "drag did not start")
    await page.keyboard.press("F2")
    async def released():
        return not driver.held and await page.locator("#review").is_enabled()
    await wait(released, "held button did not release")
    assert await page.locator("#cards .card").all_text_contents() == first["order"]
    assert "Unexpected input" in await page.locator("#status").inner_text() and not await ready()
    return {"verified": True, "pace_edit_invalidated": True, "progress_verified": True,
            "english_result": english, "partial_english_refused": True, "stale_workspace_denied": True, "unexpected_key_cancelled_drag": True,
            "held_button_released": True, "operations": completed, "result": first, "edit_invalidated": True,
            "replay_denied": True, "stopped_mid_type": True}

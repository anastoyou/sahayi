"""Test what keeps requests small: pruning, checkpoints and usage."""

import json

from sahayi.core import agent as agent_module
from sahayi.core import context
from sahayi.core.context import compaction_point, estimate_tokens, prepare_history
from tests.test_agent import agent, call, run, service  # noqa: F401


def step(number, output="done", name="add"):
    return [
        {"role": "assistant", "content": "", "tool_calls": [call(name, number=number)]},
        {"role": "tool", "tool_call_id": f"call_{number}", "content": output},
    ]


def image():
    return {"role": "user", "content": [{"type": "text", "text": "Screenshot"}]}


def test_old_output_is_pruned_but_recent_output_and_skills_are_not():
    messages = [{"role": "user", "content": "go"}]
    messages += step(0, "s" * 5000, "read_skill")
    for number in range(1, 6):
        messages += step(number, f"start{'x' * 5000}end")
    sizes = [len(m["content"]) for m in prepare_history(messages, True) if m["role"] == "tool"]
    assert sizes[0] == 5000 and sizes[3:] == [5008] * 3
    assert all(size < 1000 for size in sizes[1:3])
    pruned = prepare_history(messages, True)[4]["content"]
    assert pruned.startswith("start") and pruned.endswith("end")
    assert len(messages[4]["content"]) == 5008  # The original is untouched


def test_old_long_commands_are_shortened_and_stay_valid():
    messages = [{"role": "user", "content": "go"}]
    for number in range(5):
        arguments = json.dumps({"command": 'echo "അ"\n' * 200, "wait": 5})
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [call("run", arguments, number=number)],
            }
        )
        messages.append(
            {"role": "tool", "tool_call_id": f"call_{number}", "content": "done"}
        )
    sent = [
        json.loads(m["tool_calls"][0]["function"]["arguments"])
        for m in prepare_history(messages, True)
        if m.get("tool_calls")
    ]
    assert [len(a["command"]) < 400 for a in sent] == [True, True, False, False, False]
    assert all(a["wait"] == 5 for a in sent)
    assert "characters removed" in sent[0]["command"]


def test_replaced_control_lists_are_dropped_but_recent_ones_stay():
    messages = [{"role": "user", "content": "go"}]
    for number in range(5):
        messages += step(number, "1 Button " * 50, "inspect_window")
    sent = [m["content"] for m in prepare_history(messages, True) if m["role"] == "tool"]
    assert [text.startswith("[An older list") for text in sent] == [True, True] + [False] * 3


def test_screenshots_are_dropped_after_some_steps():
    messages = [{"role": "user", "content": "go"}, *step(1), image(), *step(2), *step(3)]
    assert any(map(context.is_image, prepare_history(messages, True)))
    messages += step(4)
    assert not any(map(context.is_image, prepare_history(messages, True)))


def test_only_the_latest_screenshots_are_sent():
    messages = [{"role": "user", "content": "go"}, *step(1), image(), *step(2), image()]
    messages += step(3)
    result = prepare_history(messages, True)
    assert [i for i, m in enumerate(result) if context.is_image(m)] == [5]


def test_compaction_never_separates_a_call_from_its_result():
    messages = [{"role": "user", "content": "go"}]
    assert compaction_point(messages) == 0
    for number in range(60):
        messages += step(number, "y" * 1500)
    point = compaction_point(messages)
    assert messages[point]["role"] == "assistant"
    assert context.text_size(messages[point:]) <= context.KEEP_RECENT
    huge = [{"role": "user", "content": "go"}, *step(1, "z" * 90_000)]
    assert compaction_point(huge) == 0  # Nothing before it is worth summarising


def fill(agent, words="call 5551234 when done"):  # noqa: F811
    chat = agent.store.new_conversation("old")
    agent.store.add_message(chat, {"role": "user", "content": words})
    for number in range(60):
        for message in step(number, "y" * 1500):
            agent.store.add_message(chat, message)
    agent.store.add_message(chat, {"role": "assistant", "content": "finished"})
    return chat


def test_long_chat_is_replaced_by_a_checkpoint(agent, service):  # noqa: F811
    chat = fill(agent)
    count = len(agent.store.messages(chat))
    service.answers += ["Goal: add numbers", "first", "second"]
    assert run(agent, "hello", chat=chat)[1] == "first"
    summarise, request = service.requests
    assert "tools" not in summarise
    assert len(json.dumps(request["messages"])) < 30_000
    earlier = request["messages"][1]["content"]
    assert "Goal: add numbers" in earlier and "call 5551234 when done" in earlier
    assert request["messages"][-1]["content"] == "hello"

    assert run(agent, "again", chat=chat)[1] == "second"  # The checkpoint is reused
    assert len(service.requests) == 3
    assert service.requests[2]["messages"][1]["content"] == earlier
    assert len(agent.store.messages(chat)) == count + 4  # Nothing was deleted

    agent.store.delete_conversation(chat)
    assert agent.store.checkpoint(chat) == ("", 0)


def test_checkpoint_covers_the_right_messages_despite_screenshots(agent, service, monkeypatch):  # noqa: F811, E501
    # The message and three steps, each a call, a result and a screenshot. Cover one step.
    monkeypatch.setattr(
        agent_module, "compaction_point", lambda messages: 4 if len(messages) == 10 else 0
    )
    service.answers += [[call("picture", number=n)] for n in range(3)]
    service.answers += ["notes", "end"]
    chat, reply = run(agent)
    assert reply == "end"
    summary, covered = agent.store.checkpoint(chat)
    assert (summary, covered) == ("notes", 3)
    rest = agent.store.messages(chat)[covered:]
    sent = [m for m in service.requests[-1]["messages"][2:] if m["role"] != "user"]
    assert [m["role"] for m in sent] == [m["role"] for m in rest[:-1]]
    assert sent[0]["tool_calls"][0]["id"] == rest[0]["tool_calls"][0]["id"]


def test_task_goes_on_when_no_summary_can_be_made(agent, service):  # noqa: F811
    chat = fill(agent)
    service.answers += [400, "still works"]
    assert run(agent, "hello", chat=chat)[1] == "still works"
    assert agent.store.checkpoint(chat) == ("", 0)
    assert len(json.dumps(service.requests[1]["messages"])) < context.MAX_HISTORY_TEXT


def test_usage_is_reported(agent, service):  # noqa: F811
    import asyncio

    from sahayi.core.permissions import PermissionGate

    service.answers += [[call("add", '{"a": 1, "b": 2}')], "3"]
    seen = []

    async def emit(event):
        if event["type"] == "usage":
            seen.append(event)

    chat = agent.store.new_conversation("go")
    asyncio.run(agent.run(chat, "go", PermissionGate(), emit))
    assert [event["requests"] for event in seen] == [1, 2]
    assert seen[1]["input"] > seen[0]["input"] > 100 and seen[1]["estimated"]
    assert estimate_tokens([{"role": "user", "content": "അ" * 100}]) >= 100

<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen

SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the included `LICENSE` file.
-->

# asyncio self-pipe wakeups are blocked in the Codex sandbox

Investigation notes for a suspected upstream or environment issue. This is
intended to be shareable on a Python forum.

## Summary

Inside the Codex sandbox, Python async code that relies on cross-thread event
loop wakeups can hang. The symptom in this repository is that
`test_backup_definitions_resource_is_readable` and any test that exercises
`asyncio.to_thread` under the anyio asyncio backend can hang.

The cause is the sandbox, not the repository code. The sandbox blocks the
`socketpair` write that asyncio uses to wake the event loop from another
thread. asyncio swallows that failure at debug level, so the loop queues the
wakeup callback but never actually wakes until some other event, such as a
timer, fires.

## Environment

| Item | Value |
| :--- | :--- |
| Host | Codex sandbox, Linux x86_64 |
| Python (venv) | 3.12.3 |
| Python (system) | 3.14.4 |
| pytest | 9.2.0 |
| anyio | 4.16.0 |

## Root cause evidence

With `asyncio.run(main(), debug=True)`, the failure is logged:

```text
DEBUG:asyncio:Fail to write a null byte into the self-pipe socket
PermissionError: [Errno 1] Operation not permitted
```

The relevant standard library path is `asyncio/selector_events.py`,
`BaseSelectorEventLoop._write_to_self()`, which calls `csock.send(b"\0")` and
swallows the `OSError` unless debug mode is enabled. The event loop's selector
never sees the wakeup, so a callback queued by `call_soon_threadsafe` from
another thread does not run until a timer or other event wakes the loop.

## Minimal reproduction

This hangs inside the sandbox and completes outside it:

```python
import asyncio
import threading


def cb(loop: asyncio.AbstractEventLoop) -> None:
    print("thread:call_soon_threadsafe", flush=True)
    loop.call_soon_threadsafe(lambda: (print("loop:callback", flush=True), loop.stop()))


loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
threading.Timer(0.5, cb, args=(loop,)).start()
loop.run_forever()
print("done", flush=True)
loop.close()
```

Expected output:

```text
thread:call_soon_threadsafe
loop:callback
done
```

Actual output inside the sandbox:

```text
thread:call_soon_threadsafe
```

The process then hangs until it is killed or times out.

The shutdown path used by `asyncio.run` hangs for the same reason:

```python
import asyncio
import threading


async def main() -> None:
    loop = asyncio.get_running_loop()
    await asyncio.to_thread(lambda: None)
    fut = loop.create_future()

    def shutdown_and_notify() -> None:
        loop._default_executor.shutdown(wait=True)
        loop.call_soon_threadsafe(fut.set_result, None)

    threading.Thread(target=shutdown_and_notify).start()
    print("result:", await asyncio.wait_for(fut, 2))


asyncio.run(main(), debug=True)
print("OK")
```

On Python 3.12.3 in the sandbox, the future does not resolve within the
two-second timeout. The same script completes successfully on Python 3.14.4 in
the same sandbox, and on Python 3.12.3 outside the sandbox.

## Version matrix

| Python | Location | Result |
| :--- | :--- | :--- |
| 3.12.3 | sandbox | hangs |
| 3.14.4 | sandbox | passes |
| 3.12.3 | outside sandbox | passes |

## Impact on this repository

`test_backup_definitions_resource_is_readable` reads the
`dar://backup-definitions` resource, which offloads a filesystem scan through
`asyncio.to_thread`. The loop wakeup used to deliver the worker result is
blocked, so the test can hang. The `list_archives` and
`list_backup_definitions` tools use the same offload pattern.

This is not a defect in `dar-backup-mcp`. The same pattern is standard and
works outside the sandbox and on newer Python versions.

## Workarounds and next steps

- Run the test suite outside the sandbox, for example in the project CI job,
  where the socketpair wakeup is not blocked.
- Use Python 3.14 in the sandbox, where the reproduction passes.
- Treat this as a Codex sandbox limitation and report it upstream; the open
  issue tracking the same behaviour is
  [openai/codex#15053](https://github.com/openai/codex/issues/15053).

The repository code does not need to change for this. Changing the application
to avoid `asyncio.to_thread` would work around the sandbox but would diverge
from the documented offload pattern and is not recommended.

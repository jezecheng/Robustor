# B2 execution/dispatcher installation

The registry has exactly two transport pools (`ingest`, `analysis`). Plugins do
not create an image queue or another executor. Install handlers before admitting
their jobs; registration starts no threads and does no database/network I/O.

```python
from app.ingest.dispatcher import register_handler, install_pool_adapters

register_handler("answer_recognize", run_recognition, pool="analysis")
register_handler("answer_verify", run_verification, pool="analysis")
install_pool_adapters(cancel_controller=b3_cancel_controller,
                      retry_controller=guarded_retry_controller)
```

Handler protocol:

```python
def run_recognition(job_id: str, *, run_id: str | None = None,
                    stop_event: threading.Event | None = None) -> None: ...
```

`run_verification` has the same signature. A handler must claim exactly once with
B3 runtime, check the supplied run ID, and use the B1 guarded business service.
`stop_event` means service shutdown, not successful user cancellation. Persistent
`cancel_requested` is read from B3 state at safe checkpoints. The B2 execution
helper is the common B3-hook/heartbeat adapter; it is not another task runtime.

Creation remains `runtime.enqueue(session, job, ...)` in the same guarded business
transaction, **commit**, then `dispatch(job_id)`. Queue deduplication keys include
the actual run ID, so a new committed retry cannot be dropped during old-handler
cleanup. Queued/running IDs in `queue_snapshot()` are actual pool entries/FIFO.
An `analyze` coordinator does not take a worker slot.

`cancel_task` is propagation only: B3 must first persist `request_cancel` for the
target and active children. A worker, not the propagation function, acknowledges
the safe stop. `retry_task` is dispatch only: B3/B1 must create the linked operation
and guarded new run first. Never register these primitives as B3 controllers;
`install_pool_adapters` requires explicit controller callbacks and rejects them.

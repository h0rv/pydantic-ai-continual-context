# pydantic-ai-goals

Keep an objective and a progress note across runs. Harness provides the versioned store and calls your verifier before accepting an answer.

```sh
uv add 'git+https://github.com/h0rv/pydantic-ai-bots.git#subdirectory=pkgs/goals'
```

```python
from pydantic_ai_harness.memory import SqliteMemoryStore
from pydantic_ai_goals import Goals

goals = Goals(SqliteMemoryStore(database="goals.db"), scope="team:42")
goal = await goals.create("Publish the report after review.")
goal = await goals.update_progress(goal, "The draft is ready.")
goal = await goals.pause(goal)

# Save goal.id in your application and load it after a restart.
goal = await goals.resume(await goals.get(goal.id))
capability = await goals.for_run(goal, verify=check_publication)
result = await agent.run("Continue.", capabilities=[capability])
goal = await goals.complete(goal)
```

Supply an async `check_publication(ctx, output)` that checks independent evidence. Return `None` on success or explain what remains. Harness handles retries. A successful run does not close an ongoing goal. Call `complete` only when the whole objective is met. Use `cancel` on an active or paused goal. Both completion and cancellation are final.

Use a Harness `MemoryStore` that supports version checks. The tests exercise `SqliteMemoryStore` and `InMemoryMemoryStore`. Use a transactional backend such as SQLite for concurrent writers. Choose the scope from trusted application state. Keep this store separate from agent memory tools. Only save trusted objectives and progress notes because the agent receives them as instructions.

Each change returns a new snapshot. On `GoalConflict`, reload and reconsider the change. Create a fresh capability for each run. A pause or cancellation invalidates stale writes and verification but does not stop running tools. The host starts and stops runs.

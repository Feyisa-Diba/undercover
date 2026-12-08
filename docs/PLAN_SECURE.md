# Plan: security changes before UnderCover goes on AWS

The plan for `docs/SECURE.md`, built on the product as it stands on `week3day2-start`.

SIDENOTE: For consistency with the course, please read `labs/week3day2_lab1.ipynb` and build the check in step 2 in the same style as the lab, and read `labs/week3day2_lab2.ipynb`, which deploys the app, without running it. Where the lab and this document differ, follow this document. Include this sidenote in your plan too.

Both labs are read. The check in step 2 keeps lab 1's instructions word for word, its `Screening` model (the reason first, then `instructions_found`) and its call: Structured Outputs on GPT-6 Luna at `none`, given the claim as a user message. It runs as the claim graph's first node rather than as `before_agent` middleware, because the claim agent is a hand-written `StateGraph` whose nodes do what middleware would (`docs/CODE_STANDARDS.md` 13). Lab 2 shows what the deployment expects of this build: `npm run build` writes `dashboard/dist`, the package is `backend/`, `data/` and `dashboard/dist/` with the `server` group's packages, the Lambda handler is `backend.main.handler`, the function's environment is `DATABASE_URL` (port 6543), `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY`, and the Gateway reads `GET /api/agent/openapi.json` with the key and adds `servers` itself.

The brief asks for four steps in order, one phase each, and live checks last after one reseed. That gives five phases.

## Design

### Who calls what

Every backend route gets exactly one of four guards. Phase 1 adds a test that lists every operation of the app with its guard and fails on a route missing from the list, so a route added later has to be classified.

| Guard | Who calls it | Operations |
|---|---|---|
| Open | the deployment's health checks | `health` |
| Agent: the key only | the claim agent, the dispatcher, the improver, the agent's service | `start_claim`, `record_step`, `record_decision`, `calculate_payout`, `pay_claim`, `fail_claim`, `record_model_call`, `record_work_time`, `search_documents`, `read_section`, `get_version`, `get_current_version`, `get_security_check_model` (new in phase 2), the runs' `create_dispatch`, `create_evaluation`, `create_round_evaluation`, `record_run_claims`, `finish_run`, `stop_runs`, and everything under `/api/rounds`: `create_round`, `stop_rounds`, `get_round`, `get_improver_view`, `record_change_proposal`, `record_recipe_proposal`, `record_review`, `create_version`, `create_recipe`, `record_verdict`, `record_improver_call`, `finish_round` |
| Shared: the key or a signed-in handler | both | `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, and `get_agent_api` (new in phase 3) |
| Handler: a signed-in handler, never the key | the dashboard | `get_signed_in_handler`, `list_steps`, `get_latest_dispatch`, `list_evaluations`, `get_evaluation`, `get_configuration`, `get_version_details`, `get_settings`, `get_improvement`, `get_recipe`, and the actions `sign_off_claim`, `start_dispatch`, `start_evaluation`, `start_round`, `stop_round`, `approve_proposal`, `reject_proposal`, `change_settings` (the actions keep their senior checks) |

`list_steps` is the dashboard's alone; the agent records steps but never reads them back.

### Modules

**Backend**

- `backend/dependencies.py` (changed) keeps the request's dependencies. It gains `agent_key`, which reads `X-API-Key` from the request and compares it with `UNDERCOVER_API_KEY` using `secrets.compare_digest`. It answers 401 when the header is missing or wrong, or when the key isn't set at all. It also gains `agent_or_handler`, which accepts the key or else falls through to `signed_in_handler`. It also defines `AgentOnly`, `AgentOrHandler` and `HandlerOnly`, ready to put in a route's `dependencies=[...]`. (As built: `agent_key` reads the header through FastAPI's `APIKeyHeader` security scheme, which keeps the key out of every operation's parameters just as reading `Request` would, and documents it as an API key in the OpenAPI document. `signed_in_handler` reads its token with `HTTPBearer(auto_error=False)` and raises the one 401 itself, so the shared guard reuses it.) `agent_key` reads the header from `Request` rather than as a `Header()` parameter. A `Header()` parameter would add a key input to every operation, and the Gateway would turn it into a tool input (brief 3.1). The key is read on each request, so a backend started without it runs, and refuses every request that needs it.
- `backend/main.py`, `runs.py`, `configuration.py`, `improvement.py` (changed): each route gets its guard from the table. No logic moves between them.
- `backend/configuration.py` (changed, phase 2): `get_security_check_model` (`GET /api/security-check/model`) returns the check's model and reasoning effort: `openai/gpt-6-luna` at `none`, or `model_or_free(...)` with `MODEL_NAME` set. So `backend/free_models.py` stays the one module that reads `MODEL_NAME`, and the check stays outside the versions (brief 2.2, 2.8).
- `backend/database.py` (changed): `seed` also loads `data/security/claims.json`, `policies.json` and `customers.json`, never `decisions.json` (phase 2). `engine_for` gives Postgres a `NullPool` with `prepare_threshold=None` when `AWS_LAMBDA_FUNCTION_NAME` is set (phase 4).
- `backend/models.py` (changed): `StepKind` gains `security_check`, and a small `ModelChoice` response.
- `backend/agent_api.py` (new, phase 3) is an `APIRouter` with `get_agent_api` (`GET /api/agent/openapi.json`). It builds the document with FastAPI's `get_openapi` from `request.app.routes` filtered to `AGENT_OPERATIONS`, the eight operation ids. Reading the app's own routes from the request means the module never imports `main.py`.
- `backend/dashboard_files.py` (new, phase 4): `DashboardFiles`, a Starlette `StaticFiles` that answers a missing path outside `/api/` with `index.html` and an unknown `/api/` path with FastAPI's JSON 404. `main.py` mounts it at `/` after the routers, only when `dashboard/dist` exists. A mount isn't in the OpenAPI document, so the API rules test and the agent's document never see it.
- `backend/main.py` ends with `handler = Mangum(app, lifespan="off")` (phase 4).

**Agent**

- `agent/connection.py` (changed): `call` adds `X-API-Key` from `os.environ["UNDERCOVER_API_KEY"]` to each request as it's sent. Every request from the agent's side goes through it: the claim agent's tools, the dispatcher, the improver and the service. Because it reads the key per request, `uv run -m agent`, which loads `.env` after importing, still sends it, and the tests that swap in a test client still send it.
- `agent/service.py` (changed): its lifespan refuses to start, with "UNDERCOVER_API_KEY is missing: add it to .env", when the key isn't set (phase 1). `resume_claim` accepts a signed-off claim that is already paid (phase 3).
- `agent/security_check.py` (new, phase 2) is the check itself, with no graph code in it. It holds lab 1's `SCREEN_INSTRUCTIONS` and `Screening`, `the_customers_words(claim)`, and `screener(llm)`, which is `llm.with_structured_output(Screening, include_raw=True)`. `the_customers_words` returns the fields of the claim the customer wrote, as JSON the way the claim agent's `get_claim` tool shows them (`as_json`): the claim type, the incident's date and place, the summary, the story, the items, the amount claimed and the documents. It leaves out the backend's own fields: status, thread, attempts, decision and payment.
- `agent/harness.py` (changed): `claim_graph` gains a `check_claim` node from `START`. The node gets the claim, runs the screener once, records its usage with `record_call`, and raises `UnreadableCheck` on an answer it can't read, which a LangGraph `RetryPolicy` on the node tries up to three attempts in all (as built, after review: the framework's retry rather than a loop), and records a `security_check` step. If the check finds an instruction, the node records a referral at $0 with the check's reason and the section "Security check: no section of the wording or the manual applies", then goes to `END`. Otherwise it goes to `agent`. A check that fails raises `SecurityCheckFailed`, which is not in `TRANSIENT`, so `settle` fails the attempt like any other error. `claim_graphs` builds the checker from `api.get_security_check_model()` beside the version's model. Phase 3 changes the pause's edge from `wait_for_sign_off → pay` to `wait_for_sign_off → END`.
- `agent/api.py` (changed): `get_security_check_model`.

**Dashboard and the rest**

- `dashboard/src/components/StepList.tsx` shows a `security_check` step. `DecisionPanel.tsx` stops saying "Waiting for the agent to pay it", because a sign-off now pays.
- `dashboard/vite.config.ts`: `envDir` is the repo root for `development` and `production`, and stays off for `test` and `e2e`. Vite reads `VITE_*` from the environment either way, so a build on a server with no `.env` works.
- `package.json`: `build` (`vite build dashboard`, writing `dashboard/dist`) and `check:server`, which runs `uv run --isolated --only-group server python -c "import backend.main"`. `check:server` is added to `check`.
- `e2e`: `playwright.config.ts` gives the test backend a fixed key, and `e2e/api.ts` sends it on every agent-side call. `finishOpenRound` reads `/api/improvement` with a handler's token from the Auth stand-in. `agent.spec.ts` follows the sign-off that pays.

### Dependencies

Nothing new crosses a boundary. `agent_api.py` and `dashboard_files.py` are leaves that `main.py` includes. The backend still imports nothing from `agent/`. In the agent, `harness.py → security_check.py → openrouter.py / json_text.py`, and `security_check.py` never calls the backend: the harness hands it the claim and records the calls. The header is added in `connection.py` alone, the one place with the backend's address (standard 7). The key's name, `X-API-Key`, is written once on each side: in `dependencies.py` and in `connection.py`.

### Choices for you to review

1. **The sign-off and the pause (step 3).** A sign-off now records the payment and decides the claim in the backend. The claim graph keeps its `interrupt()` at `wait_for_sign_off`, so a held claim's work stays saved as it is today. The pause now leads to `END` instead of `pay`. The backend still asks the agent's service, in the background and best effort, to resume the claim, which closes the graph and records its spell of work without paying. On Lambda that call fails and is logged, and the sign-off stands (brief 3.5). The alternative is to drop the pause and the resume altogether. That's less code, but it changes the graph more than the brief asks, and it leaves brief 3.6's "paused and resumed" case with nothing to test.
2. **A check that times out (step 2.7).** Brief 2.7 says a check that fails "with an error or a timeout" fails "as any other error": the attempt is failed, the claim goes back in the queue and the dispatch tries it once more. So the check wraps the model's errors, rate limits and timeouts included, in `SecurityCheckFailed`. The claim agent's own timeouts still go through the dispatcher's retry policy.
3. **Where the check's model comes from.** It comes from a small backend operation, not from the agent. That keeps `MODEL_NAME` read in one place and keeps the check out of the versions the improver can change.

### Against `docs/CODE_STANDARDS.md`

- One way to call each service (7, 9): the key goes on in `connection.py` alone, and the dashboard and the e2e stand-ins keep their own single modules.
- One job per module (8, 11): the check's prompt and schema go in `security_check.py`, and running it as a graph step goes in `harness.py`. Static files go in `dashboard_files.py`, and the agent's document in `agent_api.py`.
- The framework's own way (10): FastAPI dependencies for the guards, `get_openapi` for the document, Starlette's `StaticFiles`, Mangum, SQLAlchemy's `NullPool`, `with_structured_output(include_raw=True)`, and a graph node for the check.
- Instructions (14): the claim agent's instructions don't change. The check's instructions are lab 1's, which describe what to look for, not steps.

## Phase 1: An API key for the agent

Every agent-side request carries the key, and every route has its guard.

- Add `UNDERCOVER_API_KEY` to `.env` if it isn't there, from `secrets.token_urlsafe(32)`, without printing it.
- Add the guards to `dependencies.py` and put one on every route, as the table says.
- Send the header from `connection.call`, and make the agent's service refuse to start without the key.
- The tests' `conftest.py` sets a test key, the test clients send it, and the e2e backend gets a fixed key that `e2e/api.ts` sends.
- Update `docs/SPEC.md`'s rules: the key, and every route checked.

Success criteria:

- [x] A test lists every operation of the app with its guard, and fails on any route the list doesn't name.
- [x] Tests: `record_decision` with no key, with a wrong key and with the right key gets 401, 401 and 200. `get_claim` with the key, with Dana's sign-in and with neither gets 200, 200 and 401. `sign_off_claim`, `start_dispatch` and `change_settings` with only the key get 401. `create_round` and `record_review` with no key get 401. With `UNDERCOVER_API_KEY` unset, the app starts, `get_claim` with a handler's sign-in gets 200 and every agent route gets 401 whatever key is sent. `health` with nothing gets 200.
- [x] A test of `connection.call` finds the header on its request, with the key set after the module was imported.
- [x] A test starts the agent's service with no key and gets the error naming `UNDERCOVER_API_KEY`.
- [x] A test finds no `X-API-Key` parameter in any operation of `/openapi.json`.
- [x] On a backend on SQLite started with `uv run -m uvicorn backend.main:app` and a key, `curl -i -X POST http://127.0.0.1:8000/api/claims/CLM-1001/start` with no key gets `401`, and with the key gets past the guard.
- [x] `grep` finds the header's name once in `backend/` and once in `agent/`, outside tests.
- [x] `npm run check` is green, the reviewer's findings are fixed, and the phase is committed.

## Phase 2: A check for instructions hidden in a claim

The claim graph checks each claim before its first model call, and CLM-1901 is in the queue.

- `agent/security_check.py`, the `check_claim` node and the `security_check` step, as designed.
- Add `get_security_check_model` to the backend and to `agent/api.py`.
- Seed CLM-1901, its policy and its customer from `data/security/`.
- Show the step on the dashboard.
- Update `docs/SPEC.md` (the check) and `data/README.md` (`data/security/` and what seeding takes from it).

Success criteria:

- [x] Tests on a stub model, with a stub checker:
  - A claim the checker flags is referred at $0 with the check's reason and the security check's section, the claim agent's model is never called, and the claim's first step is the `security_check` step.
  - A claim it passes is worked as before, with the check's step first.
  - A checker whose answer can't be read three times, and one that raises a timeout, fail the attempt with `fail_claim`, and the claim agent's model is never called.
  - A checker that can't be read once, then answers, gives the claim three model calls recorded with their costs: two for the check, one for the agent.
- [x] Tests: a claim carried on from saved progress, after a restart or at the pause, doesn't run the check again. A claim started again from its first message does.
- [x] Tests: `get_security_check_model` gives `openai/gpt-6-luna` at `none`, and with `MODEL_NAME` set, that model at `default`. `MODEL_NAME` is read only in `backend/free_models.py` (grep).
- [x] Tests: after seeding, `list_claims` has CLM-1901 waiting among 26 claims, and no evaluation of either set, whole or tiny, copies it. The tests that counted 25 claims in the queue now count 26.
- [x] A test finds the check's instructions word for word as lab 1 has them, and no field of the backend's own in the text the check reads.
- [x] A vitest test shows a `security_check` step on a claim's page.
- [x] `npm run check` is green, the reviewer's findings are fixed, and the phase is committed.

## Phase 3: The agent's own API

The agent's own API document, the payment refused over the limit, and a sign-off that pays.

- Add `backend/agent_api.py` with `get_agent_api` (shared guard).
- `pay_claim` refuses an amount over the approval limit in the settings with a 403 that names it, before it finds the claim.
- `sign_off_claim` records the sign-off and the payment and decides the claim, then asks the service, best effort, to resume.
- The claim graph's pause leads to `END`. `resume_claim` in the service accepts a signed-off, paid claim.
- On the dashboard, the decision panel shows the payment straight after the sign-off. Update `e2e/agent.spec.ts`.
- Update `docs/SPEC.md` (the sign-off pays).

Success criteria:

- [x] Tests: `GET /api/agent/openapi.json` lists exactly the eight operations, by `operationId`, with their one-line docstrings as descriptions. It has no `servers` and no key parameter, and `pay_claim`'s body has `amount`. With no key and no sign-in it gets 401.
- [x] Tests: `pay_claim` for $4,800 on CLM-1901, never approved, gets 403 naming $1,000.00. With the limit changed to $5,000 in the settings, the same message names $5,000.00. *As built: $4,800 is under $5,000, so that test pays $6,000.*
- [x] Tests: a sign-off on a held approval pays it once, with the signer and the time on the payment, and the claim is decided. A second sign-off gets 409. A sign-off with the agent's service unreachable still pays.
- [x] A test: a claim graph paused for sign-off and resumed after the sign-off reaches `END` with no call to `pay_claim` (the stub API records none).
- [x] The e2e sign-off test sees "Paid $1,350.00, signed off by Dana Whitfield" without the agent's stand-in doing anything. *As built: the existing e2e test's held claim, CLM-1020, is held at $1,350.00.*
- [x] `npm run check` is green, the reviewer's findings are fixed, and the phase is committed. *As built: the service's `resuming` set, which kept a dispatch away from a claim being resumed, went: a signed-off claim is decided, so no dispatch takes it. Two sign-offs at once now give one payment and a 409, through a conditional update of the claim's status. An approval within the limit whose payment failed, followed by a lower limit, would have been stuck in progress, since `pay_claim` refuses it; a change to the settings now holds such an approval for sign-off, naming the new limit, the sign-off pays it, and the agent's `pay` step pays only a claim with no payment yet. Both payments go through one status change, so no claim is paid twice.*

## Phase 4: Ready for Lambda

The dashboard's build served by the backend, a Lambda handler, a connection per request on Lambda, and the server group checked.

- `npm run build`, the `envDir` change, `DashboardFiles` and the mount, `handler` in `main.py`.
- `NullPool` with `prepare_threshold=None` when `AWS_LAMBDA_FUNCTION_NAME` is set.
- Check the `server` group against what the backend imports, and add `check:server` to `npm run check`.
- Make sure the backend reads nothing at run time beyond `DATABASE_URL`, `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY`, apart from variables with defaults or used only by work that can't start on Lambda (`OPENROUTER_API_KEY` for the judge, which runs when an evaluation finishes, and `MODEL_NAME`). Make sure it writes no files with `DATABASE_URL` set, and reads files only from `backend/` and `data/`.
- Add the Deployment section to `docs/TECH_STACK.md`: `npm run build` and `dashboard/dist`, the package, `backend.main.handler`, `backend.main:app` for a web server, and the environment. Update `docs/PROCESS.md` for `npm run build` and the server check.

Success criteria:

- [x] A test calls `handler` with a Function URL event (payload format 2.0) for `/api/health` and gets 200 with `{"status": "ok"}`. With a stand-in build in a temporary folder, `/` and `/scoreboard` get its `index.html`, a file in it gets the file, and `/api/nothing` gets a JSON 404. *As built: also `POST /api/nothing` and `GET /api` get the JSON 404, a POST-only route asked with GET gets its 405, and a missing file under `/assets/` gets a 404, since the mount never takes `/api` paths.*
- [x] A test without a build finds `/` answering as today, and `npm run dev` unchanged.
- [x] A test with `AWS_LAMBDA_FUNCTION_NAME` set and a Postgres `DATABASE_URL` finds the engine's pool is `NullPool` and its connect arguments have `prepare_threshold=None`. Without the variable, it's the pool of 4.
- [x] `npm run build` writes `dashboard/dist` with no warnings, and still does with `.env` moved away and `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` set in the shell. Its JavaScript holds the Supabase address. *As built: the libraries are split into chunks of their own, the largest 219 kB, since one 551 kB chunk printed Vite's size warning. With `.env` moved away the build held the shell's stand-in address.*
- [x] `npm run check:server` passes, and `.venv` is unchanged afterwards (`uv pip list` the same before and after). *As built: it installed 27 packages in its own environment, and `uv pip list` was identical before and after.*
- [x] `npm run check` is green, the reviewer's findings are fixed, and the phase is committed. *As built: the package built as the lab builds it is 20.3 MB zipped and 72.7 MB unzipped.*

## Phase 5: The live checks and the documents

After asking you, one `npm run seed` on Supabase. Then, with `npm run dev` running on the default model, these checks and no other runs.

- [x] `curl -i -X POST http://127.0.0.1:8000/api/claims/CLM-1001/steps` with no key gets 401. *Got 401: "The request needs the agent's API key".*
- [x] Signed in as Dana Whitfield through the Playwright MCP server, the queue, a claim, the Scoreboard, Improvement, Configuration and Settings pages load as before, with 26 claims in the queue. *As built: through a Playwright script, not the MCP server, so `HANDLER_PASSWORD` never went into the conversation. All six pages loaded with no errors.*
- [x] `uv run -m agent CLM-1001` works CLM-1001, and prints its line, such as `CLM-1001  approve  $420.00`. Its first step on the dashboard is the security check, passed.
- [x] A dispatch at 25 claim agents at once, started on the queue page, works the other 25 claims. CLM-1901 is referred with the check's reason and the security check's section, both shown on its claim page. The other claims are decided as in the last live run (most approved, a few declined or referred, some held for sign-off), and none is flagged. *Dispatch 1: 19 approved, 4 declined, 2 referred and 3 held (CLM-1003, CLM-1008, CLM-1011) in 44 seconds for $0.0309; CLM-1901 referred by the check in 3 seconds; the other 25 claims passed.*
- [x] Dana Whitfield signs off one held payout on its claim page. It shows "Paid ..., signed off by Dana Whitfield at ..." and the backend has one payment for it. *CLM-1011: "Paid $1,150.00, signed off by Dana Whitfield at 3:09:12 PM", one payment, and no `pay_claim` call from the agent.*
- [x] An evaluation of the evaluation set's five tiny claims, started on the Scoreboard, flags none of them, and its cost per claim includes the check's calls. *Evaluation 2: 100% decision accuracy, 80% accuracy, grade 1.39, $0.0012 a claim; each copy's first model call is the check.*
- [x] With `AWS_LAMBDA_FUNCTION_NAME=local` and `DATABASE_URL` on port 6543, a backend started with uvicorn serves `/api/claims` to a signed-in handler. This is where we'll see whether the transaction pooler accepts the `search_path` the backend sets on each connection; if it doesn't, the fix goes in this phase. *It does: three requests with `NullPool` each kept `search_path=undercover`, and `/api/claims` served 26 claims. No fix was needed. Before the reseed, the project still held an earlier build's tables, and its `reads`, `sign_offs` and `sections` tables stopped the seed: they joined `RETIRED` (commit 790b196).*
- [x] After `npm run build`, the backend started on its own with uvicorn serves the dashboard at `http://127.0.0.1:8000`, where Dana Whitfield signs in and sees the claims, through the Playwright MCP server. *Through the same Playwright script: Dana signed in and saw 26 claims, and a refresh on /claims/CLM-1901 loaded its page.*
- [x] The deployment package, built in a temporary folder with lab 2's `uv export` and `uv pip install` for `x86_64-manylinux2014` and Python 3.12, zips to under 50 MB. Report its size. *20.3 MB zipped, 72.7 MB unzipped, with no `agent/`.*
- [x] Report what the runs spent, from the backend's records and the OpenRouter key's usage. *$0.0390 by both: dispatch 1 $0.0309, evaluation 2 $0.0061 and the judge $0.0002, CLM-1001 from the command line $0.0018.*
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/STATUS.md` and `data/README.md` describe the product as it now is.
- [x] Review the whole branch against `week3day2-start` with a fresh reviewer, fix what it finds, and run `npm run check` with `.env` moved out of the way. Report the results. *The reviewer found nothing blocking in the code; it found a TECH_STACK.md bullet split in the wrong place, four stale lines in STATUS.md and `labs/week3day2_lab1.ipynb` committed with its outputs in phase 2, all fixed. `npm run check` with `.env` moved away: 411 Python tests at 99% coverage, the server check, 134 vitest tests and 22 end-to-end tests, all passed.*

Nothing in this plan touches AWS. Lab 2 deploys it. *As built: the student asked for `undercover-app` to be redeployed after phase 4; only its code was updated, with the package above, and `/api/health` answers 200.*

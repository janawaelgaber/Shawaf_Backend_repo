# Running the Phase 1 checks

Use an isolated local deployment with fresh application and analytics schemas, demo users and an accessible demo camera. The test uploads a file, creates a saved search, requests clips, changes the test camera stream and rules, then stops its monitor. It leaves the demo rows in that database. Keep it away from shared cameras and production storage.

## Live inference

The worker uses the verified events package and weights already in the backend. The streaming adapter follows the desktop Testing implementation. It keeps the latest two seconds of samples in memory per camera, scores every half second when frames are available, and avoids counting overlapping fire samples twice. The action model and the fire detector run in parallel. Rules apply camera thresholds, consecutive observations, minimum durations and cooldowns. Confirmed fire takes priority. A reconnect or blank input breaks confirmation. PostgreSQL retains the outbox record across worker restarts.

Supply the usual model dependencies and weights described in [deployment](../../deployment/README.md#real-model-mode). Set `PACKAGE_MODE=real` on the inference API, processing workers and live worker. The default lightweight setup cannot exercise the real acceptance flow. A local fixture path can be supplied **to the live worker process** through `SHAWAF_LIVE_FIXTURE`. Use an absolute path inside that process. For a container, mount your test clip read-only at `/app/deployment/fixtures/sample.mp4` on `inference-live` alone or supply the override and a corresponding mount. The upload test uses a separate host-side file.

Choose a short positive video with at least two seconds of moving footage and enough consecutive high-scoring windows for the selected rule. Confirm the model detects the chosen event on replay. The default upload sample is not guaranteed to trigger a live alert. Do not enable another live worker with the same ID. With RTSP the reader drops superseded windows and ignores stale inference. The local file mode replays in timestamp order.

## Jana's one-run scenario

Start PostgreSQL, Redis, private object storage, NestJS, FastAPI, the pipeline worker, the clip and callback consumers and the standalone live worker. Use a reachable public object-storage endpoint. The demo accounts must be able to see the selected camera. In a clean shell with the local demo password available as `E2E_PASSWORD`, run from `apps/backend` with Node 24 and the backend dependencies installed.

```powershell
$env:SHAWAF_E2E = 'disposable'
$env:E2E_CAMERA_ID = '00000000-0000-4000-8000-0000000000c1'
$env:E2E_LABEL = 'fight'
npm run test:e2e:phase1
```

The opt-in [test](../../apps/backend/test/phase1-one-run.spec.ts) uses localhost only. `E2E_BASE_URL` defaults to `http://127.0.0.1:4000/api/v1/`. The optional `E2E_UPLOAD` selects the upload file. `E2E_WAIT_MS` and `E2E_OBSERVE_MS` control test polling and replay observation only. Choose an observation interval long enough for another replay and shorter than the rule's cooldown. Inspect live worker logs to verify a suppressed duplicate. A successful run ends with the readiness flag, number of moments and alert count.

The local acceptance run used the same live, indexing, search, callback and storage code as the services. To fit one GPU, the operator retired the indexing process after playback and then started the live worker. A simultaneous load test requires separate resource planning.

## Build the handoff

From the repository root, use the AI development dependencies and install the UI into a scratch folder. Choose a new output name outside this checkout. The builder validates the full public source, trims the active spec, checks example bodies, and verifies the archive. Pass `--nest-log PATH` to compare against the Nest startup route list. The development-only sample and internal callbacks stay out of the client.

```powershell
npm install --prefix ../swagger-tools --ignore-scripts --no-audit swagger-ui-dist@5.36.0
python scripts/build_frontend_swagger.py --ui ../swagger-tools/node_modules/swagger-ui-dist --out ../SHAWAF-Frontend-Swagger
```

Send only the generated ZIP to the frontend team. The HTML template in the repository loads assets assembled during export. The [integration guide](../frontend/README.md) describes how to use it.

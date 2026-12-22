# SHAWAF | Frontend integration

Use **public-api.phase1.yaml** or **public-api.phase1.json** for client generation, Postman and Swagger imports. They describe the same 28 public operations in the local integration build. The ZIP also includes a route table in **ROUTES.md** and a copy of the full 85-operation public contract in **reference/public-api.full.yaml**. The 57 operations outside Phase 1 are reference only. Keep browser requests on the public NestJS API.

## Start here

1. Extract the entire ZIP. Open **index.html** to browse the documentation offline. Keep the assets folder next to it.
2. To run requests, start your development backend and set `FRONTEND_ORIGIN=http://localhost:8081` in its deployment environment. Restart the backend with the new setting. For your own app, use its exact origin instead. Use a single scheme, hostname and port without a path or trailing slash.
3. From the extracted folder, run the following command. Open [localhost:8081](http://localhost:8081) and choose the server that matches your backend. The server below only serves the documentation.

```shell
python -m http.server 8081 --bind 127.0.0.1
```

| Target | Base URL |
|---|---|
| Local NestJS | http://localhost:4000/api/v1 |
| Local Nginx | http://localhost/api/v1 |

Try **GET /health/live**, then **GET /health/ready**. Check database and storage separately. A healthy API alone does not guarantee that video workers or models are available. Use an isolated development stack for writes.

## Authentication

1. Call **POST /auth/login** with your development email and password. Read `data.access_token`, `data.role` and `data.organization.id`. In Swagger, paste only the token in the **bearerAuth** field under **Authorize**.
2. For authenticated requests, send `Authorization: Bearer <access_token>`. Use `credentials: "include"` for browser sessions, including login. Use the same hostname throughout. Mixing localhost and 127.0.0.1 can break cookies.
3. **POST /auth/refresh** rotates the HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`. Let the browser handle the cookie. Coordinate concurrent refresh attempts and replace the token in memory. In Swagger, update Authorize after refreshing.
4. **GET /auth/me** restores the account details. **POST /auth/logout** clears the cookie and returns 204. Discard local authorization and skip JSON parsing on 204. A rejected invitation token can also return 401. Do not retry invitation acceptance through token refresh.

| Action | org_admin | investigator |
|---|---|---|
| Manage invitations, sites, cameras, rules and monitoring | Yes | No |
| Upload and seal video | Yes | No |
| List accessible cameras, check video status, search, read alerts | Yes | Yes |
| Request signed video playback and clips | No | Yes |

An investigator needs access to the relevant camera. Use IDs returned by the API. Refresh the list after a permission change. The demo invitation notifier has no mail transport. A successful invite response confirms storage only. Use an existing authorized development account until mail delivery is connected.

## Upload and search

- As an administrator, create a site and then a camera, or pick an existing camera in **GET /cameras**. A newly created camera may be invisible to the investigator until access is granted.
- **POST /uploads** takes a single multipart request including the file. Use the browser's FormData boundary. Keep both returned IDs.
- **PUT /uploads/{uploadId}/seal** takes `{}` and `Idempotency-Key` set to the upload ID. Reuse that value on retry. Poll **GET /videos/{videoId}/status** while the state is `pending_dispatch`, `queued` or `running`. Stop on `ready` or `failed`.
- Use **POST /search** after processing. Include `identity_reference: null`. Choose accessible video and camera IDs. Use `data.results` in rank order. An empty array is a valid no-match state. Save the top-level `data.search_id`. Reopen with **GET /search/{searchId}** or list history with **GET /search**.

```js
// Pass the current session token. Avoid logging credentials and signed URLs.
const base = "http://localhost:4000/api/v1";
async function api(path, token, method = "GET", body, extra = {}) {
  const multipart = body instanceof FormData;
  const response = await fetch(base + path, {
    method, credentials: "include",
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(body !== undefined && !multipart ? { "Content-Type": "application/json" } : {}),
      ...extra
    },
    body: multipart ? body : JSON.stringify(body)
  });
  const status = response.status;
  const payload = status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const message = payload?.error?.message ?? payload?.message ?? response.statusText;
    throw Object.assign(new Error(String(message)), {
      status, code: payload?.error?.code, requestId: payload?.error?.request_id
    });
  }
  return { status, data: payload?.data };
}

async function upload(file, cameraId, adminToken) {
  const form = new FormData();
  form.set("camera_id", cameraId);
  form.set("filename", file.name);
  form.set("content_type", file.type || "video/mp4");
  form.set("expected_size_bytes", String(file.size));
  form.set("file", file);
  const { data } = await api("/uploads", adminToken, "POST", form);
  return api("/uploads/" + data.upload_id + "/seal", adminToken, "PUT", {},
             { "Idempotency-Key": data.upload_id });
}

function search(videoId, investigatorToken) {
  return api("/search", investigatorToken, "POST", {
    query_text: "a person running", video_ids: [videoId], identity_reference: null, limit: 10
  });
}
```

## Playback

- **POST /search-results/{resultId}/clip** takes `{}`. A 202 response contains `data.clip_job_id` and `data.state = "queued"`. Keep the result ID for subsequent calls. Repeat the same POST while the user is waiting. Stop on 200 or an error. Cancel polling when leaving the screen.
- On 200, play `data.url` before `data.expires_at`. For the full video, use **GET /videos/{videoId}/playback-url**. Use the URL as issued. Avoid rewriting its hostname or attaching the API bearer token. Ensure the storage host in the signed URL is reachable from the browser.
- Display match timestamps in milliseconds. The server has already padded the playback range. The clip starts at the beginning of its own media timeline.

## Live alerts

1. Set the stream with **PUT /cameras/{cameraId}/stream**. The tested mode is `rtsp_pull`. A null URL selects a server-side test fixture. A real RTSP URL must be reachable from the worker. Use a dedicated test camera.
2. **PUT /cameras/{cameraId}/detection-rules** replaces the rules. Use the example in Swagger as a starting point. Scores are fractions, duration is in milliseconds and cooldown is in seconds.
3. Call **POST /cameras/{cameraId}/monitoring/start**. The `monitoring` field shows configuration. It does not confirm that frames are arriving.
4. Refresh **GET /alerts** and deduplicate `data.items` by `alert_id`. Display `opened_at` in local time. Phase 1 starts alerts in `new`. Stop the camera with **POST /cameras/{cameraId}/monitoring/stop** when testing is complete.

| API label | Display |
|---|---|
| fight | Fight |
| fall | Fall |
| running | Running |
| fire | Fire |

The shared enum reserves `crowd_formation`. Keep that option disabled for this build. Treat alerts as candidate incidents for review. Test recordings exposed a missed fire and an extra fight alert on fire footage.

## Error handling

Read HTTP status first. Application errors can contain `error.code`, `error.message`, `error.request_id` and `error.details`. The latter two can be null. Nest validation and permission errors may instead contain `statusCode`, `message` (a string or array) and `error` (a string). Retain a fallback for non-JSON proxy errors. Avoid exposing private request bodies in diagnostics.

Use 400 for input feedback, 401 for authentication or invalid invitations, 403 for insufficient permission and 404 for missing or inaccessible resources. For 409, refresh the relevant state before retrying. Show a retry option for rate limits and temporary service errors. Preserve the same seal key across retries. An HTTP error should never be rendered as an empty successful search.

The runnable export describes observed Phase 1 behavior, including cookie authentication and the two error formats. The full reference is the unchanged source document. No internal callback routes, signing keys, model files, credentials or media are needed in a browser client.

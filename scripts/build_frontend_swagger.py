"""Export a self-contained browser handoff from the repository's public OpenAPI file."""
import argparse
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import re
import zipfile

import yaml
from openapi_spec_validator import validate
from openapi_schema_validator import OAS30Validator

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs/frontend"
SOURCE = ROOT / "contracts/public-api.v1.yaml"
METHODS = {"get", "post", "put", "delete", "patch", "options", "head"}
ACCESS = {
    "Public": "healthLive healthReady login acceptInvitation",
    "Refresh cookie": "refreshToken logout",
    "org_admin": ("createInvitation listInvitations revokeInvitation resendInvitation createSite "
                  "createCamera putCameraStream updateDetectionRules startMonitoring stopMonitoring "
                  "createUpload sealUpload"),
    "investigator": "getPlaybackUrl requestClip",
    "Either role": "getMe listCameras getCamera getVideoStatus runSearch listSearchHistory getSearch listAlerts",
}
ROLE = {item: access for access, names in ACCESS.items() for item in names.split()}
NOTES = {
    "healthLive": "Check whether the public service is responding.",
    "healthReady": "Check database and storage readiness before starting a demo.",
    "login": "Start a session and set the refresh cookie",
    "refreshToken": "Rotate the session cookie and obtain a new access token",
    "logout": "Clear the refresh cookie and discard the local access token",
    "getMe": "Read the current user, organization and role",
    "acceptInvitation": "Redeem a single-use token and sign in",
    "createInvitation": "Invite an organization member",
    "listInvitations": "List invitations in your organization",
    "revokeInvitation": "Revoke a pending invitation",
    "resendInvitation": "Replace the pending invitation token",
    "createSite": "Create a site for cameras",
    "createCamera": "Register a camera at a site",
    "listCameras": "List cameras visible to this account",
    "getCamera": "Read one accessible camera",
    "putCameraStream": "Configure an RTSP source",
    "updateDetectionRules": "Replace the camera's detection rules",
    "startMonitoring": "Enable monitoring with the saved configuration",
    "stopMonitoring": "Stop monitoring the camera",
    "createUpload": "Upload the video file and metadata together",
    "sealUpload": "Seal a completed upload and request indexing",
    "getVideoStatus": "Read processing state and media metadata",
    "getPlaybackUrl": "Request a temporary URL for a ready video",
    "runSearch": "Search authorized footage in natural language",
    "listSearchHistory": "List saved searches",
    "getSearch": "Reopen a search with its ranked results",
    "requestClip": "Queue or retrieve the saved moment",
    "listAlerts": "List stored alerts for accessible cameras",
}
TAGS = {
    "health": "Service availability and dependencies",
    "auth": "Sessions and invitation acceptance",
    "organizations": "Manage invitations with the organization ID from login",
    "cameras": "Sites, access, streams, detection rules and monitoring",
    "videos": "File upload, indexing status and playback",
    "search": "Queries, ranked moments and saved searches",
    "clips": "Signed playback for one search result",
    "alerts": "Read new incident alerts within the camera scope",
}
EXTRA = {
    "login": "Use credentials from your local environment. Paste only data.access_token into Authorize.",
    "acceptInvitation": "The demo notifier is a no-op. An invalid or reused token returns 401 in this build.",
    "logout": "Uses the HttpOnly refresh cookie. A successful response has no body.",
    "refreshToken": "Use credentials include in the browser. Send a single refresh request at a time.",
    "putCameraStream": "Use rtsp_pull. A null URL selects the development fixture. Avoid sending credentials to the UI.",
    "updateDetectionRules": "Use fight, fall, running and fire in the demo. The example replaces all rules.",
    "startMonitoring": "Monitoring on means enabled. Check alerts separately for confirmed incidents.",
    "createUpload": "Use FormData. Let the browser generate the multipart boundary. Size is in bytes.",
    "sealUpload": "Send the upload ID as Idempotency-Key and reuse it when retrying the same seal.",
    "runSearch": "Include identity_reference as null. Only send IDs visible to this session. Render rank and playback times.",
    "requestClip": "Send {}. On 202 repeat the same POST until 200. Consume data.url before data.expires_at.",
    "listAlerts": "Refresh the list and deduplicate by alert_id. The API label for a run is running.",
}
EXAMPLES = {
    "login": {"email": "member@example.org", "password": "<your local password>"},
    "acceptInvitation": {"token": "<invitation token>", "full_name": "Demo Member", "password": "<new password>"},
    "createInvitation": {"email": "member@example.org", "role": "investigator"},
    "createSite": {"name": "North entrance"},
    "createCamera": {"site_id": "11111111-1111-4111-8111-111111111111", "display_name": "Entrance 01"},
    "putCameraStream": {"mode": "rtsp_pull", "rtsp_url": None},
    "updateDetectionRules": {"rules": [
        dict(label=k, min_score=s, min_duration_ms=m, cooldown_s=c)
        for k, s, m, c in (("fight", .70, 1000, 60), ("fall", .65, 500, 60),
                           ("running", .70, 1000, 30), ("fire", .60, 1000, 300))
    ]},
    "runSearch": {"query_text": "a person running", "identity_reference": None, "limit": 10},
    "sealUpload": {},
    "requestClip": {},
}


def operations(doc):
    for path, group in doc["paths"].items():
        for method, op in group.items():
            if method in METHODS:
                yield path, method, op


def trim_components(doc):
    source = doc["components"]
    kept = {"securitySchemes": source["securitySchemes"]}

    def visit(obj):
        if isinstance(obj, list):
            for item in obj:
                visit(item)
        elif isinstance(obj, dict):
            if "$ref" in obj:
                root, section, group, key = obj["$ref"].split("/")
                assert (root, section) == ("#", "components")
                selected = kept.setdefault(group, {})
                if key not in selected:
                    selected[key] = source[group][key]
                    visit(selected[key])
            for child in obj.values():
                visit(child)
    visit(doc["paths"])
    doc["components"] = kept


def frontend(source):
    doc = deepcopy(source)
    doc["info"] = {
        "title": "SHAWAF / Frontend API", "version": source["info"]["version"],
        "description": (
            "Public Phase 1 operations on NestJS. Start with **POST /auth/login**, then use **Authorize** "
            "with the access token alone. The browser manages the refresh cookie. "
            "Use the same hostname for the UI and the API. All example IDs are placeholders. "
            "Open README.md for the upload, search, playback and alert flows."
        ),
    }
    doc["servers"] = [
        {"url": "http://localhost:4000/api/v1", "description": "Local NestJS"},
        {"url": "http://localhost/api/v1", "description": "Local Nginx proxy"},
    ]
    doc["tags"] = [{"name": name, "description": msg} for name, msg in TAGS.items()]
    for path, method, op in list(operations(doc)):
        if op.get("x-phase") != 1:
            del doc["paths"][path][method]
    doc["paths"] = {p: grp for p, grp in doc["paths"].items() if METHODS.intersection(grp)}
    components = doc["components"]
    components["securitySchemes"]["refreshCookie"] = {
        "type": "apiKey", "in": "cookie", "name": "refresh_token",
        "description": "HttpOnly cookie set by the backend. Use the browser session.",
    }
    schemas = components["schemas"]
    shawaf = schemas.pop("ErrorResponse")
    fields = shawaf["properties"]["error"]["properties"]
    fields["details"]["nullable"] = fields["request_id"]["nullable"] = True
    schemas["AppError"] = shawaf
    schemas["NestError"] = {
        "type": "object", "required": ["message", "statusCode"],
        "properties": {"message": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                       "error": {"type": "string"}, "statusCode": {"type": "integer"}},
    }
    schemas["ErrorResponse"] = {"oneOf": [
        {"$ref": "#/components/schemas/AppError"}, {"$ref": "#/components/schemas/NestError"}]}
    schemas["LiveEventLabelName"]["description"] = (
        "Supported in this detector build: fight, fall, running, fire. crowd_formation is reserved.")
    assert {o["operationId"] for _, _, o in operations(doc)} == set(ROLE) == set(NOTES)
    for path, method, op in operations(doc):
        key = op["operationId"]
        op["summary"] = NOTES[key].rstrip(".")
        op["description"] = "\n\n".join(filter(None, [
            "**Access**  " + ROLE[key], EXTRA.get(key), op.get("description")]))
        if key in ("logout", "refreshToken"):
            op["security"] = [{"refreshCookie": []}]
        if key in ("acceptInvitation", "login"):
            op["responses"].setdefault("401", {"$ref": "#/components/responses/Error"})
            op["responses"].setdefault("400", {"$ref": "#/components/responses/Error"})
        if ROLE[key] not in ("Public", "Refresh cookie"):
            op["responses"].setdefault("401", {"$ref": "#/components/responses/Error"})
        if ROLE[key] in ("org_admin", "investigator"):
            op["responses"].setdefault("403", {"$ref": "#/components/responses/Error"})
        if key in EXAMPLES:
            op["requestBody"]["content"]["application/json"]["example"] = EXAMPLES[key]
    trim_components(doc)
    for path, method, op in operations(doc):
        if op["operationId"] in EXAMPLES:
            obj = op["requestBody"]["content"]["application/json"]
            OAS30Validator({**obj["schema"], "components": doc["components"]}).validate(obj["example"])
    validate(doc)
    return doc


def check_routes(log, doc):
    raw = Path(log).read_text(encoding="utf8")
    registered = {(re.sub(r":(\w+)", r"{\1}", p), m.lower())
                  for p, m in re.findall(r"Mapped \{/api/v1([^,]+), ([A-Z]+)\}", raw)}
    registered.discard(("/fixtures/sample.mp4", "get"))
    exported = {(p, m) for p, m, _ in operations(doc)}
    if registered != exported:
        raise ValueError(f"Nest route difference: {registered ^ exported}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ui", required=True, type=Path, help="Installed swagger-ui-dist folder")
    parser.add_argument("--out", required=True, type=Path, help="New directory outside the repository")
    parser.add_argument("--nest-log", type=Path, help="Optional Nest startup log to verify route coverage")
    args = parser.parse_args()
    source = yaml.safe_load(SOURCE.read_text(encoding="utf8"))
    validate(source)
    doc = frontend(source)
    if args.nest_log:
        check_routes(args.nest_log, doc)
    output = args.out.resolve()
    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists() or output.is_relative_to(ROOT):
        raise SystemExit("Choose a new external output name without an existing archive")
    packed = json.dumps(doc, ensure_ascii=False, indent=2)
    assets = {file: (args.ui / file).read_bytes() for file in (
        "swagger-ui.css", "swagger-ui-bundle.js", "LICENSE", "NOTICE", "swagger-ui-bundle.js.LICENSE.txt")}
    entries = list(operations(doc))
    paths = ["# Public routes", "", "Prefix every path with `/api/v1`.", "",
             "| Method | Path | Access | Action |", "|---|---|---|---|"]
    for path, method, op in entries:
        paths.append(f"| {method.upper()} | `{path}` | {ROLE[op['operationId']]} | {op['summary']} |")
    contents = {
        "index.html": (DOCS / "index.html").read_bytes(),
        "README.md": (DOCS / "README.md").read_bytes(),
        "ROUTES.md": ("\n".join(paths)+"\n").encode(),
        "public-api.phase1.json": (packed+"\n").encode(),
        "public-api.phase1.yaml": yaml.safe_dump(doc, sort_keys=False, allow_unicode=True).encode(),
        "reference/public-api.full.yaml": SOURCE.read_bytes(),
        "assets/spec.js": ("window.SHAWAF_SPEC = "+packed+";\n").encode(),
        **{"assets/"+name: data for name, data in assets.items()},
    }
    for name, data in contents.items():
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as target:
        for name in contents:
            target.write(output / name, name)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert yaml.safe_load(z.read("public-api.phase1.yaml")) == json.loads(z.read("public-api.phase1.json")) == doc
        assert all(z.read(n) == data for n, data in contents.items())
    print(f"{len(entries)} active operations, {len(list(operations(source)))} total reference operations")
    print(archive, hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()

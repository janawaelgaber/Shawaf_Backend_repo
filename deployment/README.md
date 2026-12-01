# deployment

Omar, SCRUM-16, owns this stack.

```bash
docker compose -f deployment/docker-compose.yml up -d
```

| Service | What the tickets name |
|---|---|
| PostgreSQL `shawaf` | Schema `app` for `shawaf_app`. Schema `analytics` for `shawaf_ai`. |
| Redis | Queues `pipeline.gpu`, `pipeline.cpu`, `media.clips`, `callbacks`. |
| MinIO (`pgsty/silo` image) | Bucket `shawaf-media` on port 9000. Console on 9001. |
| `minio-init` | Runs once, creates the bucket, then exits. This is normal. |

`shawaf_local` is only the local superuser that creates the two application users. Application code does not use it. RabbitMQ is not part of this stack. NestJS and FastAPI run on the host, not in this file.

## Env file

`deployment/.env.example` holds the local values. Copy it where it is needed:

```bash
cp deployment/.env.example apps/backend/.env          # Windows: copy deployment\.env.example apps\backend\.env
```

Never commit a real `.env`. The `.gitignore` rule `!.env.example` keeps the example file tracked.

## Check it

```bash
docker compose -f deployment/docker-compose.yml up -d
docker compose -f deployment/docker-compose.yml ps
docker compose -f deployment/docker-compose.yml logs minio-init
docker compose -f deployment/docker-compose.yml exec postgres psql -U shawaf_local -d shawaf -c "\dn"
```

Expected: `postgres`, `redis`, `minio` running, `Bucket created successfully local/shawaf-media` in the `minio-init` log, and schemas `app` and `analytics` listed.

Reset everything, including data:

```bash
docker compose -f deployment/docker-compose.yml down -v
```

## Common problem

`Bind for 0.0.0.0:5432 failed: port is already allocated` means another PostgreSQL is running on the host or in another container. Stop it, or on Windows run `Stop-Service postgresql-x64-<version>` in an Administrator PowerShell. Find the owner with `netstat -ano | findstr :5432`.

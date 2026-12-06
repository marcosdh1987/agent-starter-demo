# Open WebUI with Docker Compose

This setup runs the API and Open WebUI together so the agent can be used from a browser.

## Services

- API: `http://localhost:8008`
- API docs: `http://localhost:8008/docs`
- Open WebUI: `http://localhost:3001`

Open WebUI is configured with:

- `OPENAI_API_BASE_URL=http://api:8008/v1`
- `OPENAI_API_KEY=sk-placeholder`

The API exposes OpenAI-compatible routes used by Open WebUI:

- `GET /v1/models`
- `POST /v1/chat/completions`

## Requirements

1. Docker Desktop running.
2. A valid `OPENAI_API_KEY` in `.env` (used by the API container).

## Usage

Start the stack:

```bash
make dc-up
```

Stop the stack:

```bash
make dc-down
```

Rebuild only API service (after dependency changes):

```bash
make dc-rebuild
```

Follow API logs:

```bash
make dc-logs
```

Reset stack and remove volumes:

```bash
make dc-reset
```

## First Open WebUI login

`WEBUI_AUTH=False` is enabled for development speed. If Open WebUI asks for account setup on first launch, create a local admin account once and continue.

## Troubleshooting

- If Open WebUI cannot list models, check API logs with `make dc-logs`.
- If API starts but model calls fail, verify `OPENAI_API_KEY` in `.env`.
- If ports are busy, change host ports in `docker-compose.yml`.

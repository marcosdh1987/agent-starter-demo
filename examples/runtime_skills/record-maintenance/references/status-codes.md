# Status codes

| Status | Meaning | Allowed from |
|---|---|---|
| `open` | Work is in progress. | `closed`, `archived` |
| `closed` | Work is finished. | `open` |
| `archived` | Kept for reference; read-only by convention. | `open`, `closed` |

A record cannot move to the status it already has.

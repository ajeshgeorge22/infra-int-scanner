# Chat platform architecture notes (synthetic)

The gateway accepts chat requests and streams tokens back to the browser.

- `chat-gateway` calls `inference-engine` for every completion.
- `chat-gateway` reads from `vector-store` when a chat has attached documents.

```mermaid
flowchart LR
  browser --> chat-gateway
  chat-gateway --> inference-engine
  chat-gateway --> vector-store
```

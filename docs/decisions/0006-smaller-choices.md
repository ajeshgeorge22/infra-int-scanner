# 6. Ports, TypeScript version and license

**Status:** accepted, 2026-12-27

- **Ports.** Defaults avoid common ones such as 3000, 5432, 8000 and 9090, because other local projects often use them.
- **TypeScript 6.0.** `typescript-eslint` did not support TypeScript 7 when the project started.
- **Apache-2.0.** A permissive license that also grants patent rights, and is common for infrastructure software.
- **No Redis.** See [decision 1](0001-postgresql-as-queue.md).

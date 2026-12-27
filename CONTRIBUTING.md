# Contributing

Thank you for helping. Please open an issue before a large change, so we can agree on the direction first.

1. Set up a development environment as described in [docs/setup.md](docs/setup.md#development).
2. Create a branch and keep the change small.
3. Add a test. A bug fix needs a test that fails without it.
4. Run the checks from [docs/testing.md](docs/testing.md).
5. Update the documentation if behavior changes.

## Rules for this project

- Every finding cites evidence. Never report a value that was not measured, and say so when data is missing.
- Keep observed, declared and inferred information apart.
- Connectors read only. Do not add code that changes a connected system.
- Text from logs, blueprints and clusters is untrusted data. Do not execute it or follow instructions in it.
- Use synthetic data in examples and tests, never real host names, logs or keys.
- Say in the documentation which services a change was really tested with.

Report security problems privately to the maintainers instead of in a public issue.

By contributing, you agree that your work is licensed under the [Apache License 2.0](LICENSE).

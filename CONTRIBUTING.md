# Contributing

Clone this repository and open a pull request from a short-lived branch. Run
the local checks before submitting changes.

```bash
mise trust
mise run check
```

The check runs the test suite, validates the docs, and builds and exercises the
distributions. The [test guide](tests/README.md) describes the coverage.
The CLI supports Python 3.9 and newer. Use `uv build` to build a local wheel and
source distribution.

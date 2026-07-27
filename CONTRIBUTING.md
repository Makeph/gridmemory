# Contributing

GridMemory favors small, inspectable primitives over hidden automation.

Before opening a pull request:

1. Add or update a test for every behavior change.
2. Run `python -m unittest discover -s tests -v`.
3. Preserve zero runtime dependencies unless an optional adapter is isolated.
4. Keep database migrations transactional and backward compatible.
5. Document any change to IDs, scoring, export format, or privacy boundaries.

Security reports containing sensitive data belong in the private process
described in [SECURITY.md](SECURITY.md), not in public issues.

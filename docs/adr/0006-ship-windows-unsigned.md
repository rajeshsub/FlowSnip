Status: Accepted

# 0006. Ship the Windows installer unsigned

## Context

ADR 0002 chose the SignPath Foundation programme for free Windows
Authenticode signing and wired two signing steps into the `build-windows`
job of `.github/workflows/release.yml`. Those steps failed closed until the
programme's credentials were configured, so no release could be published
while the application was pending.

The application was rejected (stated by the maintainer, December 2026). The
other constraints of ADR 0002 still hold: the project has one maintainer and
no revenue, so a signing route that costs money every year is not viable.
With the signing steps in place and no credentials ever coming, every tagged
release failed at the Windows job: v0.2.0 and v0.2.1 were tagged and never
published.

## Options

- **Keep the signing steps and wait**: no cost, but no release can ever be
  published, because the programme has said no.
- **Commercial Authenticode certificate or Azure Trusted Signing**: removes
  the SmartScreen warning, but is a yearly cost, the blocker ADR 0002 already
  recorded.
- **Ship unsigned, verified by checksum** (chosen): no cost and releases can
  be published again. Windows shows the SmartScreen "unknown publisher"
  warning on first run.

## Decision

Remove the signing steps from `build-windows` and publish the Windows
installer unsigned, as the macOS DMG and the Linux AppImage already are.
Integrity is verified with the `SHA256SUMS.txt` file that every release
carries. `README.md` says that the installers are unsigned and how to get
past the first-launch warning on Windows and macOS.

## Consequences

- Windows users see the SmartScreen warning on first run and must choose
  **More info**, then **Run anyway**. The complaint that led to ADR 0002 is
  not solved.
- A matching checksum shows the file is what CI built. It does not prove who
  published it.
- The `SIGNPATH_API_TOKEN` secret and `SIGNPATH_ORGANIZATION_ID` variable are
  no longer read by any workflow.
- The last consequence of ADR 0001 ("Only Windows currently has code-signing
  wired into the pipeline") no longer holds: no platform is signed.
- Reopen this decision if a free signing route for open source projects
  becomes available, or if the project gains funding for a certificate.

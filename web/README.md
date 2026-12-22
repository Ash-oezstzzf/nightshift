# Nightshift web app

Angular 22: standalone components, signals, no zone.js. `../docs/design-system.md` is the visual contract
and `../SPEC.md` sections 10 to 12 are the API, replay and security contracts.

## Commands

| Command                                | What it does                                                                                    |
| -------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `npm start`                            | Development server on port 4200; `/api` goes to the server on 127.0.0.1:8000                    |
| `npm run build`                        | Production build in `dist/nightshift-web/browser`                                               |
| `npm run build:pages`                  | Recorded runs only, for static hosting under `/nightshift/`, in `dist/nightshift-pages/browser` |
| `npm run mock`                         | Serves the production build with a mock API on http://127.0.0.1:4310                            |
| `npm run test:ci`                      | Unit tests once, with coverage (at least 80% of statements)                                     |
| `npm run e2e`                          | Builds both apps, checks the types of the tests and runs all Playwright tests                   |
| `npm run e2e:pages`                    | Only the tests of the recorded-runs build                                                       |
| `npm run e2e:real`                     | Builds the app and runs a short test against the real server, without a model                   |
| `npm run screenshots`                  | Every view and state at 360, 768, 1280 and 1920 px in both themes, into `screenshots/`          |
| `npm run lint`, `npm run format:check` | ESLint and Prettier                                                                             |
| `npm run replays:sample`               | Writes the sample recordings in `public/replays` from the fixtures                              |

`npm run mock` needs a build first. Its states, sign-in names and settings are described at the top of
`scripts/mock-api.mjs`; one of its users, `nia`, has a temporary password.

## Browser tests

Playwright uses its own Chromium (`npx playwright install chromium`), or an installed browser named in
`PW_CHANNEL`, for example `msedge`. `PW_WORKERS` sets how many tests run at once. Every worker has its own
mock API on a free port, reset before each test, so no test sees another's state. Traces of failed tests
are in `test-results`.

- `e2e/support/test.ts`: the fixtures. Every test fails on a console message, a page error, a policy
  violation or a failed request that it did not announce with `gate.expectFailure`
- `e2e/support/views.ts`: the list of views and states. `views.spec.ts` checks the layout, the layout
  shift and axe on each of them, and the screenshots use the same list: add a new state there
- `POST /__mock/state` stops a run at an event (`hold: "step.finished#3"`), lets it go on (`resume`) and
  cuts the open streams (`drop`)

`npm run e2e:real` starts `python -m nightshift.api` in development mode on a free port from 8200 to 8299,
with throwaway users and its files in a temporary folder, which it removes at the end. It needs a Python that
has the project installed: the one in `NIGHTSHIFT_PYTHON`, else `../.venv`, else `python`. No model is needed
or used. It is not part of `npm run e2e`.

## Where things are

- `src/app/core`: API types and client, session, guards, connection, event stream, replay, incident source
- `src/app/shared`: status pill, icons, dialogs, evidence chips, sparkline, messages
- `src/app/shell`: header, shift clock, banners
- `src/app/features`: one folder per page, loaded on demand
- `src/styles`: all CSS. The Content-Security-Policy allows no inline styles, so components have none
- `src/testing`: fixtures for every API answer and incident outcome, and test helpers

An incident is always shown through `IncidentSource` (`core/incident-source.ts`), which has a live and a
replay implementation, so the view does not know which one it has.

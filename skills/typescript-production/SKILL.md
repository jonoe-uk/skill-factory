---
name: typescript-production
description: >
  Write, scaffold, extend and review TypeScript to a production standard: strict tsconfig,
  ESLint with typed rules, Zod validation at every boundary, types derived from schemas,
  discriminated unions, typed errors with a central handler, safe async, typed config,
  feature-based layout, Vitest and Playwright tests, OpenAPI-generated API clients and
  official library skills. Use this skill whenever the user is writing or changing
  TypeScript or typed JavaScript, starting a Node service, React or Next.js app, library
  or CLI, setting up tsconfig, ESLint or tests, calling a backend API from a frontend, or
  wants a TypeScript codebase reviewed for type safety or production readiness, even if
  they only say "my Node app", "the frontend" or "this .ts file".
license: MIT
metadata:
  category: development
  summary: >-
    Write, extend and review TypeScript to a production standard: strict config, validated
    boundaries, typed errors, safe async, testing and generated API clients.
  version: 0.1.0
---

# TypeScript, production standard

The compiler only checks what you let it check. Most TypeScript that fails in production
compiled cleanly: a loose tsconfig let `undefined` through, an `as` cast told the compiler
a JSON body was trusted, or a promise was never awaited. This skill makes the same dozen
decisions every time so types describe what really happens at runtime.

Use the defaults unless the project already does something different on purpose. In an
existing codebase, match its conventions first and raise disagreements as suggestions,
rather than rewriting working code to fit this skill.

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Start a new project | Follow **New project** below, then read `references/tooling-and-config.md` |
| Add a feature or module | Follow **Adding a feature** below |
| Model data, errors or async flows | Read `references/types-errors-async.md` |
| Build React / Next.js UI or call an API from it | Read `references/frontend.md` |
| Write or fix tests | Read `references/testing.md` |
| Review an existing codebase | Follow **Reviewing** below |

Read only the reference files the task needs. Each one is self-contained.

## The core rules, and why

1. **Turn strictness all the way up, once, at the start.** `strict`,
   `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `noImplicitOverride` and
   `verbatimModuleSyntax`. `noUncheckedIndexedAccess` alone catches a large share of
   real `undefined` crashes (`arr[0]`, `record[key]`). Retrofitting strictness into a
   large codebase costs weeks; starting strict costs nothing.

2. **Validate every boundary at runtime with Zod, and derive the type from the schema.**
   HTTP bodies, query strings, env vars, third-party API responses, files, `localStorage`
   and messages are `unknown` until parsed. `type Invoice = z.infer<typeof Invoice>` keeps
   one source of truth, so the type can't drift from the check. A cast such as
   `res.json() as Invoice` is a promise to the compiler that nothing checks.

3. **No `any`, and no unexplained `as`.** Use `unknown` and narrow it. `any` switches off
   checking for everything it touches and spreads through inference. Prefer `satisfies`
   and `as const` to assertions; a remaining `as` gets a comment saying why it is safe.
   `@ts-expect-error` only with a reason; never `@ts-ignore`, which also hides the next,
   unrelated error on that line.

4. **Model states with discriminated unions and check them exhaustively.**
   `{ status: "loading" } | { status: "ok"; data: T } | { status: "error"; error: E }`
   makes impossible states unrepresentable, and a `switch` ending in an `assertNever`
   turns "forgot to handle the new case" into a compile error.

5. **Brand identifiers and money.** `type UserId = string & { readonly __brand: "UserId" }`
   stops a `UserId` being passed where an `OrderId` belongs, a bug plain `string` can't
   catch. Store money as integer minor units (pence) or a decimal library, never floats,
   because `0.1 + 0.2 !== 0.3`.

6. **Throw only `Error` subclasses with a stable `code`, and handle them in one place.**
   Expected failures (not found, conflict, validation) can be returned as a `Result` type
   or thrown as typed `AppError`s; unexpected ones throw. Add context with
   `new AppError(..., { cause })` instead of losing the original. One central handler
   maps errors to responses and never sends stack traces or internals to the client.

7. **Never leave a promise floating.** Await it, return it, or pass it to something that
   handles rejection. Enable `@typescript-eslint/no-floating-promises` and
   `no-misused-promises`: an unawaited rejection either crashes Node or disappears, and
   either way the caller thinks the work succeeded. Run independent calls with
   `Promise.all`, not `await` inside a loop.

8. **Put a timeout and an `AbortSignal` on every outbound call.** `fetch` has no default
   timeout, so one slow dependency holds requests open until the process runs out of
   sockets. Use `AbortSignal.timeout(ms)` and pass signals down through long operations.

9. **Parse configuration once, at startup, and fail fast.** A Zod schema over
   `process.env` exported as a typed, frozen `config`. A missing variable should stop
   the boot, not surface as `undefined` in a request an hour later. Secrets never go in
   code or git; commit `.env.example` instead.

10. **Organise by feature, keep frameworks at the edge.** `features/invoices/` holds its
    schema, service, repository, routes and tests together. Services are plain functions
    or classes with no `Request`, `Response` or React imports, so they can be tested
    without HTTP and reused from a job or CLI. Avoid barrel files inside apps: they slow
    builds and test runs and hide import cycles.

11. **Generate API types; don't hand-write them.** When a backend publishes OpenAPI
    (FastAPI does by default), generate the client and types from the spec in CI.
    Hand-written copies drift silently the first time the backend changes a field.

12. **Use the libraries' own skills for library APIs.** Run `npx library-skills --claude`
    after installing dependencies. It links skills that libraries ship inside their own
    packages into `.agents/` and `.claude/skills/`, matched to the installed version, so
    upgrading a library updates its skill. Library skills win on how that library's API
    works; this skill wins on structure, tooling and safety rules.

## Project layout

```
src/
  config.ts            # Zod-parsed env -> typed, frozen config
  lib/                 # errors.ts, logger.ts, http.ts (fetch with timeout), result.ts
  features/
    invoices/
      invoice.schema.ts    # Zod schemas + inferred types
      invoice.service.ts   # business logic, no framework imports
      invoice.repo.ts      # data access
      invoice.routes.ts    # HTTP layer: parse -> call service -> respond
      invoice.test.ts
  index.ts
```

## New project

1. Pin Node (current LTS) in `.nvmrc` and `engines`, use pnpm, and commit the lockfile.
2. Copy the `tsconfig.json`, `eslint.config.js` and `package.json` scripts from
   `references/tooling-and-config.md`. Every repo gets `typecheck`, `lint`, `test` and
   `check` scripts, and CI runs `pnpm install --frozen-lockfile && pnpm check`.
3. Add `src/config.ts` and `src/lib/errors.ts` before the first feature, from
   `references/types-errors-async.md`. Retrofitting config parsing and error handling
   means revisiting every call site.
4. Run `npx library-skills --claude` and commit the links it creates.
5. Write the first test before the first feature, from `references/testing.md`.

## Adding a feature

- [ ] Input is parsed with a Zod schema at the boundary; the type is `z.infer` of it.
- [ ] No `any`, no `@ts-ignore`, every `as` justified in a comment.
- [ ] States are a discriminated union, and switches over them end in `assertNever`.
- [ ] Errors are `AppError` subclasses with a `code`, carry `cause`, and reach the
      central handler; nothing is caught and silently dropped.
- [ ] Every promise is awaited or returned; independent calls run with `Promise.all`.
- [ ] Every outbound call has a timeout.
- [ ] Logs are structured, include the request ID, and contain no secrets or personal data.
- [ ] Tests cover the happy path, invalid input and each error the feature can return.

## Reviewing

1. Run the project's own `typecheck` and `lint`, then check the tsconfig and ESLint
   config against `references/tooling-and-config.md`. A weak config explains whole
   classes of findings, so report it first.
2. Search for the mechanical issues: `any`, `as ` casts on parsed or fetched data,
   `@ts-ignore`, `JSON.parse` or `.json()` results used without validation, non-null
   assertions (`!`), `process.env.X` read outside config, floating promises,
   `await` inside loops over independent work, `fetch` without a signal, empty `catch`
   blocks, `dangerouslySetInnerHTML`, string-built SQL.
3. Then read for what search can't see: where untrusted data enters and whether it is
   parsed there, error flow end to end, impossible states the types allow, and missing
   negative tests.
4. Report findings most severe first, each with `file:line`, what goes wrong at runtime
   and a concrete fix. Separate real defects from style preferences.

## Library choices

| Need | Use | Avoid, and why |
|---|---|---|
| Runtime validation | Zod (or Valibot where bundle size matters) | hand-written type guards for large shapes; casts |
| Lint | ESLint flat config + `typescript-eslint` `strictTypeChecked` | non-type-aware rules only: they miss floating promises |
| Format | Prettier, or Biome if the repo already uses it | style rules in ESLint |
| Tests | Vitest; Playwright for end-to-end | Jest for new ESM/TS projects (needs transform setup) |
| Logging | pino (JSON) | `console.log` in services |
| HTTP client | `fetch` with `AbortSignal.timeout` | a client with no timeout |
| API client from OpenAPI | `openapi-typescript` + `openapi-fetch`, or `@hey-api/openapi-ts` | hand-copied interfaces |
| Database | Drizzle or Prisma (parameterised by default) | string-built SQL |
| Package manager | pnpm | mixed lockfiles |

Check installed versions before writing code against them. These defaults target
TypeScript 5.x and later, current Node.js LTS, ESLint 9 flat config and
`typescript-eslint` 8.

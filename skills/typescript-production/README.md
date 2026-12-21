# typescript-production

A Claude skill for writing, extending and reviewing TypeScript to a production standard:
the decisions that make types describe what actually happens at runtime, with the reasons.

## What it covers

- **Configuration**: strict `tsconfig` (`noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`,
  `verbatimModuleSyntax`), ESLint flat config with type-aware `typescript-eslint` rules, Prettier,
  pnpm, standard `check` script and CI
- **Boundaries**: Zod validation for HTTP input, env vars, third-party responses and storage,
  with types derived from schemas; fail-fast typed config
- **Types**: no `any`, justified casts only, discriminated unions with exhaustive checks,
  branded IDs, integer money
- **Errors and async**: typed `AppError`s with `cause` and one central handler, no floating
  promises, `Promise.all` for independent work, timeouts and `AbortSignal` on every outbound call
- **Frontend**: Next.js Server Components and Server Actions, TanStack Query, React Hook Form + Zod,
  OpenAPI-generated clients (pairs with `fastapi-production`), rendering safety, accessibility
- **Testing**: Vitest with fakes, HTTP and database integration tests, negative cases,
  Testing Library, MSW, Playwright
- **Library skills**: `npx library-skills --claude` to link the skills libraries ship in
  their own packages, matched to the installed version

## Install

See the [repository README](../../README.md#install).

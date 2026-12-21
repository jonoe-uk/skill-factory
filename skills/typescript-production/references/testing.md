# Testing

## Principles

- **Test behaviour, not implementation.** Assert on outputs, responses and visible UI,
  not on which private function was called. Tests coupled to internals break on every
  refactor and catch nothing.
- **Name tests as sentences** describing the behaviour: `it("rejects an invoice with no lines")`.
- **Fakes over mocks.** An in-memory repository that behaves like the real one catches
  more than `vi.fn()` stubs that return whatever the test assumed.
- **Every bug fix ships with a regression test** that fails before the fix.

## Vitest setup

```ts
// vitest.config.ts
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",          // "jsdom" or "happy-dom" for component tests
    coverage: { provider: "v8", include: ["src/**"], exclude: ["**/*.gen.ts"] },
    restoreMocks: true,
  },
});
```

## Unit-testing a service with a fake

```ts
import { describe, it, expect } from "vitest";
import { createInvoiceService } from "./invoice.service";
import { InMemoryInvoiceRepo } from "../../test/fakes";
import { ValidationError, NotFoundError } from "../../lib/errors";

describe("invoice service", () => {
  it("totals lines in pence", async () => {
    const svc = createInvoiceService({ repo: new InMemoryInvoiceRepo() });
    const inv = await svc.create(ownerId, {
      customerId, lines: [{ description: "Work", quantity: 3, unitPricePence: 1999 }],
    });
    expect(inv.totalPence).toBe(5997);
  });

  it("rejects an invoice with no lines", async () => {
    const svc = createInvoiceService({ repo: new InMemoryInvoiceRepo() });
    await expect(svc.create(ownerId, { customerId, lines: [] })).rejects.toBeInstanceOf(ValidationError);
  });

  it("hides another owner's invoice as not found", async () => {
    const repo = new InMemoryInvoiceRepo();
    const svc = createInvoiceService({ repo });
    const inv = await svc.create(ownerId, validInput);
    await expect(svc.get(otherOwnerId, inv.id)).rejects.toBeInstanceOf(NotFoundError);
  });
});
```

Inject dependencies through a factory (`createInvoiceService({ repo, clock })`) so tests
pass fakes without module mocking. Inject the clock too, so time-based logic is testable.

## HTTP / integration tests

- Build the app with a test config and fakes, and call it through HTTP (`supertest`,
  Fastify's `app.inject`, or `fetch` against a started server).
- For database code, test against a real database (Testcontainers or a disposable CI
  service), each test in a rolled-back transaction or a fresh schema. An in-memory
  substitute won't catch constraint, migration or SQL dialect bugs.

Negative cases every endpoint needs:

| Case | Expected |
|---|---|
| No credentials | 401 |
| Wrong role | 403 |
| Someone else's object | 404 |
| Invalid or oversized input | 422 (or 400), with no echo of raw input |
| Upstream timeout | 502/504, request doesn't hang |

## Testing types

Use `expectTypeOf` for library or utility types whose shape is the contract:

```ts
import { expectTypeOf } from "vitest";
expectTypeOf(parseInvoice).returns.toEqualTypeOf<Invoice>();
```

## React components

Testing Library with role-based queries; interact the way a user would.

```ts
render(<InvoiceForm onSubmit={onSubmit} />);
await user.type(screen.getByRole("textbox", { name: /description/i }), "Work");
await user.click(screen.getByRole("button", { name: /save/i }));
expect(onSubmit).toHaveBeenCalledOnce();
```

Mock the network at the boundary with MSW rather than mocking your own API module, so
the real client code (including parsing) runs.

## End-to-end (Playwright)

- Cover the few journeys that make money or lose data: sign in, the core create flow, payment.
- Use `getByRole` locators; they double as an accessibility check.
- Seed data through the API, not the UI, to keep tests fast and independent.
- Run in CI on every PR against a production build.

## Coverage

Aim for 80%+ on services and domain logic. Don't chase a number on glue code, and treat
uncovered error branches as the first place to add tests.

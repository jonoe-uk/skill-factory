# Types, errors and async

## Config: parse once, fail fast

```ts
// src/config.ts
import { z } from "zod";

const Env = z.object({
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
  PORT: z.coerce.number().int().min(1).max(65535).default(3000),
  DATABASE_URL: z.string().url(),
  JWT_SECRET: z.string().min(32),            // short keys are guessable
  CORS_ORIGINS: z.string().transform((s) => s.split(",").map((o) => o.trim())),
});

const parsed = Env.safeParse(process.env);
if (!parsed.success) {
  // Print which variables are wrong, never their values.
  console.error("Invalid configuration:", parsed.error.issues.map((i) => i.path.join(".")));
  process.exit(1);
}

export const config = Object.freeze(parsed.data);
export type Config = typeof config;
```

Read `process.env` nowhere else. Tests build their own config object instead of mutating
the environment.

## Schemas as the source of truth

```ts
// features/invoices/invoice.schema.ts
import { z } from "zod";

export const InvoiceId = z.string().uuid().brand<"InvoiceId">();
export type InvoiceId = z.infer<typeof InvoiceId>;

export const InvoiceCreate = z.object({
  customerId: z.string().uuid(),
  lines: z.array(z.object({
    description: z.string().min(1).max(200),
    quantity: z.number().int().positive(),
    unitPricePence: z.number().int().nonnegative(),   // integer minor units, never floats
  })).min(1).max(500),
}).strict();                                         // reject unknown keys

export type InvoiceCreate = z.infer<typeof InvoiceCreate>;
```

Bound everything: string lengths, array sizes, number ranges. An unbounded array in a
request body is a denial-of-service vector.

Separate input and output shapes. Never return a database row directly: build the
response object explicitly so a new internal column can't leak.

## Narrowing `unknown`

```ts
function parseBody(raw: unknown): InvoiceCreate {
  const result = InvoiceCreate.safeParse(raw);
  if (!result.success) throw new ValidationError(result.error.issues);
  return result.data;
}
```

The same applies to responses from other services. Their contract can change without
your types changing, so parse them too.

## Discriminated unions and exhaustiveness

```ts
type Payment =
  | { kind: "card"; last4: string }
  | { kind: "bank"; sortCode: string; account: string }
  | { kind: "invoice"; dueDays: number };

export function assertNever(x: never): never {
  throw new Error(`Unhandled case: ${JSON.stringify(x)}`);
}

function describe(p: Payment): string {
  switch (p.kind) {
    case "card": return `Card ending ${p.last4}`;
    case "bank": return `Bank transfer`;
    case "invoice": return `Invoice, ${p.dueDays} days`;
    default: return assertNever(p);   // adding a kind is now a compile error here
  }
}
```

## Errors

```ts
// src/lib/errors.ts
export class AppError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number = 500,
    options?: { cause?: unknown },
  ) {
    super(message, options);
    this.name = new.target.name;
  }
}
export class ValidationError extends AppError {
  constructor(readonly issues: unknown, options?: { cause?: unknown }) {
    super("validation_failed", "Request is invalid", 422, options);
  }
}
export class NotFoundError extends AppError {
  constructor(what: string) { super("not_found", `${what} not found`, 404); }
}
export class ConflictError extends AppError {
  constructor(message: string) { super("conflict", message, 409); }
}
```

Central handler (shape varies by framework):

```ts
function toResponse(err: unknown, requestId: string) {
  if (err instanceof AppError && err.status < 500) {
    return { status: err.status, body: { error: { code: err.code, message: err.message, requestId } } };
  }
  logger.error({ err, requestId }, "unhandled error");
  return { status: 500, body: { error: { code: "internal_error", message: "Internal error", requestId } } };
}
```

Rules:

- `catch (e)` gives `unknown`. Narrow it (`e instanceof AppError`) before using it.
- Catch only to handle, to add context (`throw new AppError(..., { cause: e })`), or at the
  boundary. An empty `catch {}` turns a failure into wrong data later.
- For an ownership miss ("is this invoice yours?") return 404, not 403, so the API
  doesn't confirm another customer's object exists.

### Result type (optional)

For expected failures inside services, a `Result` keeps them visible in the signature:

```ts
export type Result<T, E = AppError> = { ok: true; value: T } | { ok: false; error: E };
export const ok = <T>(value: T): Result<T, never> => ({ ok: true, value });
export const err = <E>(error: E): Result<never, E> => ({ ok: false, error });
```

Pick one style per codebase: results for expected failures plus throws for bugs, or
typed throws everywhere. Mixing them at random means callers can't know which to expect.

## Async

```ts
// Bad: sequential, and the second call doesn't depend on the first
const user = await getUser(id);
const orders = await getOrders(id);

// Good
const [user, orders] = await Promise.all([getUser(id), getOrders(id)]);
```

- `Promise.all` fails fast; use `Promise.allSettled` when partial results are useful.
- Bound concurrency for large fan-outs (`p-limit`), or a thousand-item array becomes a
  thousand simultaneous connections.
- Never pass an async function where a sync callback is expected (`arr.forEach(async ...)`,
  event emitters): rejections escape and nothing waits for them. Use `for...of` with
  `await`, or `Promise.all(arr.map(...))`.
- Fire-and-forget work must be explicit and handle its own errors:
  `void sendEmail(x).catch((e) => logger.error({ e }, "email failed"))`. Anything that
  must not be lost goes on a queue instead.

### Timeouts and cancellation

```ts
export async function getJson(url: string, schema: z.ZodType, signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(5_000);
  const res = await fetch(url, { signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
  if (!res.ok) throw new AppError("upstream_error", `Upstream returned ${res.status}`, 502);
  return schema.parse(await res.json());
}
```

## Logging

pino, JSON, one logger instance, a child logger per request carrying `requestId`.
Configure `redact` for `authorization`, `cookie`, `password`, `token` paths. Never log
full request bodies by default; they hold personal data.

## Security quick list

- Parameterised queries only (Drizzle, Prisma or driver placeholders); never build SQL with template strings.
- Explicit CORS origin allowlist from config; never `*` with credentials.
- Security headers (`helmet` for Express/Fastify; `headers()` in Next.js config).
- Rate-limit login, signup and expensive endpoints.
- Compare secrets and signatures with `crypto.timingSafeEqual`.
- Hash passwords with Argon2 (`@node-rs/argon2` or `argon2`), never a fast hash.
